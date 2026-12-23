# CW-18 — Reviewed SLI scope and source receipt binding

- Objective: Rukh-05 Pass B.5 requires actual release-specific availability, run completion, and schedule timeliness evidence with monitoring, alert and rollback ownership. The existing aggregate reporting mode accepted syntactically valid claimed provenance digests without verifying the supplied source/definition/rollout snapshots.
- Base: `dda963db4db612588b9c4d1f4dea1d971024040f`; branch `work/rukh05-sli-candidate-binding`. Open #1170 and #1171 use distinct files.
- Implementation: extend existing offline SLI export with all-or-none rollout, reviewed definition and source receipt paths. Bind raw hashes from the bounded parsed snapshot to aggregate identity, route deadline inventory and the original source receipt; recompute canonical count digest excluding self-reference. Require pre-window definition approval and post-window independent source review as well as monitoring/alert/rollback ownership references. Legacy report-only invocation remains readable with explicit unverified provenance; both variants are REPORT_ONLY. No private source or operator references emitted to the summary.
- Regression: reproduced unavailable bound invocation; positive and nine independent malformed/mismatched evidence cases plus partial-input regression passed after implementation. Source consistency is tested with synthetic sanitized aggregate files; no real customer or telemetry data.
- Tests: frozen Coworker/dev dependencies synced. Initial focused SLI selector 22 passed; final 14-module suite 1,509 passed, zero failures/skips/errors. Each module separately checked against the same fresh JUnit report; diff reviewed. Existing test assertions preserved.
- Scope: core observability implementation, tests, COWORKER_SLO contract and unique task note; no parallel collector or telemetry activation. Do not claim 99.9% until a full approved observed window and independently authenticated ingress evidence exist. Capacity, separate quality and recovery, governance, and release approvals remain independently necessary.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Bound reviewed definition, scope and aggregate receipt |
| Repository-verified | Local pass; hosted CI pending | 1,509 tests and 14 module gates |
| Staging-verified | Not claimed | No operated measurement |
| Production-qualified | NO-GO | Actual operated and independent evidence outstanding |
| Activated | No | No configuration/authority changes |

Next: independent review and exact-head CI; real measurements only with authorized monitoring and approved ingress source, then include the reviewed report in the final qualification scorecard.
