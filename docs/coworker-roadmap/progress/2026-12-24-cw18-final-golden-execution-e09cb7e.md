# CW-18 — final golden execution chronology and candidate identity

- Objective: Rukh-05 Production Qualification Pass B5 requires a separate final multi-turn golden rerun on the frozen candidate, rather than a prior run reviewed later. The existing Day 10 composition required a distinct run ID and later verification timestamp but did not compare actual execution times or exact frozen identity.
- Dependencies: existing Day10 golden/first-run checks, immutable first-run manifest and runtime identity, #1188 separate original attempt time/runtime PR (open at selection), #1186 separate comparator timing (open). These are distinct validation paths, not duplicates.
- Base: main `e09cb7ed6714506052f9af051eb395e72b9942f7`; branch `work/rukh05-golden-execution-proof`; final tested head and CI in PR.
- Files: existing Day10 verifier, existing regression test module, controlled handoff documentation, this note.
- Interface: final golden receipt must contain actual original `attempt_started_at`/`attempt_finished_at` with timezone-aware positive duration, start strictly after Day9 original report generation, finish no later than verification, no future dates. Exact original manifest SHA and canonical candidate runtime identity digest plus provider ID/model must match first-run. Existing distinct run ID, scope/status, turns, comparison with live planner model, cancellation/isolation assertions and owner approvals preserved. Old incomplete golden receipt remains SOURCE_ONLY; do not retroactively fill a prior run.
- Acceptance: omitted times, stale or equal start, reversed/zero duration, early verification, future/naive timestamp, missing/wrong manifest or runtime digest and mismatched provider all reject. Valid clock-offset-equivalent receipt remains eligible under all independent gates. 14 new negative cases failed on baseline with false ready result; one positive passed. After fix, 26 focused tests passed, zero failures/skips. Existing positive synthetic fixture supplied matching timestamps and identity; no test assertion removed.
- Tests: frozen dev and coworker dependencies; focused final-golden tests and broader Day10/evaluation/SLI/capacity tests with JUnit mandatory module checks.
- Boundaries: private original source evidence and independent authentication retain full authority; this is structural validation only. Synthetic local receipts, no provider calls, real execution, activation, deployment or privileges.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing final decision gate checks start/end and frozen identity |
| Repository-verified | Pending CI | Focused 26 passed; broader final counts below |
| Staging-verified | No | Actual independent final golden rerun required |
| Production-qualified | No | Real candidate, load/recovery, independent D and approvals pending |
| Activated | No | No flag or user enrollment |

- Residual risks: matching claimed timing/digest fields does not authenticate actual live execution. Authorized operator and independent reviewer must retain original receipt and evidence. Do not use synthetic examples as qualification.
- Next: exact-head CI; actual frozen golden rerun only under authorized staging conditions after independent first-run report.
- Final broad verification: 1,462 passed, zero skips/failures/errors; all eight mandatory module checks passed. No live execution or production qualification claimed.
