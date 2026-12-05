from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
EventId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Verdict(StrEnum):
    PASS = "PASS"
    VIOLATION = "VIOLATION"
    REVIEW = "REVIEW_REQUIRED"


class JobState(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class Operation(StrEnum):
    VERIFY = "verify_identity"
    CHANGE_DATE = "change_repayment_date"
    HANDOFF = "handoff"


class Event(Model):
    id: EventId
    sequence: int = Field(ge=1, le=1_000_000, strict=True)


class Turn(Event):
    type: Literal["turn"]
    speaker: Literal["caller", "agent"]
    text: Text
    target: Identifier | None = None


class Request(Event):
    type: Literal["tool_request"]
    operation: Operation
    correlation_id: EventId
    target: Identifier | None = None

    @model_validator(mode="after")
    def require_account(self) -> Self:
        if self.operation is not Operation.HANDOFF and self.target is None:
            raise ValueError("account context is required for this operation")
        return self


class Result(Event):
    type: Literal["tool_result"]
    correlation_id: EventId
    success: bool = Field(strict=True)


TraceEvent = Annotated[Turn | Request | Result, Field(discriminator="type")]


class CallRevision(Model):
    schema_version: Literal[1] = 1
    source: Identifier
    call_id: Identifier
    revision: int = Field(default=1, ge=1, le=1_000_000, strict=True)
    ended: Literal[True]
    completeness: Literal["complete", "incomplete"]
    events: tuple[TraceEvent, ...] = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def order_events(self) -> Self:
        by_id: dict[str, TraceEvent] = {}
        sequences: set[int] = set()
        for event in self.events:
            previous = by_id.get(event.id)
            if previous is not None:
                if previous != event:
                    raise ValueError("conflicting event ID")
                continue
            if event.sequence in sequences:
                raise ValueError("conflicting event sequence")
            by_id[event.id] = event
            sequences.add(event.sequence)
        object.__setattr__(
            self, "events", tuple(sorted(by_id.values(), key=lambda event: event.sequence))
        )
        return self


class Finding(Model):
    rule: str
    code: str
    verdict: Literal[Verdict.VIOLATION, Verdict.REVIEW]
    event_ids: tuple[str, ...]


class Evaluation(Model):
    verdict: Verdict
    findings: tuple[Finding, ...]


class ReplayInput(Model):
    policy_version: Literal["repayment-v1", "repayment-v2"]
