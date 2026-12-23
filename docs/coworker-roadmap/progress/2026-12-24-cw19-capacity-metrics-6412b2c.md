# CW-19 / Rukh-05: reconcile load measurement counts and percentiles

- Objective: Pass B.5, ensure the existing capacity gate cannot qualify
  contradictory load measurements. Distinct from #1164's immutable input and
  output evidence fix, which is already merged.
- Base: main `6412b2ce1705d36e2d8181e886d262cf55d2abf9` (#1164 merged).
  Branch: `work/rukh05-capacity-metrics`.
- Reproduction: eight parameterized synthetic failures in both simulated and
  live-provider reports. The gate accepted more distinct participating accounts
  or offered concurrent tasks than actual submitted tasks, and accepted p99
  below p95 for the same submission or completion latency series.
- Fix: one shared consistency check at file ingestion and direct evaluation.
  Reject contradictory evidence before applying otherwise-passing thresholds.
  Equal percentiles and offered concurrency/account counts equal to submissions
  remain legitimate. Missing values continue through existing threshold checks.
  Existing release/epoch/health bindings, immutable evidence, cost/quality targets
  and permissions remain unchanged. No extra dependency or schema change.
- Acceptance: malformed data rejects at both entrypoints; positive exact-boundary
  case qualifies. RED 8 failed / 1 passed; GREEN 9 passed. Frozen dependencies;
  1,136 broad capacity/cohort/scale/recovery/provider/economics and Day 9/10/freeze
  tests passed, zero skips/failures/errors. Seven mandatory module JUnit gates
  passed. Git diff checked; exact PR/CI at handoff.
- Trust boundary: arithmetic consistency is necessary but not proof of executed
  load. Independent C/D must authenticate the originals and measure actual
  staging, never substitute these synthetic fixtures. No provider calls, hosted
  mutations, telemetry activation, deployment or merge. Rollback reverts this
  bounded source/test/doc slice, never rewrites original evidence. Pilot still
  NO-GO until authentic staging, evaluation, recovery and approval gates pass.
