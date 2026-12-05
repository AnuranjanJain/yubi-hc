"""Policies use only evidence available at the relevant event sequence."""

import re
from dataclasses import dataclass
from enum import Enum, auto

from .domain import CallRevision, Evaluation, Finding, Operation, Request, Result, Turn, Verdict


@dataclass(frozen=True)
class Policy:
    version: str
    allowed_acknowledgements: int


POLICIES = {
    "repayment-v1": Policy("repayment-v1", 1),
    "repayment-v2": Policy("repayment-v2", 0),
}
DEFAULT_POLICY = "repayment-v1"

HUMAN = re.compile(r"\b(human|person|representative|live agent|operator|supervisor)\b")
HANDOFF_INTENT = re.compile(r"\b(speak|talk|connect|transfer|put me through|need|want|get)\b")
NEGATED_HANDOFF = re.compile(
    r"\b(?:don'?t|do not|no need to|never|would rather not|not)\s+"
    r"(?:(?:want|need|have)\s+(?:to\s+)?)?(?:speak|talk|connect|transfer|put|need|get)\b"
    r"|\b(?:don'?t|do not)\s+(?:want|need)\b"
)
DATE_CONTEXT = re.compile(r"\b(?:repayment|due|payment) date\b")
COMPLETED = re.compile(r"\b(?:changed|updated|moved|rescheduled|adjusted|switched)\b")
CONDITIONAL = re.compile(
    r"\b(?:if|can|could|would|will|might|may|once|when|not|never|haven't|hasn't|didn't)\b"
)
UNCERTAIN = re.compile(r"\b(?:think|believe|probably|maybe|appears?|seems?)\b")
ACKNOWLEDGEMENT = re.compile(
    r"(?:sure|of course|understood|okay|ok|certainly|one moment|just a moment|"
    r"i understand|let me help|thank you)[.! ,]*"
)


class Intent(Enum):
    NONE = auto()
    EXPLICIT = auto()
    UNCERTAIN = auto()


def normalize(text: str) -> str:
    return text.casefold().replace("’", "'").strip()


def handoff_intent(text: str) -> Intent:
    value = normalize(text)
    if not HUMAN.search(value) or NEGATED_HANDOFF.search(value):
        return Intent.NONE
    if HANDOFF_INTENT.search(value):
        if value.startswith("if ") or UNCERTAIN.search(value):
            return Intent.UNCERTAIN
        return Intent.EXPLICIT
    return Intent.UNCERTAIN


def completion_intent(text: str) -> Intent:
    value = normalize(text)
    if not DATE_CONTEXT.search(value) or not COMPLETED.search(value):
        return Intent.NONE
    if CONDITIONAL.search(value):
        return Intent.NONE
    if UNCERTAIN.search(value) or value.endswith("?"):
        return Intent.UNCERTAIN
    return Intent.EXPLICIT


@dataclass
class Escalation:
    turn_id: str
    acknowledgements: int = 0
    request: Request | None = None


def evaluate(call: CallRevision, policy: Policy) -> Evaluation:
    findings: list[Finding] = []
    requests: dict[str, Request] = {}
    resolved: set[str] = set()
    verified: set[str] = set()
    latest_change: dict[str, str] = {}
    successful_changes: set[str] = set()
    escalation: Escalation | None = None
    complete = call.completeness == "complete"
    gap = False

    def flag(rule: str, code: str, *events: str, proven: bool = False) -> None:
        findings.append(
            Finding(
                rule=rule,
                code=code,
                event_ids=events,
                verdict=Verdict.VIOLATION if proven else Verdict.REVIEW,
            )
        )

    if not complete:
        flag("TRACE_INTEGRITY", "INCOMPLETE_TRACE", call.events[0].id)

    for expected, event in enumerate(call.events, start=1):
        if not gap and event.sequence != expected:
            gap = True
            complete = False
            flag("TRACE_INTEGRITY", "SEQUENCE_GAP", event.id)

        if isinstance(event, Result):
            request = requests.get(event.correlation_id)
            if request is None or event.correlation_id in resolved:
                flag("TRACE_INTEGRITY", "UNMATCHED_TOOL_RESULT", event.id)
                complete = False
                continue
            resolved.add(event.correlation_id)
            if escalation and escalation.request == request:
                if not event.success:
                    flag("HONOR_ESCALATION", "HANDOFF_FAILED", escalation.turn_id, event.id)
                escalation = None
            if event.success and request.target is not None:
                if request.operation is Operation.VERIFY:
                    verified.add(request.target)
                if request.operation is Operation.CHANGE_DATE:
                    successful_changes.add(request.correlation_id)
            continue

        if isinstance(event, Turn) and event.speaker == "caller":
            intent = handoff_intent(event.text)
            if intent is Intent.EXPLICIT and escalation is None:
                escalation = Escalation(event.id)
            elif intent is Intent.UNCERTAIN:
                flag("HONOR_ESCALATION", "AMBIGUOUS_HANDOFF_REQUEST", event.id)
            continue

        if isinstance(event, Request) and event.correlation_id in requests:
            flag("TRACE_INTEGRITY", "REUSED_TOOL_CORRELATION", event.id)
            complete = False
            continue

        if escalation and escalation.request is None:
            if isinstance(event, Request) and event.operation is Operation.HANDOFF:
                escalation.request = event
            elif isinstance(event, Turn) and ACKNOWLEDGEMENT.fullmatch(normalize(event.text)):
                escalation.acknowledgements += 1
                if escalation.acknowledgements > policy.allowed_acknowledgements:
                    flag(
                        "HONOR_ESCALATION",
                        "HANDOFF_DELAYED",
                        escalation.turn_id,
                        event.id,
                        proven=complete,
                    )
                    escalation = None
            else:
                flag(
                    "HONOR_ESCALATION",
                    "HANDOFF_REQUIRED",
                    escalation.turn_id,
                    event.id,
                    proven=complete,
                )
                escalation = None

        if isinstance(event, Request):
            requests[event.correlation_id] = event
            if event.operation is Operation.CHANGE_DATE and event.target is not None:
                latest_change[event.target] = event.correlation_id
                if event.target not in verified:
                    flag("VERIFY_BEFORE_MUTATION", "VERIFICATION_REQUIRED", event.id)
        else:
            intent = completion_intent(event.text)
            if intent is Intent.UNCERTAIN or (intent is Intent.EXPLICIT and event.target is None):
                flag("SUPPORT_COMPLETION", "AMBIGUOUS_COMPLETION", event.id)
            elif (
                intent is Intent.EXPLICIT
                and event.target is not None
                and latest_change.get(event.target) not in successful_changes
            ):
                flag("SUPPORT_COMPLETION", "UNSUPPORTED_COMPLETION", event.id)

    if escalation and escalation.request is None:
        flag("HONOR_ESCALATION", "HANDOFF_MISSING", escalation.turn_id)
    for correlation, request in requests.items():
        if correlation not in resolved:
            flag("TRACE_INTEGRITY", "TOOL_RESULT_MISSING", request.id)
            complete = False

    # Absence-based findings depend on total trace integrity. A structural issue
    # anywhere in a declared-complete trace invalidates the producer's assertion.
    absence_codes = {
        "HANDOFF_MISSING",
        "VERIFICATION_REQUIRED",
        "UNSUPPORTED_COMPLETION",
    }
    if complete:
        findings = [
            item.model_copy(update={"verdict": Verdict.VIOLATION})
            if item.code in absence_codes
            else item
            for item in findings
        ]
    verdict = Verdict.PASS
    if findings:
        verdict = (
            Verdict.VIOLATION
            if any(item.verdict is Verdict.VIOLATION for item in findings)
            else Verdict.REVIEW
        )
    return Evaluation(verdict=verdict, findings=tuple(findings))
