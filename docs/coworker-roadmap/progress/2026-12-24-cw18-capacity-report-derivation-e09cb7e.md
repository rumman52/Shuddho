# CW-18 — derive existing capacity report from original measurements

- Objective: Rukh-05 Production Qualification Pass B5 requires measured simulated/live load and actual queue/provider/latency/cost observations. The existing capacity gate requires schema 1 aggregate reports but has no producer deriving those counts and percentiles from original per-task observations. Supply an offline reducer in the existing CLI (no new gate or load runner).
- Depends on existing schema 1 report/qualification, bounded strict input reader, immutable private writer, independently authorized observation and owner review; #1189 schema validation parity and #1185 candidate-bound health remain separately scoped open PRs.
- Base main `e09cb7ed6714506052f9af051eb395e72b9942f7`, branch `work/rukh05-capacity-report-derivation`, final exact PR head/CI in PR.
- Interfaces: `derive_report(value)` and `--measurements <original> --output <report>` derive existing report from sanitized opaque unique task/account/provider-attempt hashes and actual timestamps. Require ordered nonfuture observation window; reject duplicate or invalid identities, time, status, measurement fields; count every original task (including rejected, cancelled, pending/unknown); actual offered overlap by half-open intervals with end-before-start ties; distinct accounts, nearest-rank submission/complete/provider latencies; missing required observations remain unknown, never zero; unknown provider outcomes fail and reserve-only attempts retain charges; no live provider evidence in simulated mode. Old qualification CLI modes unchanged; report-only output, bind raw input/actual output digests and no-overwrite.
- Acceptance: source fixture 4 original attempts including rejected/pending, 2 distinct accounts, actual peak 2, 2 successes, 3 measured provider attempts (1 failed), 370 charged tokens including reservation; validate p95/p99, queue age, stale input time, receipt uniqueness, invalid source, unknown values, simulated mode, CLI exclusivity and immutable output.
- Initial RED: 15 added tests failed because reducer/CLI did not exist; 58 focused tests passed on addition, with final broad verification including two additional cases below.
- Files: existing capacity script and module tests, documentation, unique task note; no new state store, new provider, schema migration, secrets, customer inputs or telemetry.
- Boundaries: synthetic local source records only; no load execution, live staging requests, provider spend, deployment or activation. The reducer does not authenticate source truth/coverage, runtime identity or owner approval. Authentic independent original measurement and candidate-bound review still required before feeding report into the existing capacity workflow.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Integrated offline report derivation |
| Repository-verified | Pending CI | Focused and broad local counts below |
| Staging-verified | No | Real isolated synthetic load evidence needed |
| Production-qualified | No | Candidate/independent release evidence absent |
| Activated | No | No deployment or authority changes |

- Next: exact-head CI; operate authorized staging workload and derive from authenticated input when approved.
- Final broad source verification: 1,300 passed, zero skips/failures/errors; all eight required-module checks passed, including 17 new capacity derivation cases. No operated load claimed.
