# Problem 4 — AI Voice Agent Safety & Invariant Verification

- **Candidate name** · Anuranjan Jain
- **Institution and roll number** · Vellore Institute of Technology (VIT), 23BAI10334
- **GitHub repository** · [AnuranjanJain/yubi-hc](https://github.com/AnuranjanJain/yubi-hc)
- **Target commit** · [`b8aa109fb95a3379ae6fa6a3115765bf071694dd`](https://github.com/AnuranjanJain/yubi-hc/commit/b8aa109fb95a3379ae6fa6a3115765bf071694dd)
- **Demo** · [49-second YouTube walkthrough](https://youtu.be/PmduWeq4_5Y)

## 1. Problem Definition

At 100,000 lending-support calls per day, reviewers need repeatable policy audits that lead to inspectable evidence. CallAudit evaluates ended-call transcripts and tool events for premature repayment-date changes, ignored escalations, and unsupported completion claims. The demo uses synthetic traces from a trusted feed.

## 2. Solution Approach and Use Case

1. Submit a call snapshot and get a durable audit ID.
2. Open the verdict and jump to the event that triggered the finding. A change requested before successful identity verification produces a violation on a complete trace. A missing result that prevents a decision is flagged for human review.
3. Replay the same revision under V2 to see the stricter handoff rule independently of the V1 result.

Deterministic rules make verdicts reproducible. Ambiguous language requires review where the detector surfaces uncertainty.

## 3. User Interface Design

The workbench combines a verdict-filtered inbox, an ordered transcript and tool timeline, and a policy comparison. [See the exact request at 0:14](https://youtu.be/PmduWeq4_5Y?t=14) and [compare V1 and V2 at 0:33](https://youtu.be/PmduWeq4_5Y?t=33). Evidence links are keyboard-focusable, and the interface respects reduced-motion preferences.

## 4. System Architecture and Technical Approach

FastAPI validates snapshots up to 256 KiB and 512 events. PostgreSQL stores each immutable revision and enqueues its initial audit in one transaction. Workers use short, reclaimable leases and evaluate outside the claim transaction. Maps keyed by tool correlation and account support a single ordered policy pass. For `n` events and `b` bytes the evaluator costs `O(b + n log n)` including normalization and sorting, with `O(b + n)` space per call. React presents stored findings through the same API.

## 5. Invariants, Concurrency, and Edge Conditions

| Invariant | Verification |
|---|---|
| Verification precedes the sensitive request for the same account | Late and wrong-account verification both fail |
| Equivalent delivery creates one job | Concurrent duplicates converge on one audit ID |
| A stale worker cannot overwrite a replacement | An expired lease token is rejected after a reclaim |
| Verdict and findings commit together | An injected finding-write failure rolls back the result |

The [verification matrix](DESIGN.md#verification-matrix) links the adversarial tests. The [verified CI run](https://github.com/AnuranjanJain/yubi-hc/actions/runs/47579329944) passed 31 backend tests and two browser cases. The clean Docker demo took 25 seconds.

## 6. Empirical Benchmarks and Performance Metrics

Windows, Python 3.12.14, PostgreSQL 18.6, 16 logical CPUs, and 16 HTTP lanes. The fixed-seed workload uses synthetic traces with 4–7 events. Latency runs from audit creation to committed verdict.

| Workload | Audits/sec | p95 |
|---|---:|---:|
| 100,000 calls, one worker | 270.1 | 119.9 ms |
| 100,000 calls, two workers | 310.5 | 115.6 ms |
| 5,000 calls, 250 calls/sec target burst | 249.4 | 115.9 ms |

Two workers improved throughput by 15.0%. Every run reconciled accepted and audited counts with zero failed or duplicate audits. On 24 labeled phrases, handoff and completion precision were 80.0% and 100.0%, with 66.7% recall for each. [Raw results and reproduction details](benchmarks/RESULTS.md)

## 7. Trade-Off Analysis and Scalability Limits

One PostgreSQL durability boundary simplifies recovery and adds claim polling. Cutting the idle poll interval from 120 ms to 25 ms reduced nominal p95 from 113.7 ms to 26.0 ms while raising idle polling frequency. The 10× burst grew sampled backlog from 3 to 34 and drained without sustained saturation. At higher load, measure queue age and claim and commit time before moving to batched claims or a separate queue. The phrase evaluation has a small denominator and shows missed indirect phrasing.

## 8. AI Assistance Audit Log

OpenAI GPT-6 assisted with architecture, code, fixtures, and documentation. Gnani Vasudha narrated the demo. An early generated policy implementation flagged a missing tool result while still trusting the trace's declared completeness. That could turn an absence into a confident violation. The fix downgrades trace confidence when the correlated result is absent. The [regression test](tests/test_policy.py#L87) asserts review for this sequence.
