# V-01 — Exact PR association in historical governance evidence

- Objective: Rukh-05 Pass A.3–4 requires the correct protected target, exact-head CI and independent review. The historical V01 diagnostic joined run head SHA/branch/repositories but did not require the protected target, canonical workflow path, exact PR association or returned request IDs. A mismatched record could be assessed as if it belonged to the target PR.
- Base: `023e26e92c67496695079ee927d1d8fda8360421`; branch `work/rukh05-native-control-evidence`. Other open PRs change distinct paths.
- Implementation: require the protected main target and CI path; bind modern canonical CI title to the PR number or a complete matching native PR association (legacy support). Any supplied conflicting association is rejected. Check original test-run binding for split review runs and exact PR/run API response IDs. Report which binding was checked, preserving chronology, scoped checks, human current-head review and non-qualification limitations.
- Reproduction: eight synthetic inconsistent/missing metadata cases reproduced before fix, then passed. Four additional positive/CLI regressions cover empty association with exact title, corroboration, and requested PR/run identity. No actual merge exercise, policy modification, credentials, or hosted writes.
- Verification: sync frozen Coworker dev dependencies; initial focused 43 passed; final 12-module suite 831 passed, zero skips/failures/errors. Every module checked against same fresh JUnit report; diff reviewed. Existing historical tests retain their assertions and supply matching synthetic base/path/title metadata.
- Files: existing V01 merge evidence inspector, regression tests, V01 workflow provenance documentation, this note. No alternate release gate, no approval bypass, no native enforcement claim.
- Remaining: authenticated real effective rules and independently observed positive/negative controls, exact current-head review/CI, staging and release decisions are separate. Historical evidence does not prove merge protection or permission.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Exact protected-target PR/run association |
| Repository-verified | Local pass; hosted CI/review pending | 831 tests; 12 mandatory gate checks |
| Staging-verified | Not claimed | No staging operations |
| Production-qualified | NO-GO | Native control and hosted qualification outstanding |
| Activated | No | No permission/policy changes |

Next: independent review and exact-head CI; actual native control evidence from authorized operators.
