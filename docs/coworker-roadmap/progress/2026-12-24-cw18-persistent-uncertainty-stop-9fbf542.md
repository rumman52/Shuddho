# CW-18 persistent consequential-action uncertainty stop

- Objective: Part 05 Pass B.5 monitoring and recovery. An unresolved provider action must not stop triggering the health gate merely because its preview was created before the rolling window; recent completions must be represented in that window.
- Base 9fbf542ce40ec4eb8b283f37ed7419d00061dd6c. Work branch work/rukh05-health-uncertain-action-window.
- Reuse existing cohort health collector and shared exporter. Aggregate terminal outcomes by finished_at (legacy missing timestamp falls back to created_at), [cutoff, now); report a separate cohort-scoped all-time unresolved outcome count. Both aggregate measures collected in one SQL query. No per-account identifiers emitted.
- Keep existing windowed metric and failure-rate denominator. When actions are enabled, STOP if unresolved exceeds existing threshold, or count is missing/inconsistent; no second stop gate. Existing disabled capability behavior retained.
- Add sanitized metric with NaN for missing legacy observation. No automatic transactions, retries, reconciliation, policy changes or monitoring activation.
- Files: existing health/export scripts, tests, health/observability docs, unique task note.
- TDD: 4 initially failing assertions; tests use synthetic local SQLite rows, independent outsider, future result, old/recent uncertainty and already reconciled rows. Focused 31 passed, broader 522 passed, zero skips/failures. Hosted CI pending.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Terminal-window measurements and persistent unresolved STOP. |
| Repository-verified | Pending | Exact local test evidence and CI on PR. |
| Staging-verified | No | No hosted observations or actual provider mutation. |
| Production-qualified | No | Operational monitoring and independent approval outstanding. |
| Activated | No | No capability or rollout changes. |

- Next: operator reviews actual approved aggregate health collection, preserves prior receipts, and independently reconciles uncertainty without automatic resend. STOP is an alert, not an auto-mutation.
