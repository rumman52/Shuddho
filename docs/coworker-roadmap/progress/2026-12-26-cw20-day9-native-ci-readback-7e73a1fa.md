# CW-20 — Bind Day 9 holdout access to original native CI receipts

- Objective and user-visible behavior: The source gate must not permit heldout evaluation or blind preparation on a manually assembled green map or digest-shaped claim. Reuse the existing protected-main native CI receipt before accessing the protected corpus.
- Dependency tasks and current evidence: The exact-main collector (#1224) and Day 10 consumer (#1225) are merged. This is a new Day 9 gate, not another collector or a governance policy change.
- Base branch/SHA: main / `7e73a1fa7967156a67c3a6c19137128a49a95eda`.
- Work branch/PR: `work/rukh05-day9-native-ci-readback`; publish as a separate draft for exact-head CI.
- Existing interfaces to reuse: `staging_release_ci_evidence` receipt format, native CI validation and Day 9 `source_checks_ok`; Day 10 imports the common validator without changing its receipt contract.
- Exact files: `scripts/native_ci_receipt.py`, `scripts/day10_release_decision.py`, `scripts/ruke_pilot_eval.py`, `scripts/staging_release_ci_evidence.py`, `tests/test_ruke_pilot_eval.py`, the Day 9 operator guide and this note.
- New evidence contract: `native_ci_receipt` contains the original standalone collector JSON, `ci_evidence_sha256` is the canonical digest of the complete nested receipt. Require exact release/revision/rollout, protected main, canonical workflow and single attempt, every required job success, original observation hash, valid completion ordering, and receipt verified at or before frozen `run_started_at`. The existing release-contract and custody gates remain separate.
- Acceptance: Missing original, wrong digest/release/rollout/revision/attempt, missing job, nonprotected branch, early merge gate and post-freeze verification must all fail closed. Both CLI operations stop before heldout access. A consistent synthetic original passes source consistency only.
- Reproduction: Ten newly added negative cases returned true on the prior source gate. Synthetic fixtures only; no corpus access, paid calls or hosted mutations.
- Verification: Run focused source/collector/Day 10 tests, broader qualification modules with mandatory zero-skip checks, then exact-head GitHub CI.
- Authority: Authenticating original readbacks, native rulesets, the independent release contract and human custody remains the operator's responsibility. No source code or receipt alone authorizes release/merges.
- Out of scope: Governance settings changes, heldout execution, staging/production deployment, provider actions or activation. Preserve all prior Day 10 checks and canonical protected branch evidence.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Shared native CI receipt validator; Day 9 binds original and freeze chronology |
| Repository-verified | Pending | Exact-head CI required |
| Staging-verified | Pending | No operated evidence |
| Production-qualified | No | Independent release and native governance gates remain |
| Activated | No | No hosted action |

- Initial red: ten false-ready negatives; initial green: eleven focused cases. Additional actual CLI boundary regressions and full qualification suite are run before publishing; see exact-head PR for final counts.
