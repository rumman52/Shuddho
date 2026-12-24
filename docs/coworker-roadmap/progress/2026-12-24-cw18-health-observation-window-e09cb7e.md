# CW-18 — consistent health observation window

- Objective: Rukh-05 Production Qualification Pass B5 needs accurate windowed monitoring and rollback controls; existing terminal Task/Research/Agent and ModelAttempt outcome queries admitted rows at or after the snapshot end. These can alter counts/rates and p95 for the reviewed interval.
- Dependencies: existing health collector, evaluator and OpenMetrics export; #1180 half-open action outcome counters already merged. #1190 exact-rate evaluator and #1191 admitted-ledger diagnostics are distinct open patches; do not alter their interfaces or evidence.
- Base main `e09cb7ed6714506052f9af051eb395e72b9942f7`; work branch `work/rukh05-health-observation-window`, final PR head and CI in PR.
- Files: existing health collector, exporter, corresponding test modules, documentation, this progress note.
- Interface: terminal updates and model outcome/latency samples restricted to [cutoff, snapshot time). Existing charged-token and reserved-attempt aggregates intentionally continue including all rows at/after cutoff, even concurrent writes beyond snapshot end; add post-window subset diagnostics to distinguish this conservative bound from the exact window. Legacy metrics are NaN for missing subset. No threshold, evaluator, schema, release gates or capability defaults changed.
- Acceptance: synthetic rows just before lower bound, exactly lower bound, inside, exactly upper bound, after; completed/failed totals and p95 match exact interval; all observed reservations/charges after cutoff still counted (308 token budget vs 300 limit, 220 post-window tokens separately identified). The old code incorrectly measured four task samples instead of two; legacy export lacked subset metrics. Both newly written tests failed before implementation, then all 68 focused tests passed.
- Tests: frozen dev/Coworker dependency installation; targeted health, exporter, dispatch and recovery; broader cohort, Day10, pilot, SLI, runtime helper and staging tests using JUnit; mandatory module no-skip gates.
- Boundary: no provider requests, telemetry activation, production change, credentials or hosted database mutation. Synthetic local SQLite only. Existing all-time action uncertainty and provider budget protection preserved.

## Completion evidence

| Level | Status | Exact evidence |
| --- | --- | --- |
| Implemented | Yes | Collector and exporter corrected |
| Repository-verified | Pending hosted CI | Focused 68 tests passed; final broad counts below |
| Staging-verified | No | Matching real candidate monitoring absent |
| Production-qualified | No | Operated load/recovery, independent SLI evidence and approvals outstanding |
| Activated | No | No deployment, flag or privilege change |

- Residual: update timestamps measure current terminal state (not immutable completion evidence); event/SLI and independent denominator work remain separate. A windowed p95 is not proof of availability; no 99.9% claim.
- Next: exact-head CI and fresh approved staging qualification; continue independent MD tasks without waiting for merge.
- Final broad source verification: 1,285 passed, zero skips/failures/errors; eight required module gates passed. No live provider qualification claimed.
