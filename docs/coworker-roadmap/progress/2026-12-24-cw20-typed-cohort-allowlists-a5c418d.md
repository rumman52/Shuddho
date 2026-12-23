# CW-20 — Typed controlled-cohort allowlist validation

- Objective: Pass B items 2 and 6 of Rukh-05 Production Qualification require strict candidate inputs and a precise NO-GO when mandatory release evidence is invalid. A JSON object or nested array accidentally supplied as a provider/operation list element must be reported as a manifest failure, not abort the assessment.
- Base: `a5c418d521a3e9b918e9b941c0cbdceb0feeb2a5`; branch `work/rukh05-day9-evidence-consistency`. The existing Day 9 output-preflight PR #1168 modifies distinct files.
- Reuse: `scripts/cohort_release_gate.py` and the canonical action registry. Validate string type and registered membership before duplicate detection in both lists. Compute the identical provider shape predicate once; continue using the existing failure labels, required provider and dependency checks, and result schema. Preserve the legacy omitted-provider behavior.
- Scope: `scripts/cohort_release_gate.py`, `tests/test_cohort_release_gate.py`, this note. No new ledger, capability, provider, permission, deployment, or external work.
- Regression: Four synthetic malformed list cases reproduced the unhandled TypeError before the fix, including each of the two list fields and each nested shape. All four now return an explicit NO-GO with the associated failure label. Existing tests retain successful and invalid string declarations.
- Verification: frozen Coworker/dev dependencies synced. Focused `tests/test_cohort_release_gate.py`: 64 passed. Broader 14-module production qualification suite: 1,707 passed, zero skips/failures/errors. Each module separately checked with `scripts.mandatory_test_gate` on the fresh JUnit report. Diff reviewed; no existing test removed. The hosted CI run and exact head will be recorded on the draft PR.
- External prerequisites: independent current-head review, native governance, matched staging runtime, real provider/recovery/load evidence, Owner D reviews and bounded approval remain separately required. Production decision remains NO-GO.
- Boundaries: local synthetic fixtures only; no hosted request, credentials, transactions, real holdout inputs or policy changes.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Typed manifest validation and four regression cases |
| Repository-verified | Local suite passed; hosted CI pending | 1,707 tests; 14 module gates |
| Staging-verified | Not claimed | No staging operations |
| Production-qualified | NO-GO | Outstanding operated and independent evidence |
| Activated | No | No changes to authority |

Next: review the draft PR and exact-head CI independently; continue other dependency-ready tasks without waiting for merge.
