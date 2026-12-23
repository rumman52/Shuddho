# CW-20 / Rukh-05: frozen Day 9 registry continuity

- Objective: close the earlier qualification boundary left by #1160
  (staging registry shape) and #1161 (final decision to admitted API).
  Ensure the original Day 9 candidate, API/worker readbacks, attempts and
  final Day 10 API registry refer to the exact same reviewed-skill snapshot.
- Base: main `e7e7feea1b00e1f6e53bf8ebeed1e4c9c917e2ae` (#1161 merged).
  Branch: `work/rukh05-frozen-skill-identity`.
- Four synthetic failures reproduced before implementation: missing
  frozen registry digest, mismatched per-attempt digest, changed final
  registry, and mismatched first-attempt receipt. Add the canonical
  reviewed_skills_sha256 to the v2 candidate identity and both exact
  runtime readback digests, require it on every observed first attempt
  (including failures), preserve it in case run receipts and require
  consistency at Day 10 with the frozen identity and validated final API
  registry. Preserve schema readback, privacy, all capability controls,
  thresholds and approval scope. Update the existing Day 9 schema sketch
  and source fixtures; old v2 evidence without this binding is archival,
  not qualifying. No historical private artifact is rewritten.
- Verification: four initial regressions plus missing attempt digest and
  API/worker matching checks. Frozen Coworker dependencies, 1,211 tests
  passed with zero skips across Day 9/10, pilot admission, staging freeze,
  cohort/release contracts and live evidence. Mandatory Day 9 and Day 10
  JUnit gates passed. Git diff checked. Exact tested PR head/CI at handoff.
- Trust boundary: digest consistency cannot authenticate an operator's
  claimed observation. D/C still collect authentic private per-attempt
  and final runtime readbacks, including exact skill registry digest,
  independent custody and actual outputs. No runtime authority, source
  execution, staging/production configuration, provider spend, or
  approval changed. Private pilot remains NO-GO pending backup/restore,
  matched release, independent evaluation, recovery/load and approvals.
