# CW-19/20 — Exact-candidate pre-pilot capacity review

- Objective: Rukh-05 Pass B.5 calls for measured recovery and load before the bounded private pilot decision. The existing capacity assessor correctly requires completed final 25-user canary or dynamic observation for expansion; it could not qualify pre-admission staging measurements without misrepresenting progression.
- Base: `0b3308b95bbdf4cd2c3ee05f4665b28f705ad117`; branch `work/rukh05-capacity-candidate-binding`. Pending #1169 and #1170 use distinct files.
- Implementation: extend the existing capacity CLI with mutually exclusive pilot binding and progression modes. Reuse the same threshold evaluation, strict snapshot reads and immutable receipts. Require a reviewed 5–10-user plan, exact v2 candidate metadata, matching source revision/rollout/capability flags, staging-only synthetic and budget verification claims, original hashes for all six evidence inputs, full load duration after freeze, and fresh healthy staging readback followed by independent review. Eligible pre-pilot decision is intentionally distinct from expansion and does not authorize admission.
- Regression: eight new CLI tests initially failed because the existing CLI required final progression; after implementation all passed. Additional tests preserve negative threshold reports and reject boolean schema versions. Existing expansion/scale behavior and historical tests preserved.
- Verification: frozen Coworker/dev install; focused capacity module 41 passes before two additional tests; broader final 14-module regression suite 1,436 passed, zero failures/skips/errors; each module verified by mandatory JUnit checker. Diff reviewed.
- Changes: `scripts/cohort_capacity_qualification.py`, `tests/test_cohort_capacity_qualification.py`, `docs/CONTROLLED_COHORT_CAPACITY_QUALIFICATION.md`, this unique task note. No new ledger or threshold definitions. No deployment or external requests.
- Remaining: source-level harness can consume real authorized measured evidence but does not establish independent authenticity. Actual staging capacity measurements, approved budget, SLI denominators, final Day 10 composition and release approvals still required. Stage and production are unchanged.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Candidate-bound pre-pilot capacity mode |
| Repository-verified | Local passed; hosted CI/review pending | 1,436 tests and 14 mandatory gate checks |
| Staging-verified | Not claimed | No hosted operations |
| Production-qualified | NO-GO | Actual evidence and approvals outstanding |
| Activated | No | No changes to existing authorities |

Next: review draft and exact-head CI, then independently obtain actual staging load receipts and compose them into final pilot qualification after integration. Continue separate source tasks without awaiting merge.
