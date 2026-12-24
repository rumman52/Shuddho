# CW-20 pilot access: current measured release decision

- Objective: Part 05 Pass B Day 8–10 handoff; post-admission access observations must identify the current measured release decision, not an older READY summary.
- Dependency: #1170 requires original paired Day 8 development evidence and recomputes the freeze; the decision CLI records original Day 8/9 and final runtime readback digests. Base main: 0e49b1f69d55174606c7b9d21a08f15e540eafe5.
- Work branch: work/rukh05-pilot-admission-economics. Reuse Day 10 bounded JSON-plus-SHA reader and canonical Day 8 profile names.
- Files: existing pilot access verifier, its tests, and operator contract; preserve all other gates and tests.
- Interface: current schema-1 decision scorecard must contain selected profile, measured freeze and original three artifact digests. Successful access receipt additionally records exact Day 10 decision byte SHA-256 obtained from the same bounded read.
- Compatibility: the public two-value require_release_decision helper and CLI arguments are unchanged; obsolete decision summaries require regeneration through the current CLI. No extra access or activation rights.
- Acceptance: reject absent/malformed profiles and hashes and missing/legacy scorecards; positive synthetic matching receipt records exact digest. Never treat digest shape as proof of genuine independent evaluation.
- Reproduction: 14 failing targeted assertions (13 missing scorecard checks, 1 missing decision receipt hash), 2 already passing.
- Boundaries: local synthetic inputs only, no real member credentials, heldout corpus, live API, database, hosting, approval changes or admissions. Independent operators must authenticate decision, approvals and observed deployed identity.
- Existing required CI: Day 10 mandatory pilot access suite, Day 8/Day 9 evaluation and other existing gates. Rollback: keep pilot disabled, preserve evidence, never overwrite receipts.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing verifier rejects legacy READY summary and records decision digest. |
| Repository-verified | Pending hosted CI | Local 1250 tests, zero failures/skips before base refresh; rerun on exact refreshed base. |
| Staging-verified | No | Requires authentic operated evidence. |
| Production-qualified | No | Requires remaining Part 05 gates. |
| Activated | No | This CLI cannot admit users. |

- Review: no network changes, no weakening canonical rollout, terms expiry, exact membership, skills or readback requirements; decision file read once and digest retained.
- Next: owner authenticates genuine final decision and evidence; continue independent source tasks without waiting for merge.
