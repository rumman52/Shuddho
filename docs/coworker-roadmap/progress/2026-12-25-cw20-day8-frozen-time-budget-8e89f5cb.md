# CW-17 / CW-20: retain the measured execution ceiling in Day 9

- Objective: Rukh-05 Pass B1 requires selecting the least-cost eligible measured profile and Pass B2/B4 requires evaluating the exact frozen candidate under the established time budget. Day 10 previously compared only provider and model with the selected comparator configuration; a different Day 9 ceiling remained eligible even if all of its original receipt fields were internally consistent.
- Base: `8e89f5cb768f7489c03ebf0e79aad4fc3d573c1b`.
- Work branch: `work/rukh05-day8-frozen-time-budget`.
- Reuse `day8_measured_freeze_ok`, the existing paired profile comparator and validated Day 9 case receipts. Require the exact integer Day 9 limit to equal both paired measured limits. The comparator still validates bounded time limits, cost/quality/policy and freeze identity. Do not hardcode a time limit or relabel existing evidence; changing it calls for remeasurement and requalification.
- Tests: reproduced false readiness for (1) remeasured Day 8 with a changed ceiling and recomputed freeze digest, and (2) consistent Day 9 first-run/case receipts with a different ceiling. A remeasured matching nondefault ceiling remains valid. All assertions preserved. Distinct from the freeze chronology and scheduled-timeliness source changes.
- Boundaries: synthetic only; no inference, external provider action, hosted mutation, merge, telemetry activation or production access. Independent authenticated budget approvals and true operated evidence remain necessary.
- Next: exact-head CI and operator verification of the actual matching development/holdout configuration. No production qualification or activation claimed.

## Verification
- Both red cases reproduced. Initial 19 focused tests passed; final frozen dev/Coworker suite 2,573 tests passed across 19 mandatory modules with zero skips/failures/errors. Includes remeasured matching nondefault limit. Changes additive; no removal of application code or tests. Independently checked #1215 and #1216 patches apply cleanly.
- Implemented and locally verified only. Exact-head hosted CI, independently operated tests and production approval remain pending.
