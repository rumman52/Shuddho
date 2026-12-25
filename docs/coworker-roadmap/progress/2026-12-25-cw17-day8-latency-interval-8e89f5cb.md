# CW-17: reconcile Day 8 latency with original execution intervals

- Objective: Rukh-05 Pass B1 requires real end-to-end latency before profile selection. A valid original execution interval could previously be much longer than its reported end-to-end latency, which distorted p50/p95 and deadline qualification for both first runs and reruns.
- Base: `8e89f5cb768f7489c03ebf0e79aad4fc3d573c1b`; branch `work/rukh05-day8-measured-elapsed-floor`.
- Reuse the existing original attempt interval validator. Reject a supplied nonnegative integer end-to-end latency when it is less than the original elapsed duration truncated to milliseconds. Use UTC instants and integer timedelta arithmetic, not rounded floating timestamps. Retain larger latency (queue/outer overhead) and sub-millisecond truncation. Missing metrics remain unknown under the existing comparator gates.
- Reproduced four false-ready cases spanning first runs/retries, both profiles. Positive controls cover timezone-equivalent instants, sub-ms precision and outer overhead. Update the synthetic overlap regression's end timestamp only so its original overlap assertion remains isolated and still exercises the intended defect.
- The existing Day 10 recomputation consumes the same comparator; no parallel gate/schema. No provider calls, live execution, deployment, merge, permissions or activation. Independent authenticated timings, operator review and staging proof remain required.
- Next: exact-head CI; use fresh authenticated original timings and measured latency before requesting freeze review.

## Verification
- Four red cases reproduced; all 158 Day 8 focused tests passed with the overlap assertion preserved. Final frozen dev/Coworker 2,577 Python tests passed across 19 mandatory module checks, zero skips/failures/errors.
- Additive diff; no code or assertions removed. Independently checked preceding #1215/#1216/#1217 patches apply cleanly. Implemented and locally verified only; exact-head CI and actual operated evidence remain required.
