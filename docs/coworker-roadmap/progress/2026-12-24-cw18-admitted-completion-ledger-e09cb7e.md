# CW-18 — supporting evidence for admitted-run completion

- Objective: Rukh-05 Production Qualification Pass B5 and CW-18 separate admitted-run completion from API availability and scheduled timeliness. Existing dispatch and schedule metrics do not measure admitted completion, and health failure-rate observations count terminal rows by mutable update time. Add durable completion observations to the existing cohort collector and exporter, not a new gate or ledger.
- Dependencies: existing outbox-backed task/Agent admission, current event sequence, owner-bound Agent events, durable deadline; #1184 final SLI recomputation merged, #1187 independently reconciles expected scheduled occurrences (open at selection). This patch does not modify shared SLI source validator, schedule measurement, or final decision.
- Base: main `e09cb7ed6714506052f9af051eb395e72b9942f7`. Work branch `work/rukh05-admitted-completion-ledger`; final PR head and CI recorded on PR.
- Files: existing collector, OpenMetrics exporter, dispatcher regression module, collector documentation, this task note.
- Interface: additive aggregate `admitted_completion_ledger` in health snapshot, one independent task/Agent count object; no database schema, external service, flags, or new authority. Every retained outbox-backed admission created in [cutoff, now) belongs to exactly one outcome category. Match the current state-event sequence, owner where persisted, state and valid chronology; compare the completed event time with the durable deadline. Active past-deadline and right-censored, missing or stale event, unknown and invalid evidence are separate. No completion ratio or inference of acceptance. Old reports emit NaN, empty observed ledger has zero counts.
- Acceptance: synthetic task and Agent rows over boundaries, on-deadline completion, late completion, failure/cancel/needs-input/blocked, overdue vs right-censored, missing latest event, mismatched owner/state, invalid clocks, multiple events, unrelated owner, inline and out-of-window work, legacy metrics. Exact count reconciliation on both. Only aggregate counts leave the query.
- RED: 3 new focused cases failed on missing completion diagnostics; all 40 focused health/dispatch/export tests passed after implementation. Added stale earlier-event check to final run.
- Tests: frozen dev+Coworker dependencies; broad source cohort, Day10, admitted-pilot, SLI, runtime qualification helper and staging contract tests with JUnit and mandatory module checker.
- Boundaries: no deployments, user data access, provider calls, secrets, telemetry activation or external transaction. Synthetic local database only. Existing kill switches and schema unchanged.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing observer and export with owner-scoped durable counts |
| Repository-verified | Pending CI | Focused and broad local test results below |
| Staging-verified | No | Matching candidate and private operated evidence still required |
| Production-qualified | No | Independent review, real load/recovery/SLI and approvals not established |
| Activated | No | No flag or deployment change |

- Residual risks: retained durable admissions do not establish complete admission coverage after retention/deletion; completed events are not human acceptance, and stored deadlines are not independent reviewed workflow deadlines. Independent admitted inventory, classification/exclusions, incidents, missing intervals and candidate freeze remain prerequisites. No 99.9% claim.
- Next: exact-head CI; reconcile future independently reviewed admitted inventory with these diagnostic counts without weakening the final SLI contract.
- Final broad source verification: 1,286 passed, zero skips/failures/errors; all eight required-module gates passed. No actual live provider evaluation or operated SLI claim.
