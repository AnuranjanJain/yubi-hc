# Problem 4 — AI Voice Agent Safety & Invariant Verification

- **Candidate name** · Anuranjan Jain
- **Institution and roll number** · Vellore Institute of Technology (VIT), 23BAI10334
- **GitHub repository** · [AnuranjanJain/yubi-hc](https://github.com/AnuranjanJain/yubi-hc)
- **Target commit** · Exact SHA supplied in the coordinator submission.

## 1. Problem definition

At 100,000 lending-support calls per day, reviewers need repeatable policy audits and evidence they can inspect. CallAudit monitors ended-call traces for unsafe repayment-date changes, ignored escalations, and unsupported completion claims.

## 2. Solution and use case

Submit a call revision and receive an audit ID. Open the verdict, jump to the relevant evidence, and replay the same call under a stricter policy. A change requested before verification is a violation on a complete trace. Missing evidence routes the call to review. Versioned replay preserves the original outcome.

## 3. User interface

The responsive review workbench offers a verdict-filtered inbox, an ordered transcript and tool timeline, and a side-by-side replay. Findings link to focusable events. Motion follows the user's reduced-motion setting.

## 4. Architecture and technical approach

FastAPI validates capped snapshots. PostgreSQL accepts the revision and initial job atomically. Separate Python workers claim due jobs and evaluate deterministic rules over source sequence order. The evaluator uses maps keyed by tool correlation and account. For `n` events and `b` payload bytes, the full pass costs `O(b + n log n)` including sorting and uses `O(b + n)` space. React renders persisted evidence through the same API.

## 5. Invariants and edge cases

Verification must precede the sensitive request for the same account. An earlier matching tool result must support a completion claim. Duplicate revisions produce one initial job. A reclaimed lease fences the stale worker. Verdict and findings either commit together or roll back together. Tests cover shuffled events, incomplete traces, negations, concurrent ingestion, expired claims, and failed result writes.

## 6. Empirical benchmarks

On Windows with PostgreSQL 18.6 and 16 HTTP lanes, one worker audited 100,000 seeded snapshots at 270.1 calls/sec with 119.9 ms p95. Two workers audited the same workload at 310.5 calls/sec with 115.6 ms p95. The 250 calls/sec target burst audited all 5,000 calls at 249.4 calls/sec and 115.9 ms p95. No accepted audits failed or duplicated. On 24 labeled phrases, handoff/completion precision was 80.0%/100.0% and recall was 66.7% each. The [benchmark report](benchmarks/RESULTS.md) records assumptions, denominators, and limitations.

## 7. Trade-offs and scalability

A PostgreSQL queue keeps scheduling and ingestion in the same durability boundary. At nominal load, shortening the idle poll from 120 ms to 25 ms reduced p95 from 113.7 ms to 26.0 ms. The 10× burst grew the sampled backlog from 3 to 34 and drained. Profile claim and commit latency at higher sustained loads before tuning batching or adding a broker. Transcript heuristics surface some ambiguity for human review and miss implicit phrasing.

## 8. AI assistance audit

OpenAI GPT-6 assisted with architecture, code, fixtures, and documentation. An early generated policy implementation flagged a missing tool result for review but still treated the trace as complete when deciding whether absence proved a violation. The implementation now downgrades that integrity assumption when the correlated result is absent. The missing-verification-result regression asserts review for this sequence.
