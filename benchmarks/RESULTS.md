# CallAudit benchmark results

[Benchmark highlights in the demo at 0:44](https://youtu.be/PmduWeq4_5Y?t=44)

## Method

Each row is one local Windows run on a 16-logical-CPU AMD host with Python 3.12.14 and PostgreSQL 18.6. The driver submitted 4–7-event synthetic call snapshots over loopback HTTP using 16 bounded request lanes, a fresh PostgreSQL schema, and seed `20261206`. The two full runs use the same fixture mix. The four fixture families cover a supported change, a premature change, an incomplete trace, and a valid V1 handoff. The API and worker processes are real. Latency starts when PostgreSQL creates the audit job and ends when the worker commits its verdict. No network or model inference upstream of the trace feed is included.

| Workload | Workers | Audited | Audits/sec | p50 ms | p95 ms | p99 ms | Peak sampled backlog | Drain s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Unthrottled [one-worker baseline](one-worker.json) | 1 | 100,000 | 270.11 | 66.1 | 119.9 | 273.0 | 198 | 1.30 |
| Unthrottled [two-worker comparison](two-workers.json) | 2 | 100,000 | 310.52 | 62.0 | 115.6 | 120.8 | 42 | 1.45 |
| [25 calls/sec nominal](nominal.json) | 2 | 500 | 24.99 | 56.7 | 113.7 | 118.8 | 3 | 0.05 |
| [250 calls/sec burst](burst.json) | 2 | 5,000 | 249.37 | 60.8 | 115.9 | 120.4 | 34 | 0.06 |
| [25 calls/sec, 25 ms poll](fast-poll.json) | 2 | 500 | 24.98 | 15.5 | 26.0 | 27.5 | 2 | 0.05 |

All runs reconciled accepted and audited counts with **zero failed, duplicate, or outstanding audits**, and no HTTP or worker retries. Two workers increased observed full-run throughput by **15.0%** and reduced p99 from **273.0 ms to 120.8 ms**. The 10× burst lasted approximately 20 seconds. The backlog grew from a sampled peak of 3 to 34 and drained within the next observed interval, so this test did not reach sustained queue saturation.

Idle polling was a measurable source of nominal latency. Shortening the poll interval from **120 ms to 25 ms** at the same 25 calls/sec target lowered p95 from **113.7 ms to 26.0 ms**. The default remains 120 ms to limit idle database traffic. Run the worker with `--idle-poll-seconds 0.025` when the latency budget warrants testing a faster cadence.

The corrected burst sampler recorded peak process-tree working sets of **75.4 MiB for the API** and **57.6 and 57.5 MiB for the workers**. These include Windows Python launchers. The first two artifacts retained launcher-only samples and do not support a full-run working-set claim. Backlog and memory peaks are sampled once per second. This is a single run per configuration on the short synthetic traces above.

## PostgreSQL query plans

An `EXPLAIN (COSTS OFF)` snapshot during ingestion showed an index-only scan on `audits_available_idx` for the eligible-work lookup, with `available_at <= statement_timestamp()` as the index condition. The verdict-filtered inbox probe used `audits_verdict_idx` through a bitmap scan and sorted the matched rows by `created_at, id`. This explains the access paths used in that snapshot. Profile actual claim, commit, and inbox latencies on longer traces and deeper queues before attributing a production bottleneck.

## Language coverage

The [independently specified phrase labels](language_cases.json) and [predictions](language-results.json) cover 12 phrases for each rule. Explicit-intent precision was **80.0%** for handoff and **100.0%** for completion. Recall was **66.7%** for each. Review rates were **25.0%** and **16.7%** respectively. Abbreviated handoff requests went to review, and the detector missed indirect completion wording. These are fixture-level measurements with small denominators.

## Release verification

The local suite passed 31 backend tests against PostgreSQL, including abrupt process exit and lease recovery, plus both Playwright viewports against the working API and worker. The four-call native demo passed. The final GitHub Actions run passed and completed the clean-container sample in 25 seconds, within the challenge's three-minute limit. [Verified GitHub Actions run](https://github.com/AnuranjanJain/yubi-hc/actions/runs/47579329944)
