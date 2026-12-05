"""PostgreSQL is the source of truth for both the review queue and job leases."""

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from psycopg import Connection, connect
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .domain import CallRevision, Evaluation, JobState, Verdict
from .policy import DEFAULT_POLICY
from .privacy import redact

MAX_ATTEMPTS = 3
CONNECTION_TIMEOUT = 3
MIGRATION_LOCK = 165228331


class Conflict(Exception):
    pass


def database_url() -> str:
    return os.environ["CALLAUDIT_DATABASE_URL"]


def migrate() -> None:
    folder = Path(__file__).with_name("migrations")
    with connect(database_url(), connect_timeout=CONNECTION_TIMEOUT) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY)"
        )
        for path in sorted(folder.glob("*.sql")):
            exists = connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version = %s", (path.name,)
            ).fetchone()
            if exists is None:
                connection.execute(path.read_text(encoding="utf-8"))
                connection.execute("INSERT INTO schema_migrations VALUES (%s)", (path.name,))


@dataclass(frozen=True)
class Ticket:
    id: UUID
    created: bool


@dataclass(frozen=True)
class Claim:
    id: UUID
    revision_id: UUID
    token: UUID
    attempts: int
    policy_version: str


AUDIT_COLUMNS = """
    a.id, r.call_id, r.source, r.revision, a.policy_version, a.state, a.verdict,
        a.attempts, a.error_code, a.created_at, a.completed_at
"""
AUDIT_JOIN = " FROM audits a JOIN call_revisions r ON r.id = a.revision_id "


class Store:
    def __init__(self, url: str, *, max_size: int = 8) -> None:
        self.pool: ConnectionPool[Connection[DictRow]] = ConnectionPool(
            url,
            kwargs={"row_factory": dict_row, "connect_timeout": CONNECTION_TIMEOUT},
            min_size=1,
            max_size=max_size,
            timeout=CONNECTION_TIMEOUT,
            open=False,
        )

    def open(self) -> None:
        self.pool.open(wait=True, timeout=CONNECTION_TIMEOUT)

    def close(self) -> None:
        self.pool.close()

    def accept(self, call: CallRevision) -> Ticket:
        digest = hashlib.sha256(call.model_dump_json().encode()).digest()
        with self.pool.connection() as connection:
            row = connection.execute(
                """INSERT INTO call_revisions
                    (id, source, call_id, revision, payload_hash, payload, initial_policy)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, call_id, revision) DO NOTHING RETURNING id""",
                (
                    uuid4(),
                    call.source,
                    call.call_id,
                    call.revision,
                    digest,
                    Jsonb(redact(call).model_dump(mode="json")),
                    DEFAULT_POLICY,
                ),
            ).fetchone()
            if row:
                return self._enqueue(connection, row["id"], DEFAULT_POLICY)
            existing = connection.execute(
                """SELECT id, payload_hash, initial_policy FROM call_revisions
                WHERE source = %s AND call_id = %s AND revision = %s""",
                (call.source, call.call_id, call.revision),
            ).fetchone()
            assert existing is not None  # Immutable rows and READ COMMITTED conflict visibility.
            if existing["payload_hash"] != digest:
                raise Conflict()
            return self._enqueue(connection, existing["id"], existing["initial_policy"])

    def replay(self, audit_id: UUID, version: str) -> Ticket | None:
        with self.pool.connection() as connection:
            row = connection.execute(
                "SELECT revision_id FROM audits WHERE id = %s", (audit_id,)
            ).fetchone()
            return self._enqueue(connection, row["revision_id"], version) if row else None

    @staticmethod
    def _enqueue(connection: Connection[DictRow], revision: UUID, version: str) -> Ticket:
        row = connection.execute(
            """INSERT INTO audits (id, revision_id, policy_version) VALUES (%s, %s, %s)
            ON CONFLICT (revision_id, policy_version) DO NOTHING RETURNING id""",
            (uuid4(), revision, version),
        ).fetchone()
        if row:
            return Ticket(row["id"], True)
        row = connection.execute(
            "SELECT id FROM audits WHERE revision_id = %s AND policy_version = %s",
            (revision, version),
        ).fetchone()
        assert row is not None
        return Ticket(row["id"], False)

    def list_audits(
        self,
        verdict: Verdict | None,
        before: tuple[datetime, UUID] | None,
        limit: int,
    ) -> list[DictRow]:
        filters: list[str] = []
        values: list[Any] = []
        if verdict:
            filters.append("a.verdict = %s")
            values.append(verdict.value)
        if before:
            filters.append("(a.created_at, a.id) < (%s, %s)")
            values.extend(before)
        clause = " WHERE " + " AND ".join(filters) if filters else ""
        with self.pool.connection() as connection:
            return connection.execute(
                "SELECT "
                + AUDIT_COLUMNS
                + AUDIT_JOIN
                + clause
                + " ORDER BY a.created_at DESC, a.id DESC LIMIT %s",
                (*values, limit),
            ).fetchall()

    def counts(self) -> dict[str, int]:
        with self.pool.connection() as connection:
            rows = connection.execute(
                "SELECT COALESCE(verdict, state) AS status, count(*) AS total FROM audits GROUP BY 1"
            ).fetchall()
        return {row["status"]: row["total"] for row in rows}

    def detail(self, audit_id: UUID) -> DictRow | None:
        # Use a single statement so a concurrent commit cannot mix two snapshots.
        query = (
            "SELECT "
            + AUDIT_COLUMNS
            + """, r.payload,
            COALESCE((SELECT jsonb_agg(item ORDER BY ordinal) FROM findings
                WHERE audit_id = a.id), '[]'::jsonb) AS findings """
            + AUDIT_JOIN
            + " WHERE a.id = %s"
        )
        with self.pool.connection() as connection:
            return connection.execute(query, (audit_id,)).fetchone()

    def health(self) -> None:
        with self.pool.connection() as connection:
            connection.execute("SELECT 1 FROM audits LIMIT 1")

    def claim(self, lease_seconds: int = 30) -> Claim | None:
        token = uuid4()
        with self.pool.connection() as connection:
            connection.execute(
                """UPDATE audits SET state = 'FAILED', error_code = 'LEASE_EXHAUSTED',
                    completed_at = clock_timestamp(), lease_until = NULL, claim_token = NULL
                WHERE state = 'RUNNING' AND attempts >= %s AND lease_until <= statement_timestamp()
                """,
                (MAX_ATTEMPTS,),
            )
            row = connection.execute(
                """WITH expired AS (
                    SELECT id FROM audits
                    WHERE state = 'RUNNING' AND attempts < %s AND lease_until <= statement_timestamp()
                    ORDER BY lease_until, id LIMIT 1 FOR UPDATE SKIP LOCKED
                ), ready AS (
                    SELECT id FROM audits
                    WHERE state IN ('PENDING', 'RETRY_WAIT') AND available_at <= statement_timestamp()
                        AND NOT EXISTS (SELECT 1 FROM expired)
                    ORDER BY available_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                ), candidate AS (
                    SELECT id FROM expired UNION ALL SELECT id FROM ready
                )
                UPDATE audits a SET state = 'RUNNING', attempts = a.attempts + 1,
                    claim_token = %s, lease_until = clock_timestamp() + %s * interval '1 second'
                FROM candidate WHERE a.id = candidate.id
                RETURNING a.id, a.revision_id, a.attempts, a.policy_version""",
                (MAX_ATTEMPTS, token, lease_seconds),
            ).fetchone()
        if row is None:
            return None
        return Claim(row["id"], row["revision_id"], token, row["attempts"], row["policy_version"])

    def load_call(self, revision_id: UUID) -> CallRevision:
        with self.pool.connection() as connection:
            row = connection.execute(
                "SELECT payload FROM call_revisions WHERE id = %s", (revision_id,)
            ).fetchone()
        if row is None:
            raise RuntimeError("Audit references missing revision")
        return CallRevision.model_validate(row["payload"])

    def complete(self, claim: Claim, evaluation: Evaluation) -> bool:
        with self.pool.connection() as connection:
            result = connection.execute(
                """UPDATE audits SET state = 'SUCCEEDED', verdict = %s, error_code = NULL,
                    completed_at = clock_timestamp(), lease_until = NULL, claim_token = NULL
                WHERE id = %s AND state = 'RUNNING' AND claim_token = %s
                    AND lease_until > clock_timestamp()""",
                (evaluation.verdict.value, claim.id, claim.token),
            )
            if result.rowcount != 1:
                return False
            if evaluation.findings:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO findings (audit_id, ordinal, item) VALUES (%s, %s, %s)",
                        [
                            (claim.id, ordinal, Jsonb(item.model_dump(mode="json")))
                            for ordinal, item in enumerate(evaluation.findings)
                        ],
                    )
        return True

    def fail(self, claim: Claim, code: str, *, retry: bool = False) -> None:
        state = JobState.RETRY_WAIT if retry and claim.attempts < MAX_ATTEMPTS else JobState.FAILED
        delay = min(2**claim.attempts, 30)
        with self.pool.connection() as connection:
            connection.execute(
                """UPDATE audits SET state = %s, error_code = %s, lease_until = NULL,
                    claim_token = NULL, available_at = clock_timestamp() + %s * interval '1 second',
                    completed_at = CASE WHEN %s = 'FAILED' THEN clock_timestamp() END
                WHERE id = %s AND state = 'RUNNING' AND claim_token = %s
                    AND lease_until > clock_timestamp()""",
                (state.value, code, delay, state.value, claim.id, claim.token),
            )
