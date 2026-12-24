# CW-18 expected scheduled occurrence denominator

- Rukh-05 Pass B.5: recorded schedule ledger diagnostics alone do not include expected firings that never produced a durable row. Existing SLI report trusted declared aggregate counts. Base 148c3e180640cd915af2069142b65c19d455fa18; branch work/rukh05-scheduled-expected-denominator.
- Extend existing SLI schema with independent expected keys and observed receipts, immutable reviewed deadlines, due-window and observation-cutoff checks, explicit evidence for exclusion, missing/late/uncertain classification, exact reconciliation. Candidate-bound review requires schema 2; old count-only report remains report-only. Preserve raw evidence privately, no identifier export, no new ledger or telemetry.
- TDD: initial valid inventory rejected with unexpected schema; regressions exercise missing firing, duplicates, wrong key/kind/chronology, hidden misses, unapproved pause, exact deadline, collection gaps, right censoring, candidate-bound legacy and mismatched deadline/receipt chronology.
- Actual independently authenticated inventory, operated source measurements, review and pilot approval remain outstanding. Local synthetic inputs only; no deployment or scheduler mutation.

- Final locked suite: 1,043 passed, zero skips/failures/errors. Earlier broad run had one intermittent failure in unchanged test `test_day10_accepts_genuinely_unanimous_votes_without_fake_third_adjudicator`; isolated rerun and final full rerun passed. No assertion was weakened or removed; root cause not established.
