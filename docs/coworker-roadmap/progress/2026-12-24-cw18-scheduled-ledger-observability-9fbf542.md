# CW-18 observed scheduled automation admissions

- Objective: Part 05 Pass B.5 report separate automation timing evidence. Existing dispatch collector measured admission-to-first-claim only; it did not expose due-to-durable-admission or reminder enqueue lag.
- Base 9fbf542ce40ec4eb8b283f37ed7419d00061dd6c; work branch work/rukh05-scheduled-ledger-observability.
- Reuse existing collector and sanitized low-cardinality OpenMetrics exporter. Read only cohort-owned due-window rows, immutable revision schedule/profile, canonical occurrence key, exact owner/goal-revision Agent run or matching reminder notification source/owner/automation.
- Count observed time-triggered rows, non-time triggers, unknown lineage, valid run/reminder admissions, invalid binding/clock, skipped/blocked/buffered/accepting/other states separately; distinct p50/p95 delay, NaN for absent metrics.
- No new orchestration, notifications, provider calls, schedule changes or actual telemetry activation. The ledger lacks unseen firings; this is not full scheduled timeliness SLI, not a delivery guarantee or approval.
- Files: existing dispatch collector/exporter, dispatch test module, observability documentation and this note. No overlapping health action logic modified.
- TDD: two initially failing acceptance tests; synthetic local DB fixtures include outsider, wrong owner linked run, invalid time, old/future rows, missing immutable revision, other trigger, valid goal and reminder (quiet-hours visibility distinct). Focused 33 passed; final broader result on PR.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Read-only observed scheduled admission and enqueue diagnostic. |
| Repository-verified | Pending | Final local checks and hosted CI on PR. |
| Staging-verified | No | Independently operated schedules outstanding. |
| Production-qualified | No | Qualified denominator, source custody and approval outstanding. |
| Activated | No | No changes to actual schedules or monitoring. |

- Next: independent owner reconciles the expected schedule inventory and reviewed deadlines/exclusions against actual ingress/Temporal observations; do not treat missing occurrence rows or paused/skipped work as successful.
