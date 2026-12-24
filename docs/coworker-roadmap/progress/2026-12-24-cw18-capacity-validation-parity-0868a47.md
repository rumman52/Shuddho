# CW-18 in-memory and file capacity validation parity

- Rukh-05 B.5: direct capacity evaluation/qualification reused only partial consistency checks, whereas the file loader required complete plan and measurement schema. A foreign release/kind or malformed measurements could be accepted programmatically.
- Base 0868a475582802d17d7c443c5484d4f6e4cac30e, work/rukh05-capacity-report-validation-parity.
- Reuse identical validation before freshness and capacity computations in the file reader, direct evaluator, post-scale and frozen pilot gates; use reviewed plan thresholds, reject substituted values. Do not alter thresholds, preserve genuine negative reports and no new gate.
- TDD: foreign release and wrong report kind passed in RED. Matrix also covers invalid integers/counts, negative costs and latency, malformed plans, and in-memory frozen pilot report identity. Synthetic local fixtures only.
- Investigated earlier intermittent Day 10 unanimous-vote fixture per #1187: latest selected suite 1,035 passed and 100 isolated repetitions all passed; root cause was not reproduced. No retry/skip or speculative code fix for that flake.
- Genuine live load, evidence provenance and independent review remain outstanding. No staging/production mutation, paid run, provider call, or activation.
