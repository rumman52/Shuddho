# CW-20 — Require measured pre-pilot capacity in the final release decision

- Objective: Rukh-05 Pass B.5–6 mandates operated capacity evidence for the exact candidate. After #1171 added a pre-pilot capacity mode, the final Day 10 assessor still accepted missing capacity evidence.
- Base: `54c40766ea71d0552c2718de36a31fa7602e02dd`; branch `work/rukh05-final-capacity-composition`. #1171 is merged; pending #1172 and #1173 change different files.
- Implementation: Day 10 requires the existing private pre-pilot capacity report and all six source files. Reuse the capacity loader and thresholds, compare the exact canonical recomputed report to the preserved result at its original generation time, enforce reviewed plan freshness at the current decision, and bind release, revision, rollout, manifest, candidate identity, pilot cohort and original input digests. Reject expansion-only, failed or mismatched evidence. Approval timestamps must follow capacity review. Preserve original report byte SHA and sanitized measured summary. No second capacity evaluator or activation path.
- Regression: 11 reproduced failures initially covered missing/mismatched capacity and CLI composition; final focused 13 cases passed including stale original measurement rejection and signoff ordering. Three intentional nonrelease-schema fixtures now leave capacity unavailable rather than trying to manufacture valid evidence; all original assertions retained.
- Verification: frozen Coworker/dev dependencies synced. Final 13-module suite 1,574 passed, zero skips/failures/errors; every module verified with the mandatory checker on fresh JUnit. Diff inspected. All synthetic fixtures, no live calls or heldout reads.
- Files: `scripts/day10_release_decision.py`, `tests/test_day10_release_decision.py`, `docs/DAY10_CONTROLLED_HANDOFF_2026-11-12.md`, this note.
- Boundaries: local consistency does not authenticate actual source, independent budget approval or measurements. Genuine staging capacity/SLI evidence, governance, independent D and final owners' approvals remain mandatory. No deployment, expenditure or activation.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Final pre-pilot capacity composition |
| Repository-verified | Local tests passed; CI/review pending | 1,574 tests, 13 mandatory checks |
| Staging-verified | Not claimed | Actual operated load not run |
| Production-qualified | NO-GO | Independent hosted evidence outstanding |
| Activated | No | No authority or feature changes |

Next: independent review and exact-head CI; furnish genuine candidate-bound staging capacity inputs and qualify final release when all other requirements are satisfied.
