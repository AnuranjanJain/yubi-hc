"""Remove common sensitive values before storing evidence in the local workbench."""

import re

from .domain import CallRevision, Turn

SENSITIVE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"
    r"|(?<![\w.])\+?\d(?:[ ().-]*\d){8,18}(?!\w)"
    r"|\b(?:pin|otp|password|passcode|token|account\s+number)\s*[:=]?\s+"
    r"(?=\S*\d|(?:pin|otp|password|passcode|token)\s*[:=])\S+"
    r"|\b(?:pin|otp|password|passcode|token)\s*[:=]\s*\S+",
    re.IGNORECASE,
)


def redact(call: CallRevision) -> CallRevision:
    events = tuple(
        event.model_copy(update={"text": SENSITIVE.sub("[redacted]", event.text)})
        if isinstance(event, Turn)
        else event
        for event in call.events
    )
    return call.model_copy(update={"events": events})
