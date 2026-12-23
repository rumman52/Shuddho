# CW-20 / Rukh-05: require the complete canonical live evaluation suites

- Objective: Pass B.3/B.6, prevent a passing subset or different evaluation
  fixture from satisfying Day 10. This is separate from #1166 producer receipt
  preservation (different files) and #1165 capacity validation.
- Base: current main `3f99359308a1e93c86bffab9aa905aa2e7585caf` (#1165 merged
  while working); original base `6412b2ce1705d36e2d8181e886d262cf55d2abf9`.
  Branch `work/rukh05-canonical-eval-coverage-final` from refreshed main.
- Reproduction: canonical row-summary validation accepts internally consistent
  reduced synthetic suites; it does not compare original row IDs to the checked-in
  suite. Day 10 composition had no separate full-suite check. Twelve synthetic
  coverage mutations (omitted/duplicate row, wrong fixture digest, language,
  rubric, mode) passed the previously unchecked Day 10 composition with mocked
  canonical gate. Two additional tests prove the actual strict row validators
  accept the existing internally consistent reduced fixtures but the new coverage
  check rejects them even with the canonical digest claimed.
- Fix: use bounded strict original fixture bytes at release checkout. Require
  exact fixture SHA-256, all unique original case IDs and exact claimed count,
  live Runtime v3 planner and live multilingual quality modes, languages,
  expected tool/no-tool decisions, quality skill/task type and required-fact
  counts. Current fixture inventory is 18 planner (including two no-tool
  outcomes) and 14 quality cases; derive from source, not hardcoded numbers.
  Existing canonical evaluation, provider/model/revision, approval and safety
  checks remain authoritative; no threshold is changed.
- Verification: frozen dependencies. RED 12 failed / 1 passed, GREEN 15 selected
  tests passed (two actual reduced-validator cases and positive reordered rows
  included). Initial broader suite 1,529 passed; applied the nonoverlapping patch
  to fresh main, reran affected broader suite: 1,562 passed, zero skips/failures;
  all seven mandatory module JUnit gates passed. Git diff check clean.
- Boundaries: fixture coverage is not evidence of actual model inference or
  independent reviewer custody. Continue original provider receipts, authenticated
  staging and private evaluation. Supplementary custom suites can be retained
  separately; never rewrite old receipts to qualify. No hosted changes,
  paid work, deployment, merge or activation; pilot remains NO-GO.
