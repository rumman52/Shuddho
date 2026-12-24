# CW-20 final native governance proof

- Objective: Part 05 Pass A.3–4 and B.6. A green main-ci configuration audit does not prove stricter release policy, so final Day 10 must fail closed without authentic strict native policy and independent read-only controls.
- Base 7523d06a07c63fc501c843640cfb3b0e673bac7f (#1174 capacity composition merged); work branch work/rukh05-final-native-release-proof.
- Existing Day 10 CI receipt now requires a nested native governance receipt. Reuse authoritative strict audit and native unique inventory validation; match branch SHA, canonical policy snapshot, exact rule ID, current-head check run references, read-only positive/negative observations and reviewed chronology.
- No parallel gate; independent observations are mechanical receipt consistency checks, not authenticated or actual evidence. Approval chronology remains bound to outer CI verified_at. Existing release gate and all other Day 10 checks untouched.
- Files: Day 10 decision, existing tests, operator contract and this unique note.
- TDD: 15 initially failing assertions for missing/malformed governance, weaker policy, incomplete controls and absent digest. Extra stale-head/foreign-run regressions; final broader suite on PR.
- Data boundaries: synthetic local receipts only; no actual merge attempt, provider call, credentials, ruleset change, independent D input, or hosted mutation. Actual human authorization and independent effective-rule observations remain mandatory.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing final gate now recomputes strict native release policy and requires matching controls. |
| Repository-verified | Pending | Focused 431 tests passed before extra assertions; final broader count in PR. |
| Staging-verified | No | Native protected operations and actual qualification outstanding. |
| Production-qualified | No | Authentic independent receipt and other hosted inputs outstanding. |
| Activated | No | No policy or pilot change. |

- Next: administrator independently verifies the actual strict policy and read-only control observations from genuine sources, with no attempted prohibited merges; preserve evidence and continue other MD work.
