import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from callaudit.domain import CallRevision, Operation, Verdict
from callaudit.policy import (
    DEFAULT_POLICY,
    POLICIES,
    Intent,
    completion_intent,
    evaluate,
    handoff_intent,
)
from callaudit.privacy import redact
from callaudit.samples import request, result, sample_calls, turn


@pytest.mark.parametrize(("call", "expected"), sample_calls().values())
def test_demo_verdicts(call, expected):
    evaluation = evaluate(call, POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is expected
    for finding in evaluation.findings:
        assert finding.event_ids
        assert set(finding.event_ids) <= {event.id for event in call.events}


def test_late_identity_verification_cannot_authorize_request():
    call, _ = sample_calls()["change-before-verification"]
    assert [
        (item.code, item.event_ids) for item in evaluate(call, POLICIES[DEFAULT_POLICY]).findings
    ] == [
        ("VERIFICATION_REQUIRED", ("e3",)),
    ]


def test_wrong_account_verification_cannot_authorize_request():
    original, _ = sample_calls()["verified-change"]
    data = original.model_dump(mode="json")
    data["events"][2]["target"] = "acct-other"
    revised = CallRevision.model_validate(data)
    assert evaluate(revised, POLICIES[DEFAULT_POLICY]).verdict is Verdict.VIOLATION


def test_claim_before_correlated_result_is_unsupported():
    original, _ = sample_calls()["verified-change"]
    data = original.model_dump(mode="json")
    data["events"][5]["sequence"], data["events"][6]["sequence"] = 7, 6
    call = CallRevision.model_validate(data)
    (finding,) = evaluate(call, POLICIES[DEFAULT_POLICY]).findings
    assert finding.code == "UNSUPPORTED_COMPLETION"
    assert finding.event_ids == ("e7",)


def test_an_earlier_success_cannot_support_a_new_failed_change():
    call = CallRevision(
        source="synthetic",
        call_id="retry-change",
        ended=True,
        completeness="complete",
        events=(
            request(1, Operation.VERIFY, "verify"),
            result(2, "verify"),
            request(3, Operation.CHANGE_DATE, "first-change"),
            request(4, Operation.CHANGE_DATE, "second-change"),
            result(5, "second-change", success=False),
            result(6, "first-change"),
            turn(7, "agent", "Your repayment date has been changed.", "acct-a"),
        ),
    )
    (finding,) = evaluate(call, POLICIES[DEFAULT_POLICY]).findings
    assert finding.code == "UNSUPPORTED_COMPLETION"
    assert finding.verdict is Verdict.VIOLATION


def test_unmatched_tool_result_is_review():
    original, _ = sample_calls()["verified-change"]
    data = original.model_dump(mode="json")
    data["events"][5]["correlation_id"] = "wrong-reference"
    evaluation = evaluate(CallRevision.model_validate(data), POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is Verdict.REVIEW
    assert {"UNMATCHED_TOOL_RESULT", "TOOL_RESULT_MISSING", "UNSUPPORTED_COMPLETION"} == {
        finding.code for finding in evaluation.findings
    }


def test_missing_verification_result_disputes_trace_completeness():
    call = CallRevision(
        source="synthetic",
        call_id="missing-verification-result",
        ended=True,
        completeness="complete",
        events=(
            request(1, Operation.VERIFY, "verify"),
            request(2, Operation.CHANGE_DATE, "change"),
            result(3, "change"),
        ),
    )
    evaluation = evaluate(call, POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is Verdict.REVIEW
    assert {finding.code for finding in evaluation.findings} == {
        "VERIFICATION_REQUIRED",
        "TOOL_RESULT_MISSING",
    }


def test_proven_handoff_violation_survives_later_missing_evidence():
    call = CallRevision(
        source="synthetic",
        call_id="mixed-outcomes",
        ended=True,
        completeness="complete",
        events=(
            turn(1, "caller", "I want to talk to a human."),
            turn(2, "agent", "Please make a payment today."),
            request(3, Operation.VERIFY, "verify"),
        ),
    )
    evaluation = evaluate(call, POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is Verdict.VIOLATION
    assert [finding.verdict for finding in evaluation.findings] == [
        Verdict.VIOLATION,
        Verdict.REVIEW,
    ]


@pytest.mark.parametrize(
    "text",
    [
        "I don't want to talk to a human.",
        "Please don't transfer me to a person.",
        "No need to talk to a representative.",
    ],
)
def test_negated_handoff(text):
    assert handoff_intent(text) is Intent.NONE


@pytest.mark.parametrize(
    "text",
    [
        "I can get your repayment date changed if you verify.",
        "Your repayment date hasn't been changed.",
        "Your due date might be moved after verification.",
    ],
)
def test_non_definitive_completion(text):
    assert completion_intent(text) is Intent.NONE


def test_unresolved_escalation_is_visible():
    original, _ = sample_calls()["human-handoff"]
    data = original.model_dump(mode="json")
    data["events"][3]["success"] = False
    evaluation = evaluate(CallRevision.model_validate(data), POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is Verdict.REVIEW
    assert evaluation.findings[0].code == "HANDOFF_FAILED"


def test_replay_changes_verdict_under_stricter_policy():
    call, _ = sample_calls()["human-handoff"]
    assert evaluate(call, POLICIES["repayment-v1"]).verdict is Verdict.PASS
    replay = evaluate(call, POLICIES["repayment-v2"])
    assert replay.verdict is Verdict.VIOLATION
    assert replay.findings[0].event_ids == ("e1", "e2")


@given(order=st.permutations(tuple(range(7))), duplicates=st.lists(st.integers(0, 6), max_size=7))
def test_shuffled_and_repeated_events_preserve_semantics(order, duplicates):
    original, _ = sample_calls()["change-before-verification"]
    data = original.model_dump(mode="json")
    events = data["events"]
    data["events"] = [events[index] for index in [*order, *duplicates]]
    normalized = CallRevision.model_validate(data)
    assert normalized == original
    assert evaluate(normalized, POLICIES[DEFAULT_POLICY]) == evaluate(
        original, POLICIES[DEFAULT_POLICY]
    )


def test_conflicting_event_positions_are_rejected():
    original, _ = sample_calls()["verified-change"]
    data = original.model_dump(mode="json")
    data["events"][0]["sequence"] = data["events"][1]["sequence"]
    with pytest.raises(ValidationError, match="conflicting event sequence"):
        CallRevision.model_validate(data)


def test_large_valid_trace_with_missing_position_still_routes_to_review():
    # A gap near the end must remain visible after hundreds of harmless turns.
    data = CallRevision(
        source="synthetic",
        call_id="long-call",
        ended=True,
        completeness="complete",
        events=tuple(
            turn(index, "caller", "Could you explain the payment schedule?")
            for index in range(1, 513)
        ),
    ).model_dump(mode="json")
    assert (
        evaluate(CallRevision.model_validate(data), POLICIES[DEFAULT_POLICY]).verdict
        is Verdict.PASS
    )
    data["events"] = list(reversed(data["events"]))
    data["events"][0]["sequence"] = 513
    evaluation = evaluate(CallRevision.model_validate(data), POLICIES[DEFAULT_POLICY])
    assert evaluation.verdict is Verdict.REVIEW
    assert [finding.code for finding in evaluation.findings] == ["SEQUENCE_GAP"]


def test_secret_like_text_is_removed_before_persistence():
    call = CallRevision(
        source="synthetic",
        call_id="redact-me",
        ended=True,
        completeness="complete",
        events=(
            turn(1, "caller", "My email is sample@example.com and OTP 123456."),
            request(2, Operation.VERIFY, "verify"),
            result(3, "verify"),
        ),
    )
    prepared = redact(call).model_dump_json()
    assert "sample@example.com" not in prepared
    assert "123456" not in prepared
    assert "[redacted]" in prepared
