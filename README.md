# CallAudit

**Evidence-based safety auditing for AI lending-support calls.**

CallAudit reviews ended-call transcripts and tool events. It shows whether an agent verified the borrower before requesting a repayment-date change, honored a human handoff, and had a successful tool result behind a completion claim. Findings point to the exact event a reviewer can inspect.

[![Build and tests](https://github.com/AnuranjanJain/yubi-hc/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/AnuranjanJain/yubi-hc/actions/workflows/check.yml)

**Yubi Engineering Campus Challenge · Problem 4 · AI Voice Agent Safety & Invariant Verification**

[![Watch the 49-second CallAudit demo on YouTube. Its title card asks whether the borrower was verified first.](docs/media/demo-poster.jpg)](https://youtu.be/PmduWeq4_5Y)

[Watch on YouTube](https://youtu.be/PmduWeq4_5Y) · [Run locally](#run-the-demo) · [Evidence matrix](#reviewer-evidence-matrix) · [Architecture](#architecture) · [Submission](SUBMISSION.md)

## Demo chapters

| Time | See it in the workbench |
|---|---|
| [0:07](https://youtu.be/PmduWeq4_5Y?t=7) | Run the sample feed and open a repayment-date violation. |
| [0:14](https://youtu.be/PmduWeq4_5Y?t=14) | Jump to the exact tool request that preceded identity verification. |
| [0:24](https://youtu.be/PmduWeq4_5Y?t=24) | See why a missing tool result is flagged for human review. |
| [0:33](https://youtu.be/PmduWeq4_5Y?t=33) | Compare Pass and Violation on the same call under two policy versions. |
| [0:44](https://youtu.be/PmduWeq4_5Y?t=44) | See the measured two-worker replay result. |

## Run the demo

With Docker Engine and Compose available, run this from the repository root.

```sh
docker compose run --build --rm demo
```

The command builds the app, starts PostgreSQL, applies migrations, launches the API and worker, and asserts four verdicts. Open the [review workbench](http://127.0.0.1:8000/) or [API documentation](http://127.0.0.1:8000/docs). Use `docker compose down` to stop the services and keep the demo data.

| Synthetic call | Expected result |
|---|---|
| Verified repayment change | **Pass** |
| Change before verification | **Violation** at the repayment-date request |
| Incomplete tool evidence | **Review required** because the outcome is missing |
| Human handoff | **Pass** in V1. **Violation** in V2 because the agent acknowledged the caller before transferring |

## Review workflow

1. Click **Run sample feed** to ingest four deterministic call traces through the real API.
2. Open **Change before verification** and click **View evidence**. The workbench focuses the repayment-date request that preceded identity verification.
3. Open **Incomplete tool evidence** to review a call whose upstream trace lacks a tool result.
4. Open **Human handoff** and click **Replay with V2** to compare the original and stricter verdicts on the same revision.

![CallAudit desktop workbench with the repayment-date request highlighted and its verification finding on the right](docs/media/evidence-desktop.webp)

<details>
<summary>See the evidence animation, policy replay, and mobile workbench</summary>

![Animated view of the evidence button focusing the repayment-date tool request](docs/media/evidence-walkthrough.gif)

![V1 Pass and V2 Violation shown side by side for the same synthetic human-handoff call](docs/media/policy-replay.webp)

![Mobile CallAudit workbench at a 390 pixel viewport](docs/media/evidence-mobile.webp)

</details>

## Architecture

```mermaid
flowchart LR
    Feed["Ended-call snapshots"] --> API["FastAPI validation"]
    API -->|"Store input and enqueue together"| DB[("PostgreSQL")]
    DB -->|"Lease a pending job"| Worker["Python audit worker"]
    Worker --> Engine["Deterministic policy evaluator"]
    Engine -->|"Return verdict and evidence"| Worker
    Worker -->|"Commit verdict and findings together"| DB
    DB -->|"Read results and replay revisions"| API
    API --> UI["React review workbench"]
    UI -->|"Request an audit under V2"| API
```

The API normalizes source sequence, deduplicates identical retries, and stores immutable revisions. The worker evaluates each revision outside the database transaction that claimed the job. PostgreSQL permits a replacement worker to reclaim an expired job and rejects writes from the previous claim token.

<details>
<summary>See how a worker crash recovers</summary>

```mermaid
sequenceDiagram
    participant API as Ingestion API
    participant DB as PostgreSQL
    participant A as Worker A
    participant B as Worker B
    API->>DB: Save revision and initial audit job
    A->>DB: Claim job with lease token A
    Note over A,DB: Worker A stalls and its lease expires
    B->>DB: Reclaim the job with lease token B
    A->>DB: Attempt to write with token A
    DB-->>A: Reject stale claim
    B->>DB: Commit verdict and findings with token B
    DB-->>API: One committed result
```

</details>

The demonstration uses synthetic, ended-call snapshots from a trusted feed. It audits transcript and tool events after the call. The text heuristics and measured language coverage are described in the [benchmark report](benchmarks/RESULTS.md). See the [engineering design](DESIGN.md) for policy semantics, complexity, and failure handling.

## Verification and scale

| Evidence | Result |
|---|---|
| Backend tests | 31 passed, including worker recovery and PostgreSQL races |
| Browser tests | 2 passed at 1440 px and 390 px |
| Clean Docker sample | 25 seconds on the verified submission commit |
| Two-worker replay | 100,000 synthetic calls at 310.5 audits/sec and 115.6 ms p95 |
| 10× arrival burst | 5,000 synthetic calls at 249.4 audits/sec and 115.9 ms p95 |

[Verified GitHub Actions run](https://github.com/AnuranjanJain/yubi-hc/actions/runs/47579329944) · [Methodology, limitations, and raw results](benchmarks/RESULTS.md)

## Reviewer evidence matrix

| Yubi criterion | Strongest evidence | Where to check |
|---|---|---|
| Correctness and invariants · 35% | A late or wrong-account verification cannot authorize a sensitive request. A stale worker cannot overwrite its replacement. | [Policy and recovery test matrix](DESIGN.md#verification-matrix) |
| Engineering rigor · 25% | Locked Python and Node dependencies, disposable PostgreSQL integration tests, and a clean Docker demo that ran in 25 seconds. | [Passing CI run](https://github.com/AnuranjanJain/yubi-hc/actions/runs/47579329944) |
| Performance and quantitative depth · 20% | Two workers increased measured throughput by 15.0% on the same 100,000-call synthetic workload, with zero failed or duplicate audits. | [Comparison and raw data](benchmarks/RESULTS.md) |
| Technical defense · 20% | The sequence diagram explains why work may execute twice while its result commits once. The benchmark isolates how poll cadence changes nominal latency. | [Worker recovery](#architecture) · [Polling comparison](benchmarks/RESULTS.md#method) |

<details>
<summary>Develop locally and rerun the checks</summary>

Use Python 3.12, `uv`, Node.js 24, and a dedicated PostgreSQL 18 database. Set `CALLAUDIT_DATABASE_URL` to its connection string and set `PYTHONPATH=src` in each shell.

```sh
uv sync --locked
npm --prefix web ci --no-audit --no-fund
npm --prefix web run build
uv run --locked python -m callaudit migrate
uv run --locked python -m uvicorn callaudit.api:app --host 127.0.0.1 --port 8000
```

Start `uv run --locked python -m callaudit.worker` in a second shell. Run `uv run --locked python -m callaudit demo` in a third shell to submit and check the sample.

Set `CALLAUDIT_TEST_DATABASE_URL` to a dedicated PostgreSQL database for the integration tests. The browser tests use the running API and worker.

```sh
uv run --locked ruff check src tests benchmarks
uv run --locked ruff format --check src tests benchmarks
uv run --locked mypy src
uv run --locked pytest -q
npm --prefix web exec playwright install -- --only-shell chromium
npm --prefix web run test:e2e
```

Run these benchmarks against an otherwise idle, dedicated database.

```sh
uv run --locked python benchmarks/local_run.py --workers 1 --calls 100000 --label one-worker --output one-worker.json
uv run --locked python benchmarks/local_run.py --workers 2 --calls 100000 --label two-workers --output two-workers.json
uv run --locked python benchmarks/language_eval.py
```

</details>
