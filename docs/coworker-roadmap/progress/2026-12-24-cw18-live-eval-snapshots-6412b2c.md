# CW-18 / Rukh-05: preserve live planner and multilingual evaluation receipts

- Objective: Pass B.3, preserve the exact rollout/fixture inputs and genuine
  provider evaluation result files for the existing planner and quality CLIs.
  Independent of #1165 capacity measurement changes in separate files.
- Base: `6412b2ce1705d36e2d8181e886d262cf55d2abf9`; branch
  `work/rukh05-live-eval-snapshots`. Existing `load_cases` interfaces retained.
- Reproduction: twelve controlled red cases using synthetic provider stand-ins,
  no inference/credentials. Both CLIs parsed and reopened rollout/fixture paths
  for hashes, resulting in receipts whose digest could identify different bytes.
  Both overwrote occupied result or input-alias paths and could begin provider
  work even when the selected output was already occupied.
- Fix: parse and hash the exact bounded regular-file snapshots using the shared
  qualification reader; reject ambiguous JSON. For authorized live runs, refuse
  occupied output before model work and reuse private atomic write-once
  publication even if the destination becomes occupied during evaluation.
  Preserve failed measurements as nonpassing reports and offline output behavior.
  Direct script execution preserved with the existing repository bootstrap
  pattern; two direct-command import regressions caught and fixed during review.
- Acceptance: 12 original red cases, then 12 green; two failure receipt and two
  direct offline command regressions, 16 focused cases passed. Frozen dependencies;
  broad agent, quality, Day 9/10, staging freeze, pilot admission, gate and economics
  suite: 1,516 passed, zero skips/failures/errors. Six selected mandatory module
  JUnit checks passed. Actual provider-free CLI smoke: 18/18 planner, 14/14 quality
  (both PASS). Git diff clean, exact CI at PR handoff. No paid/live request.
- Boundaries: digests attest the exact consulted bytes, not operator custody or
  truthfulness of actual provider observations. Keep source/output files private;
  D/C authenticate original receipts and the exact approved model. No threshold
  reduction, provider mutation, telemetry, activation, deployment or merge.
  Rollback: revert source/tests/docs, preserve all original receipts. Private
  pilot remains NO-GO pending actual staging and independent acceptance.
