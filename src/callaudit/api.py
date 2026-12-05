from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .domain import CallRevision, Finding, JobState, Model, ReplayInput, TraceEvent, Verdict
from .policy import POLICIES
from .samples import sample_calls
from .store import Conflict, Store, Ticket, database_url

BODY_LIMIT = 256 * 1024
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


class Accepted(Model):
    audit_id: UUID


class Audit(Model):
    id: UUID
    source: str
    call_id: str
    revision: int
    policy_version: str
    state: JobState
    verdict: Verdict | None
    attempts: int
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None


class AuditDetail(Audit):
    completeness: str
    events: tuple[TraceEvent, ...]
    findings: tuple[Finding, ...]


class AuditPage(Model):
    items: list[Audit]
    next_cursor: str | None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    store = Store(database_url())
    await run_in_threadpool(store.open)
    app.state.store = store
    try:
        yield
    finally:
        await run_in_threadpool(store.close)


app = FastAPI(title="CallAudit", version="1.0", lifespan=lifespan)


def get_store(request: Request) -> Store:
    store: Store = request.app.state.store
    return store


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "INVALID_REQUEST"})


@app.exception_handler(OperationalError)
@app.exception_handler(PoolTimeout)
async def database_unavailable(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "DATABASE_UNAVAILABLE"},
        headers={"Retry-After": "2"},
    )


def respond(response: Response, ticket: Ticket) -> Accepted:
    response.status_code = 202 if ticket.created else 200
    response.headers["Location"] = f"/api/v1/audits/{ticket.id}"
    return Accepted(audit_id=ticket.id)


@app.get("/healthz")
def health(request: Request) -> dict[str, str]:
    get_store(request).health()
    return {"status": "ready"}


@app.post(
    "/api/v1/call-revisions",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/CallRevision"},
                    "example": next(iter(sample_calls().values()))[0].model_dump(mode="json"),
                }
            },
        }
    },
)
async def accept(request: Request, response: Response) -> Accepted:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON_REQUIRED")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > BODY_LIMIT:
            raise HTTPException(413, "PAYLOAD_TOO_LARGE")
        body.extend(chunk)
    try:
        call = CallRevision.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, "INVALID_CALL_REVISION") from error
    try:
        ticket = await run_in_threadpool(get_store(request).accept, call)
    except Conflict as error:
        raise HTTPException(409, "REVISION_CONFLICT") from error
    return respond(response, ticket)


@app.get("/api/v1/audits")
def audits(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    verdict: Verdict | None = None,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
) -> AuditPage:
    before = None
    if cursor:
        try:
            date, key = cursor.split("|")
            timestamp = datetime.fromisoformat(date)
            if timestamp.tzinfo is None:
                raise ValueError
            before = (timestamp, UUID(key))
        except ValueError as error:
            raise HTTPException(422, "INVALID_CURSOR") from error
    rows = get_store(request).list_audits(verdict, before, limit + 1)
    items = [Audit.model_validate(row) for row in rows[:limit]]
    next_cursor = (
        f"{items[-1].created_at.isoformat()}|{items[-1].id}" if len(rows) > limit else None
    )
    return AuditPage(items=items, next_cursor=next_cursor)


@app.get("/api/v1/audits/{audit_id}")
def audit(request: Request, audit_id: UUID) -> AuditDetail:
    row = get_store(request).detail(audit_id)
    if row is None:
        raise HTTPException(404, "AUDIT_NOT_FOUND")
    payload = row.pop("payload")
    return AuditDetail.model_validate(
        {
            **row,
            "events": payload["events"],
            "completeness": payload["completeness"],
        }
    )


@app.post("/api/v1/audits/{audit_id}/replays", status_code=202)
def replay(request: Request, response: Response, audit_id: UUID, body: ReplayInput) -> Accepted:
    ticket = get_store(request).replay(audit_id, body.policy_version)
    if ticket is None:
        raise HTTPException(404, "AUDIT_NOT_FOUND")
    return respond(response, ticket)


@app.get("/api/v1/summary")
def summary(request: Request) -> dict[str, int]:
    return get_store(request).counts()


@app.get("/api/v1/samples")
def samples() -> list[CallRevision]:
    return [fixture for fixture, _ in sample_calls().values()]


@app.get("/api/v1/policies")
def policies() -> dict[str, int]:
    return {version: policy.allowed_acknowledgements for version, policy in POLICIES.items()}


if (WEB_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def workbench() -> FileResponse:
    index = WEB_DIST / "index.html"
    if not index.is_file():
        raise HTTPException(503, "WORKBENCH_NOT_BUILT")
    return FileResponse(index)
