import argparse
import logging
import time

from psycopg import Error, OperationalError
from psycopg_pool import PoolTimeout
from pydantic import ValidationError

from .policy import POLICIES, evaluate
from .store import Store, database_url

log = logging.getLogger(__name__)
DEFAULT_IDLE_POLL_SECONDS = 0.12


def work_once(store: Store) -> bool:
    claim = store.claim()
    if claim is None:
        return False
    try:
        evaluation = evaluate(store.load_call(claim.revision_id), POLICIES[claim.policy_version])
        committed = store.complete(claim, evaluation)
    except (OperationalError, PoolTimeout):
        # If this write fails too, the lease remains recoverable.
        store.fail(claim, "TRANSIENT_DATABASE_ERROR", retry=True)
        log.warning("audit_retry audit_id=%s attempt=%s", claim.id, claim.attempts)
    except (Error, ValidationError, KeyError, RuntimeError) as error:
        store.fail(claim, "EVALUATION_ERROR")
        log.error("audit_failed audit_id=%s error_type=%s", claim.id, type(error).__name__)
    else:
        log.debug(
            "audit_completed audit_id=%s verdict=%s committed=%s",
            claim.id,
            evaluation.verdict,
            committed,
        )
    return True


def run(idle_poll_seconds: float) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = Store(database_url(), max_size=2)
    store.open()
    try:
        while True:
            try:
                if not work_once(store):
                    time.sleep(idle_poll_seconds)
            except (OperationalError, PoolTimeout):
                log.warning("worker_database_unavailable")
                time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the CallAudit job worker")
    parser.add_argument("--idle-poll-seconds", type=float, default=DEFAULT_IDLE_POLL_SECONDS)
    args = parser.parse_args()
    if not 0.01 <= args.idle_poll_seconds <= 5:
        parser.error("idle poll interval must be between 0.01 and 5 seconds")
    run(args.idle_poll_seconds)
