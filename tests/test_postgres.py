import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from callaudit.api import BODY_LIMIT, app
from callaudit.domain import Verdict
from callaudit.policy import DEFAULT_POLICY, POLICIES, evaluate
from callaudit.samples import sample_calls
from callaudit.store import Conflict, Store, migrate
from callaudit.worker import work_once


@pytest.fixture
def store(monkeypatch):
    base = os.environ.get("CALLAUDIT_TEST_DATABASE_URL")
    if not base:
        pytest.skip("requires CALLAUDIT_TEST_DATABASE_URL for PostgreSQL integration")
    schema = "test_" + uuid4().hex
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        url = make_conninfo(base, options=f"-csearch_path={schema}")
        monkeypatch.setenv("CALLAUDIT_DATABASE_URL", url)
        migrate()
        target = Store(url)
        target.open()
        try:
            yield target
        finally:
            target.close()
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_concurrent_duplicate_submissions_create_one_job(store):
    call, _ = sample_calls()["verified-change"]
    barrier = Barrier(6)

    def submit():
        barrier.wait(timeout=5)
        return store.accept(call)

    with ThreadPoolExecutor(max_workers=6) as pool:
        tickets = list(pool.map(lambda _: submit(), range(6)))
    assert len({ticket.id for ticket in tickets}) == 1
    assert sum(ticket.created for ticket in tickets) == 1
    assert store.counts() == {"PENDING": 1}


def test_same_revision_conflict_keeps_original(store):
    call, _ = sample_calls()["verified-change"]
    first = store.accept(call)
    with pytest.raises(Conflict):
        store.accept(call.model_copy(update={"completeness": "incomplete"}))
    assert store.accept(call).id == first.id


def test_expired_worker_cannot_commit_or_fail_replacement(store):
    call, _ = sample_calls()["change-before-verification"]
    accepted = store.accept(call)
    first = store.claim()
    assert first is not None
    with store.pool.connection() as connection:
        connection.execute("UPDATE audits SET lease_until = clock_timestamp()")
    second = store.claim()
    assert second is not None and second.id == first.id and second.token != first.token
    output = evaluate(call, POLICIES[DEFAULT_POLICY])
    assert not store.complete(first, output)
    store.fail(first, "STALE_FAILURE")
    assert store.complete(second, output)
    detail = store.detail(accepted.id)
    assert detail["verdict"] == "VIOLATION"
    assert len(detail["findings"]) == 1
    assert detail["attempts"] == 2


def test_process_exit_after_claim_recovers_accepted_audit(store):
    call, _ = sample_calls()["change-before-verification"]
    accepted = store.accept(call)
    environment = {**os.environ, "PYTHONPATH": "src"}
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os; from callaudit.store import Store, database_url; "
            "s = Store(database_url()); s.open(); assert s.claim() is not None; os._exit(0)",
        ],
        env=environment,
        check=True,
        timeout=10,
    )
    assert store.detail(accepted.id)["state"] == "RUNNING"
    with store.pool.connection() as connection:
        connection.execute(
            "UPDATE audits SET lease_until = clock_timestamp() WHERE id = %s",
            (accepted.id,),
        )
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from callaudit.store import Store, database_url; from callaudit.worker import work_once; "
            "s = Store(database_url()); s.open(); assert work_once(s); s.close()",
        ],
        env=environment,
        check=True,
        timeout=10,
    )
    assert store.counts() == {"VIOLATION": 1}
    assert len(store.detail(accepted.id)["findings"]) == 1


def test_failed_result_write_rolls_back_state_and_findings(store):
    call, _ = sample_calls()["change-before-verification"]
    accepted = store.accept(call)
    claim = store.claim()
    with store.pool.connection() as connection:
        connection.execute("ALTER TABLE findings ADD CHECK (ordinal <> 0)")
    with pytest.raises(psycopg.errors.CheckViolation):
        store.complete(claim, evaluate(call, POLICIES[DEFAULT_POLICY]))
    detail = store.detail(accepted.id)
    assert detail["state"] == "RUNNING"
    assert detail["findings"] == []


def test_exhausted_lease_is_terminal_without_verdict(store):
    call, _ = sample_calls()["verified-change"]
    audit = store.accept(call)
    assert store.claim()
    with store.pool.connection() as connection:
        connection.execute("UPDATE audits SET lease_until = clock_timestamp(), attempts = 3")
    assert store.claim() is None
    detail = store.detail(audit.id)
    assert detail["state"] == "FAILED"
    assert detail["error_code"] == "LEASE_EXHAUSTED"
    assert detail["verdict"] is None


def test_http_ingest_pagination_and_replay(store):
    handoff, _ = sample_calls()["human-handoff"]
    with TestClient(app) as http:
        response = http.post("/api/v1/call-revisions", json=handoff.model_dump(mode="json"))
        assert response.status_code == 202
        audit_url = response.headers["Location"]
        assert (
            http.post("/api/v1/call-revisions", json=handoff.model_dump(mode="json")).status_code
            == 200
        )
        assert http.get(audit_url).json()["state"] == "PENDING"
        assert work_once(store)
        assert http.get(audit_url).json()["verdict"] == Verdict.PASS
        replay = http.post(audit_url + "/replays", json={"policy_version": "repayment-v2"})
        assert replay.status_code == 202
        assert work_once(store)
        assert http.get(replay.headers["Location"]).json()["verdict"] == Verdict.VIOLATION
        assert http.get(audit_url).json()["verdict"] == Verdict.PASS
        first_page = http.get("/api/v1/audits?limit=1").json()
        second_page = http.get(
            "/api/v1/audits", params={"cursor": first_page["next_cursor"]}
        ).json()
        assert second_page["items"][0]["id"] != first_page["items"][0]["id"]
        assert second_page["next_cursor"] is None
        assert len(http.get("/api/v1/audits?verdict=VIOLATION").json()["items"]) == 1


def test_invalid_and_oversized_inputs_do_not_enqueue(store):
    with TestClient(app) as http:
        url = "/api/v1/call-revisions"
        response = http.post(
            url, content=b"x" * (BODY_LIMIT + 1), headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 413
        assert (
            http.post(url, json={"unknown": "password: secret"}).json()["detail"]
            == "INVALID_CALL_REVISION"
        )
        assert http.get("/api/v1/audits?cursor=bad").status_code == 422
    assert store.counts() == {}
