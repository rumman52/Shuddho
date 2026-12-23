# CW-20 / Rukh-05: preflight protected Day 9 evidence publication

- Objective: Pass A.5/B.4/B.5: prevent evaluation or blinded packet preparation
  from opening protected D evidence when the intended output set is unusable or
  mandatory candidate/comparator/packet arguments are absent.
- Base: main `ead4e0801aa1a9aeec46f3d1fc2e9cd017427649` (#1166 merged); branch
  `work/rukh05-day9-output-preflight`. Distinct from #1167 Day 10 fixture coverage.
- Reproduction: twelve synthetic red cases. The CLI entered the private manifest
  reader even when main/recovery/holdout or packet receipt paths were occupied
  or their parent directories absent. It also opened the heldout gate before
  checking required candidate or blind packet operation arguments.
- Fix: preflight the entire output set for distinct resolved names, unoccupied
  destinations and existing parent directories before any private input read.
  Existing external/non-symlinked-path checks and write-once final fence stay
  intact, including races. After existing custody, source/checkout and review
  role separation checks, require operation inputs before reading heldout.
  Preserve a failure report when its main destination is independently valid;
  an invalid plan cannot create a successful qualification or blind packet.
- Verification: frozen dependencies. RED 12 failed; GREEN 12 passed. Broader
  run exposed eight role-gate fixtures that lacked the now-early required candidate
  argument; supplied that sentinel path without changing any original assertion
  or reading corpus data. Focused role and preflight tests 40 passed. Broad
  evaluation/cohort/Day 9/10/identity/economics/capacity tests 1,519 passed with
  zero skips/failures/errors; six mandatory module gates passed; diff checked.
- No private heldout inputs, credentials or genuine reviewer data used; all
  regression fixtures synthetic. External access separation still must be proved
  independently by D. Atomic writes preserve preexisting files, but multi-file
  publication is not one filesystem transaction; unexpected later I/O failures
  remain failures, not qualifying evidence. No live operation, provider call,
  hosted mutation, production deployment, merge or activation. Pilot NO-GO.
