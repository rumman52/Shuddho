# CW-18 — exact cohort health threshold decisions

- Objective and user-visible behavior: Rukh-05 Production Qualification Pass B5 requires operated recovery/load monitoring and reliable rollback triggers. A rounded dashboard percentage must not allow a measured rate above a reviewed STOP threshold or stop a cohort whose exact rate is at its limit.
- Dependencies and current evidence: existing cohort health evaluator and collector; #1180 all-time unresolved outcome gate, #1184 final SLI checks merged. #1185 separately validates in-memory reviewed thresholds and candidate-bound health evidence; this patch changes the existing evaluator only, not its threshold loader or capacity evidence schema.
- Base branch/SHA: main `e09cb7ed6714506052f9af051eb395e72b9942f7`.
- Work branch/PR: `work/rukh05-cohort-exact-rates`; exact PR head and workflow links in PR.
- Existing interfaces reused: `collect_snapshot`, `evaluate`, existing observability export and recovery verifier; no new gate or ledger.
- Files: health evaluator, existing regression test module, health gate documentation, this task note.
- Interface/compatibility: no snapshot-schema or threshold changes. Display rate remains rounded to six decimals. Compare original integer counts as a rational against the decimal threshold. Eligible inconsistent count/display evidence returns STOP; absent observations and minimum samples retain the existing policy. Disabled optional paths and existing unresolved-action STOP remain intact.
- Acceptance: all five rates immediately below, exactly at, immediately above the limit with identical displayed values; exact finer threshold where display rounds up; malformed, absent, or inconsistent eligible numerator/display. Preserve prior test assertions and make two existing fixtures' raw counts agree with their intended rates.
- Reproduction: 6/16 boundary tests failed against main (five false healthy outcomes and one false STOP); 6/6 inconsistent evidence cases also failed (false healthy); focused verification after change: 82 passed, zero skips.
- Expected failure outcome: return STOP and existing rollback reference on a threshold breach or inconsistent eligible evidence. Decisions keep aggregate raw counts so the display cannot obscure the boundary.
- Tests: frozen dev + coworker dependencies; focused health, observability export, and recovery verifier; broader cohort, Day10, pilot, runtime and staging source tests, exact module gate.
- Boundaries: local synthetic counts/owners only. No credentials, provider writes, staging mutations, new authority, telemetry activation, paid resources or production deployment. Existing operator kill switches and approvals unchanged. Hosted data, independent approval and real operated SLI/load evidence remain external prerequisites.

## Completion evidence

| Level | Status | Exact revision/evidence |
| --- | --- | --- |
| Implemented | Yes | Existing evaluator uses exact counts and decimal bound |
| Repository-verified | Pending hosted CI | Focused 82 local tests; broad results below |
| Staging-verified | No | Real candidate health observation pending |
| Production-qualified | No | Independent evidence and approvals required |
| Activated | No | No deployment or flag changes |

- Review: no replacement of working tests; fixture counts corrected without weakening expected behavior; schema and existing rollback unchanged. This is a source regression, not proof of hosted reliability.
- Residual risks: genuine hosted monitoring, exact candidate, recovery/load measurements and approvals are still absent.
- Next action: review the tested PR and exact-head CI; continue independent MD gaps without waiting for merge.

- Broad verification: 1,305 passed, 4 skipped (all live DeepSeek opt-in tests in `test_runtime_v3_live_qualification.py`, lines 332 ×2, 431, 513; no provider cost authorized), zero failures. The mandatory test gate correctly rejects this broad report because it contains skips; a separate no-skip source run covers the mandatory modules without excluding any required case.
- Mandatory final source verification: 945 passed, zero skips/failures/errors; all eight named module gates passed. This does not qualify a live provider or production.
