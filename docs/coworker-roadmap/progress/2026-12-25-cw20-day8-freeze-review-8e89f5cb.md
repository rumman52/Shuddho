# CW-17 / CW-20: bind freeze review to all original attempts

- Objective: Rukh-05 Pass B1 requires measurement before selecting and freezing the lowest-cost eligible profile. Day 10 previously checked the original freeze receipt preceded Day 9, but not whether every original development attempt and retry had finished by the freeze receipt's review instant.
- Base: `8e89f5cb768f7489c03ebf0e79aad4fc3d573c1b`.
- Work branch: `work/rukh05-day8-freeze-chronology`.
- Reuse the existing comparator and `day8_measured_freeze_ok`; no new release gate or parallel schema. After the existing comparator validates all original measurements and their exact freeze digest, require every attempt finish in both profiles to be no later than the original freeze `verified_at`. Compare timezone-aware instants. The existing strict review-before-Day9 boundary remains intact.
- Reproduced four false-ready cases (first run and retry in both profiles) even with the recomputed genuine comparator digest. Added equivalent-timezone positive boundary test. Historic incomplete inputs remain nonqualifying; no test removal.
- Boundaries: synthetic inputs only; no inference, provider calls, hosted mutation, merge, enrollment, activation, private data disclosure or policy changes. Independent review of authentic measurements remains mandatory.
- Results: 15 focused tests passed. Broad exact-base tests and CI evidence below.
- Next: verify exact-head CI; independently measure the real 80 original development attempts and preserve all retries before signing.

## Verification
- Four red cases reproduced; 15 focused Day 8 tests passed after fix.
- Frozen dev+Coworker dependencies; exact base 2,575 Python tests passed, all 19 mandatory module checks passed with zero skips/failures/errors. Diff additive; no functions, code or tests removed.
- Implemented and locally verified only. Actual operated staging, production qualification and activation are not established. Exact-head GitHub CI must run.
