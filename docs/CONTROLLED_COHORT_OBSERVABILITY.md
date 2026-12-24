# Controlled Cohort Observability Export

This increment turns the controlled-cohort health decision into artifacts that standard operations tooling can consume without adding a public metrics endpoint or a second release-control implementation.

It reuses the exact snapshot and STOP/CONTINUE evaluator from `scripts/cohort_health_gate.py`.

## Outputs

The exporter writes two files atomically:

1. **OpenMetrics/Prometheus text format** for a textfile collector or equivalent.
2. **Operator JSON status** for incident automation, dashboards or change-ticket attachment.

It intentionally emits no account IDs, subjects, prompts, documents, file names, email/calendar content, OAuth data, raw provider responses or model text.

## Run

```bash
uv run --extra coworker python scripts/cohort_observability_export.py \
  --rollout /secure/path/cohort-rollout.json \
  --thresholds /secure/path/cohort-health-thresholds.json \
  --prom-output /var/lib/node_exporter/textfile_collector/shuddho_coworker.prom \
  --status-output /secure/path/shuddho-coworker-status.json
```

The process exits non-zero when the shared evaluator returns `STOP_ROLLOUT`. Files are still written first so the monitoring system sees the STOP state and breach count.

## Exported metric families

The text export includes stable, low-cardinality numeric metrics for:

- continue/stop state and breach count;
- snapshot timestamp and observation window;
- configured cohort member count;
- active tasks, Agent runs and provider actions;
- oldest active work age;
- task samples/completions/failures/needs-input and success/failure ratios;
- model attempt samples, failed/unknown count, failure ratio, p95 latency, conservative token accounting and in-flight reservations;
- Agent samples/failures/failure ratio;
- Research samples/failures/failure ratio;
- consequential action samples/failures/unknown outcomes/failure ratio in the terminal completion window, and `shuddho_coworker_cohort_actions_unresolved_outcome_unknown` for all currently unresolved provider outcomes within the configured cohort;
- aggregate cohort storage bytes.

When a ratio has no measured samples, or an old snapshot lacks the all-time unresolved-action measurement, the metric value is `NaN` rather than inventing a healthy zero.

The metrics intentionally contain **no labels**. This keeps cardinality fixed and prevents release IDs or user-derived values from leaking into the metrics surface. Release identity belongs in the operator JSON and deployment metadata.

## Suggested alerts

For the first cohort, alert at minimum on:

- `shuddho_coworker_cohort_stop == 1`;
- `shuddho_coworker_cohort_breaches > 0`;
- exporter/scheduler failure or stale snapshot timestamp.

The detailed threshold comparisons still live in one place: `cohort_health_gate.py`. Do not duplicate them as slightly different alert rules.

## Collection model

A recommended deployment is an external scheduler every five minutes:

1. run the exporter using read-only application database access;
2. let a node-exporter textfile collector or equivalent scrape the `.prom` file;
3. archive the small JSON status with the release/change record;
4. alert operations if the command exits non-zero or the STOP metric becomes 1;
5. operators invoke the manifest's documented kill switches through the deployment platform.

The exporter itself never receives deployment-admin credentials.

## Failure behavior

Atomic replacement prevents a scraper from reading a partially written metrics file.

If snapshot collection fails entirely, the previous metrics file may remain on disk. Monitoring must therefore alert on a stale `shuddho_coworker_cohort_snapshot_timestamp_seconds` value and on scheduler/exporter execution failure.

A `CONTINUE_COHORT` result is not permission to expand the cohort. Cohort expansion remains a separately reviewed release decision.

## Scheduled automation admission diagnostics

The same read-only collector now emits
`shuddho_coworker_cohort_scheduled_ledger_*`. These metrics cover **observed
durable occurrence rows** with due times in [cutoff, snapshot time), scoped
to the configured cohort. They use the immutable automation revision rather
than the current edited schedule and validate the canonical occurrence key,
owner, goal/revision and linked run or reminder receipt.

The total observed rows reconcile into time-triggered, non-time-triggered and
unclassified lineage. Time-triggered rows reconcile into valid Agent run
admissions, valid reminder enqueues, invalid bindings/clocks, blocked/skipped/
buffered/accepting and other states. Report due-to-admission and due-to-enqueue
p50/p95 separately. The reminder timestamps refer to durable enqueue, not
visibility, browser-push delivery or user reading; quiet hours can defer
visibility. Skipped rows are not automatically approved exclusions. Missing
historical measurements remain NaN; no samples means no percentile.

This is supporting diagnostic evidence, **not** the scheduled timeliness SLI
denominator. A missing Temporal firing may produce no occurrence row at all.
An independently reviewed expected-occurrence inventory, approved deadlines
and pause/exclusion policy, incident and missing-interval accounting are still
required by the SLO contract. No schedule, notification, provider call, or
cohort is modified by the collector.


## Admitted completion diagnostics

The existing collector also exports
`shuddho_coworker_cohort_{task,agent}_completion_ledger_*` separately from
dispatch lag, observed terminal failure rates, and scheduled admission. The
cohort-scoped denominator is retained outbox-backed Task/Agent admissions
created in [cutoff, snapshot time); inline children and other owners are not
counted. The current state event must match the durable event sequence and
state, and for Agent events also the owner. Older events cannot substitute for
a missing or mismatched current event. The terminal event timestamp, not the
mutable row updated-at field, is compared with the durable admission deadline.

Each admission belongs to exactly one category: completed on time (inclusive
deadline), completed late, failed, cancelled, needs input, blocked, overdue
active, right-censored active, unverified binding/state or invalid clocks.
Events after observation time or before admission and deadlines before
admission are invalid; active admissions whose deadline has elapsed are
overdue, not dropped. Missing historical exports emit NaN; an observed empty
ledger has zero counts. Only aggregate counts are exported.

These are private **supporting diagnostics**, not a qualified completion SLI:
retention can remove rows, a completed event does not prove a human-accepted
deliverable, and a durable deadline does not prove the independently frozen SLI
definition. The approved ingress/admission inventory, frozen deadlines,
reviewed outcome and exclusion policy, incidents, missing intervals and
independent source verification are still required. Do not use the counts to
claim 99.9% availability or to activate a cohort.
