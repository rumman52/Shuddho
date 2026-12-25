# CW-17 / Rukh-05 Pass B1: bind original Day 8 execution chronology

- Objective: an explicitly numbered first run or rerun cannot qualify the
  development freeze without its original offset-aware start and finish.
- Base: `50d1b5d82a090fc3a89f61649f33bad498656ecc`.
- Branch: `work/rukh05-day8-attempt-chronology`.
- Existing interfaces: `compare_day8_development`, its private comparison
  report and the existing Day 10 recomputation of its original inputs.
- Reproduction: missing, reversed, naive, future or overlapping execution
  intervals previously left a freeze eligible; private reports omitted times.
- Contract: `attempt_started_at` and `attempt_finished_at` are offset-aware
  ISO-8601 strings on each original first attempt and explicit rerun. A
  missing value leaves provenance unknown and blocks a freeze, preserving
  archival inputs. Invalid times and overlapping attempts for the same case
  fail closed. Retain both original times in private output; reruns are
  ordered by ordinal, not receipt list order. No cross-case serialization
  is imposed. Independently authenticate recorded times and receipts.
- Tests: synthetic only; eight red regressions reproduced, then all focused
  151 Day 8 tests passed. The full frozen 17-module suite passed 2,191 tests,
  with all 17 mandatory module gates and zero skips/failures/errors. The 40 primary attempts per arm and all existing
  cost, quality, safety and retry gates remain unchanged.
- Boundaries: no inference, provider calls, external actions, credential
  changes, activation, or hosted mutation. Missing operated Day 8 results,
  independent holdout, staging and approvals remain NO-GO.
- Next: verify exact-head CI; gather authentic
  operator-owned original measurements before any release decision.
