# CW-20 final first-run receipt identity and timing

- Rukh-05 B.4/B.6: Day 9 now enforces the actual candidate time ceiling (#1182). Historical Day 10 readback still accepted original-case receipts that declared a different provider/model, prompt/tool registry, budget or elapsed duration, even when the holdout and first-run score copies were internally consistent.
- Base 2e46f775ee547563e213596a4a350b26ec3675e4; branch work/rukh05-final-attempt-time-evidence.
- Reuse the original Day 9 exact UTC attempt helper; require the original top-level frozen limit and per-case receipt metadata to match the candidate identity. Reject successful elapsed overruns, preserve genuine failure/timeout denominator even after late cleanup. No change to scoring or new ledger.
- TDD: mismatched provider and model accepted in RED. Regressions cover registry/context/time drift, malformed/missing limit, offset/exact boundary, microsecond overrun, failed/timeouts retained. Synthetic fixture models the actual emitted receipt fields.
- Actual independent D first-run files and authentic generation review remain separate. No protected holdout accessed, no provider, deployment, pilot activation or merge.
