# CW-20 — Require the measured Day 8 profile in the Day 10 handoff

- Objective: Rukh-05 Pass B items 1, 2 and 6 require the paired development quality/economics decision before freezing the candidate, and a final release decision that rejects missing mandatory evidence. The existing Day 10 assessor did not consume Day 8 evidence.
- Baseline: `a5c418d521a3e9b918e9b941c0cbdceb0feeb2a5`; branch `work/rukh05-economics-evidence`. Open #1168 and #1169 touch distinct paths.
- Interface: optional-to-invoke `--day8-development` (required for a qualifying decision); accepts one private structured original pair plus release-bound independent verification receipt. Reuse the existing `compare_day8_development` and `load_suite(development_only=True)`; recompute the cheapest eligible profile and freeze digest, require them to match the receipt, require candidate identity/Day 9 manifest digest and provider/model match, and require verification strictly before the Day 9 start. Missing/failed evidence now has an explicit blocker and unknown scorecard values. Exact raw receipt hash is preserved by the same bounded read; no new parallel gate or evaluator.
- Reproduction: nine synthetic tests reproduced a falsely eligible composition result without valid Day 8 evidence. The same tests now pass, including missing input, mismatched freeze/profile/identity/manifest, unverified and late receipt, missing cost, and different model. Positive fixture uses real pinned development-only cases and the actual comparator, never provider traffic. Added exact CLI byte-digest regression.
- Tests: frozen Coworker/dev dependencies synced. Initial targeted 10 passed. Full focused Day 10 suite passed (402 before additional CLI case). Final broad 14-module suite: 1,723 passed, zero skips/failures/errors; every mandatory module checked separately against the fresh JUnit artifact. Diff reviewed. No existing test assertions removed.
- Files: `scripts/day10_release_decision.py`, `tests/test_day10_release_decision.py`, `docs/DAY10_CONTROLLED_HANDOFF_2026-11-12.md`, this task note. No other behavior changed. Existing archival reads and missing-input source-only mode remain supported.
- Boundaries: structured synthetic fixture inputs only; no heldout reads, provider activity, live telemetry, deployment, payments, policy edits, or activation. The assessor cannot authenticate independently supplied receipts or observable runtime settings; C and independent review must verify genuine cost/latency/quality provenance and exact deployed configuration. A mismatched freeze source fingerprint requires requalification, not rewriting history.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Required recomputed Day 8 binding |
| Repository-verified | Local tests passed; hosted CI/review pending | 1,723 tests and 14 mandatory module checks |
| Staging-verified | Not claimed | No hosted operations |
| Production-qualified | NO-GO | Actual measurement, D custody, governance, staging and approvals outstanding |
| Activated | No | No authority or feature changes |

Next: exact-head CI and independent review; genuine operator-produced Day 8 receipt before protected Day 9 evaluation. Continue other independent work without waiting for merge.
