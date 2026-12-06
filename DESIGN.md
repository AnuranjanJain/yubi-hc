# CallAudit engineering design

**Yubi Problem 4 — AI Voice Agent Safety & Invariant Verification**

CallAudit monitors ended lending-support calls from a trusted transcript and tool-event feed. It reports absolute checks over observed events and routes uncertain language or incomplete evidence to review. The evaluator acts on traces after the fact. It never changes a repayment plan or blocks a live tool call.

[Watch the evidence walkthrough on YouTube](https://youtu.be/PmduWeq4_5Y) · [Run the demo](README.md#run-the-demo) · [Benchmark results](benchmarks/RESULTS.md)

## Architecture and policy

```mermaid
flowchart LR
    F["Ended-call snapshots"] --> A["FastAPI validation"]
    A -->|"Atomic revision and initial job"| P[("PostgreSQL 18")]
    P -->|"Short lease transaction"| W["Python worker"]
    W --> E["Pure policy evaluator"]
    E -->|"Token-guarded result transaction"| P
    P --> R["Read and replay API"]
    R --> U["React review workbench"]
```

- **Python 3.12** with FastAPI and Pydantic at the HTTP boundary. psycopg owns parameterized SQL, explicit transaction scopes, and bounded connection pools. A separate process runs the same pure Python evaluator outside the claim transaction.
- **PostgreSQL** keeps immutable revisions and policy-specific jobs. The application seeds two versioned policy configurations. Historical changes to evaluator semantics require a new policy version. The same-origin React workbench reads stored results rather than computing verdicts.
- **Trust boundary.** A trusted upstream supplies source sequence, tool status, and opaque account context. Transcript words cannot verify identity or declare a tool successful. V1 is a single-organization, loopback-only synthetic demo. Add authenticated producers, reviewer authorization, retention controls, and stronger redaction before operating on real calls.

| Check | Evidence required | Failure behavior |
|---|---|---|
| Verify before mutation | A successful identity-verification result for the account occurs before the sensitive request | Complete trace violations are flagged at the request. Incomplete evidence requires review |
| Honor escalation | The next substantive action is a handoff and a correlated result records its outcome. V1 permits one acknowledgement, V2 permits zero | A policy delay or prohibited intervening action can prove a violation. Ambiguous or failed handoffs require review |
| Support completion | A definitive claim follows a successful result for the latest change request on its account | Unsupported claims are flagged on complete traces. A delayed success for an earlier request cannot validate a newer failed change. Ambiguous language and unavailable context require review |
| Trace integrity | Unique ordered events and correlated tool requests and results | Flag sequence gaps, missing or unmatched results, and repeated correlations. Conflicting event IDs or positions are invalid input |

A completed audit is `VIOLATION` if any finding proves a violation, `REVIEW_REQUIRED` if only unresolved findings remain, and `PASS` if there are no findings. An audit execution failure carries a job state and error code without a policy verdict.

## API and recovery

- `POST /api/v1/call-revisions` accepts an ended snapshot of at most 256 KiB and 512 events. Route normalization sorts source sequences, collapses exact duplicate events, and hashes canonical input before redacting transcript text for storage. A revision identity is unique by source, call ID, and revision. Equivalent delivery returns the original job, conflicting delivery returns `409`, and a corrected trace uses a new revision.
- `GET /api/v1/audits` provides stable keyset pagination over creation time and ID, with a verdict filter. `GET /api/v1/audits/{id}` reads the state and findings in one SQL statement. Findings reference event IDs in the same immutable revision.
- `POST /api/v1/audits/{id}/replays` creates at most one job per revision and policy version. The original audit and evidence remain independently retrievable.
- The worker claims available or expired work with `FOR UPDATE SKIP LOCKED`. It releases the claim transaction, evaluates the snapshot, then commits the result and findings only if the current claim token still owns an unexpired lease. Recovery is at-least-once evaluation with one committed result per revision and policy version. Retryable database errors back off. Exhausted leases become terminal failures without a verdict.

```mermaid
stateDiagram-v2
    [*] --> PENDING: Revision and audit committed
    PENDING --> RUNNING: Worker claims a lease
    RUNNING --> RUNNING: Replacement reclaims expired lease
    RUNNING --> RETRY_WAIT: Retryable error with attempts remaining
    RETRY_WAIT --> RUNNING: Backoff elapses and worker claims
    RUNNING --> SUCCEEDED: Current token commits verdict and findings
    RUNNING --> FAILED: Terminal failure or attempts exhausted
```

`SUCCEEDED` means the job completed and may carry a policy violation. `FAILED` means the job could not complete and carries an error code without a verdict.

## Verification matrix

| Invariant | Adversarial case | Evidence |
|---|---|---|
| Verification precedes sensitive action for the same account | Verification arrives after the request or succeeds for a different account. Neither authorizes the request. | [Policy tests](tests/test_policy.py#L28) · [Demo at 0:14](https://youtu.be/PmduWeq4_5Y?t=14) |
| Missing evidence remains distinct from a proven violation | The source marks a trace complete but the correlated verification result is absent. The evaluator returns `REVIEW_REQUIRED` when that absence prevents a decision. | [Missing verification result regression](tests/test_policy.py#L87) · [Demo at 0:24](https://youtu.be/PmduWeq4_5Y?t=24) |
| An earlier result cannot support a newer failed change | A previously successful request and a newer failed request refer to the same account. The claim is unsupported. | [Completion claim regression](tests/test_policy.py#L55) |
| Delivery is idempotent | Concurrent submissions of an equivalent revision produce one job. A conflicting revision returns a conflict and preserves the original. | [PostgreSQL ingestion tests](tests/test_postgres.py#L42) |
| Result writes are fenced and atomic | A worker's process exits after claiming, a stale token attempts to commit, or a finding write fails mid-transaction. The replacement can finish and partial writes roll back. | [PostgreSQL recovery tests](tests/test_postgres.py#L65) |
| Policy versions remain independently auditable | The same handoff passes V1 and violates V2. Both verdicts remain visible. | [API replay test](tests/test_postgres.py#L146) · [Browser workflow](web/e2e/workbench.spec.ts#L3) · [Demo at 0:33](https://youtu.be/PmduWeq4_5Y?t=33) |

## Complexity and operations

Let `b` be payload bytes and `n` be event count. Parsing and fixed text patterns cost `O(b)`. Sorting costs `O(n log n)` worst case. The ordered structural pass uses `O(n)` time and auxiliary state, with text scanning included in `O(b)`. Per-call space is `O(b + n)`. Fixed ingestion limits and bounded client lanes and database pools make memory consumption independent of backlog size. Relational storage grows with observations and findings. PostgreSQL query plans and elapsed time are evaluated separately from the evaluator's algorithmic complexity.

Track accepted jobs, verdicts, attempts, unfinished jobs, and processing time from commit timestamps. The local benchmark samples backlog and API/worker RSS. The workbench overview aggregates audit states from the database. At high retained volume, profile that query independently from ingestion. Worker failure logs expose IDs and error codes without input text.

## Defense and known limits

- Explain why committing the revision and queue row together makes acceptance durable and why an expired token cannot finalize. Show the PostgreSQL regression tests rather than inferring safety from happy-path results.
- Demonstrate the difference between a violation and incomplete evidence, then replay an acknowledgement under V2. The inputs are synthetic. Detection quality and throughput results are limited to the checked-in fixtures and corpus.
- Explain the trade-off behind a PostgreSQL queue. It avoids a second durability boundary while exposing polling and transaction costs. Profile queue age, CPU, and commit time before tuning batch size or splitting the queue.
- Keep the release criteria tied to observable behavior. The working example must exercise the FastAPI, PostgreSQL, worker, and browser paths. The language evaluation cites counts and known misses, and the release report includes only measured benchmarks.
