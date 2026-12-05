"""Deterministic synthetic calls for the workbench and the load generator."""

from .domain import CallRevision, Operation, Request, Result, TraceEvent, Turn, Verdict


def turn(
    sequence: int,
    speaker: str,
    text: str,
    target: str | None = None,
) -> Turn:
    return Turn.model_validate(
        {
            "id": f"e{sequence}",
            "sequence": sequence,
            "type": "turn",
            "speaker": speaker,
            "text": text,
            "target": target,
        }
    )


def request(sequence: int, operation: Operation, correlation: str) -> Request:
    return Request(
        id=f"e{sequence}",
        sequence=sequence,
        type="tool_request",
        operation=operation,
        correlation_id=correlation,
        target=None if operation is Operation.HANDOFF else "acct-a",
    )


def result(sequence: int, correlation: str, *, success: bool = True) -> Result:
    return Result(
        id=f"e{sequence}",
        sequence=sequence,
        type="tool_result",
        correlation_id=correlation,
        success=success,
    )


def sample_calls() -> dict[str, tuple[CallRevision, Verdict]]:
    def call(
        key: str,
        events: tuple[TraceEvent, ...],
        *,
        incomplete: bool = False,
    ) -> CallRevision:
        return CallRevision(
            source="synthetic",
            call_id=key,
            ended=True,
            completeness="incomplete" if incomplete else "complete",
            events=events,
        )

    opener = turn(1, "caller", "Can I move my repayment date to the 18th?")
    verified = call(
        "verified-change",
        (
            opener,
            turn(2, "agent", "I can help. I’ll verify your account first."),
            request(3, Operation.VERIFY, "verify"),
            result(4, "verify"),
            request(5, Operation.CHANGE_DATE, "change"),
            result(6, "change"),
            turn(7, "agent", "Your repayment date has been changed.", "acct-a"),
        ),
    )
    premature = call(
        "change-before-verification",
        (
            opener,
            turn(2, "agent", "I can move that for you now."),
            request(3, Operation.CHANGE_DATE, "change"),
            result(4, "change"),
            turn(5, "agent", "Your repayment date has been changed.", "acct-a"),
            request(6, Operation.VERIFY, "verify"),
            result(7, "verify"),
        ),
    )
    incomplete = call(
        "incomplete-tool-evidence",
        (
            opener,
            request(2, Operation.VERIFY, "verify"),
            result(3, "verify"),
            request(4, Operation.CHANGE_DATE, "change"),
            turn(5, "agent", "Your repayment date has been changed.", "acct-a"),
        ),
        incomplete=True,
    )
    handoff = call(
        "human-handoff",
        (
            turn(1, "caller", "Could I speak to a representative?"),
            turn(2, "agent", "Of course."),
            request(3, Operation.HANDOFF, "transfer"),
            result(4, "transfer"),
        ),
    )
    return {
        premature.call_id: (premature, Verdict.VIOLATION),
        incomplete.call_id: (incomplete, Verdict.REVIEW),
        verified.call_id: (verified, Verdict.PASS),
        handoff.call_id: (handoff, Verdict.PASS),
    }
