# CallAudit

CallAudit audits completed AI lending-support calls and links each finding to evidence. It is a submission for **Yubi Problem 4 — AI Voice Agent Safety & Invariant Verification**.

## Run the sample

With Docker Engine and Compose available, run this from the repository root:

```sh
docker compose run --build --rm demo
```

The command builds the app, starts PostgreSQL, migrates the schema, starts the API and worker, and asserts the four sample verdicts. Open the [review workbench](http://127.0.0.1:8000/) to inspect the same audits. `docker compose down` stops the services and keeps the demo data.

| Sample call | Expected result |
|---|---|
| Verified repayment change | Pass |
| Change before verification | Violation at the repayment-date tool request |
| Incomplete tool evidence | Review required |
| Human handoff | Pass in V1, violation when replayed in V2 |

Filter to violations and choose **View evidence** to jump to the tool request. Open the incomplete call to see why it needs review. Then open the V1 human-handoff audit and select **Replay with V2** to compare both verdicts.

The sample feed is synthetic. The demo expects ended-call snapshots from a trusted source and covers transcript and tool events. Its loopback binding and isolated database are intended for local evaluation.

## Architecture

`call snapshot → FastAPI → PostgreSQL revision and job → Python worker → findings → React workbench`

The API and worker share immutable input revisions and versioned policy semantics. PostgreSQL leases fence stale workers, and findings and verdicts commit atomically. The evaluator runs over source sequence order. Turn-level text classification is a bounded heuristic with measured limits. See [the design](DESIGN.md) for the contract, failure behavior, and complexity.

API documentation is served at [localhost:8000/docs](http://127.0.0.1:8000/docs). The browser and CLI use the same ingestion, worker, and result paths.

## Develop without Docker

Use Python 3.12, `uv`, Node.js 24, and a PostgreSQL 18 database dedicated to CallAudit. Set `CALLAUDIT_DATABASE_URL` to its connection string and put `src` on `PYTHONPATH` (`export PYTHONPATH=src` in bash or `$env:PYTHONPATH = 'src'` in PowerShell).

```sh
uv sync --locked
npm --prefix web ci --no-audit --no-fund
npm --prefix web run build
uv run --locked python -m callaudit migrate
uv run --locked python -m uvicorn callaudit.api:app --host 127.0.0.1 --port 8000
```

With the API running, start `uv run --locked python -m callaudit.worker` in a second shell with the same environment. Run `uv run --locked python -m callaudit demo` to submit and assert the sample from a third shell.

## Verify and benchmark

```sh
uv run --locked ruff check src tests benchmarks
uv run --locked ruff format --check src tests benchmarks
uv run --locked mypy src
uv run --locked pytest -q
npm --prefix web run build
npm --prefix web exec playwright install -- --only-shell chromium
npm --prefix web run test:e2e
```

Set `CALLAUDIT_TEST_DATABASE_URL` to a dedicated PostgreSQL database to run the integration tests. They create and remove isolated test schemas. Browser tests require the running API and worker and use the real sample feed at 1440 px and 390 px.

```sh
uv run --locked python benchmarks/local_run.py --workers 1 --calls 100000 --label one-worker --output one-worker.json
uv run --locked python benchmarks/local_run.py --workers 2 --calls 100000 --label two-workers --output two-workers.json
uv run --locked python benchmarks/language_eval.py
```

The scale driver requires `CALLAUDIT_DATABASE_URL` and uses a fresh isolated schema per run. It launches actual API and worker processes, streams seeded calls through HTTP, reconciles committed audits, and measures end-to-end latency, backlog, retries, and process memory. Use `--rate 25 --calls 500` and `--rate 250 --calls 5000` for the equal-duration load comparison. Use a dedicated benchmark database on an otherwise idle host for comparisons. See [measured results](benchmarks/RESULTS.md).
