# Controlled Cohort Capacity Qualification

The 25-user controlled cohort is an engineering safety ceiling, not evidence that Shuddho is ready for a larger rollout.

Before any proposal to exceed that cohort, Shuddho requires measured capacity evidence from two different test modes plus a fresh healthy production/cohort status.

This gate returns only:

- `ELIGIBLE_FOR_CAPACITY_REVIEW`
- `CAPACITY_NOT_QUALIFIED`

It never changes cohort membership, feature flags, autoscaling configuration, or provider quotas.

## Prerequisite: final canary stage

The supplied canary progression result must be:

```json
{
  "decision": "HOLD",
  "current_stage": "cohort-25",
  "next_stage": null,
  "reasons": ["final_stage_reached"]
}
```

That means the existing 25-user stage has already earned its required healthy windows, observation duration, and real task/provider/Agent sample minimums.

A stage that is merely "running" or has insufficient traffic cannot enter capacity review.

## Two required load reports

### 1. Simulated-provider / infrastructure load

Use a dedicated staging deployment or test environment where model responses are simulated at realistic latency/error distributions.

This report is intended to measure Shuddho-controlled infrastructure:

- authenticated API submission latency;
- PostgreSQL concurrency/backpressure;
- outbox/dispatcher throughput;
- Temporal scheduling;
- worker throughput;
- artifact generation/storage;
- queue growth and drain behavior.

Do not point this test at customer data.

### 2. Budgeted live-provider load

Run a much smaller, explicitly budgeted end-to-end test using real DeepSeek provider calls and synthetic non-sensitive prompts.

This report measures what simulated provider load cannot establish:

- actual model/provider failure behavior;
- real provider p95 latency;
- end-to-end task completion latency;
- actual accounted token use;
- provider/account-level capacity behavior.

Set provider spend alerts/limits before running it.

## Report schema

Both reports use the same schema. The `kind` field is either `simulated` or `live_provider`.

Required fields include:

- release ID and generated timestamp;
- test duration;
- distinct staging accounts;
- offered concurrency;
- submitted/completed/failed/rejected tasks;
- submission p95/p99;
- completion p95/p99;
- maximum queue age;
- provider sample/failure counts;
- provider p95 latency;
- total accounted tokens.

Examples:

- `docs/cohort-capacity-simulated-report.example.json`
- `docs/cohort-capacity-live-report.example.json`

The gate validates report arithmetic and schema before evaluating thresholds. Participating
account count and offered concurrent tasks cannot exceed actual submitted
tasks. The p99 of each submission/completion latency series cannot be below
its p95; equal percentiles are valid. Contradictory evidence is malformed,
not proof of reserve capacity. Missing measurements remain subject to the
existing threshold checks, and consistent aggregates still require independently
authenticated load receipts.

### Derive the report from original private load measurements

The existing capacity CLI can reduce independently captured, sanitized source
measurements without operating load or calling a provider:

```bash
uv run --frozen --extra coworker python -m scripts.cohort_capacity_qualification \
  --measurements /secure/load/original-measurements.json \
  --output /secure/load/derived-capacity-report.json
```

The input is one bounded JSON object with exactly `schema_version: 1`,
`release_id`, `kind` (simulated or live_provider), timezone-aware
`window_start`, `window_end`, and a nonempty `tasks` array. Each task has:

- `task_sha256`, `account_sha256`: independently assigned opaque lowercase SHA-256
  references. One original logical admission attempt per task key; do not expand
  retries into extra successful task observations.
- `offered_at`, `submit_finished_at`, `terminal_at`: original observation timestamps,
  with offer inside [window start, end). Missing response/terminal times are
  null, rather than invented. Completed/failed/cancelled/rejected outcomes
  require ordered response and terminal times; rejected ends at response.
- `outcome`: completed, failed, rejected, cancelled, pending or unknown.
  Pending work has an observed response and no terminal result; unknown
  work may lack a response. Neither is success.
- `max_queue_age_ms`: original observed maximum queue-age measurement
  for the task, or null if unobserved; rejected attempts have null.
- `provider_attempts`: original provider measurements, one unique
  `attempt_sha256`, `state` (completed, failed, unknown or reserved),
  nonnegative integer `latency_ms` or null, and nonnegative integer
  `charged_tokens` (including conservative reservations) per row. Unknown
  outcomes count as provider failures; reserved-only rows retain their
  charge without claiming a provider result. Simulated mode supplies an empty
  provider list; rejected work cannot contain provider/queue evidence.

The reducer computes distinct accounts, counts all original tasks (cancelled,
pending and unknown remain in the submitted denominator), and derives actual
peak offered-work concurrency from half-open offer-to-terminal intervals
(or observed window end when right-censored). End events precede new starts
at the same instant. It calculates nearest-rank submission p95/p99 from
response times, completion p95/p99 from completed tasks only, max queue age,
provider p95 and accounted token totals. Missing response/queue/provider
latency evidence suppresses the corresponding measurement, rather than
discarding missing rows. The original window end is the report's timestamp
so regeneration cannot refresh old load evidence.

The output has the unchanged report schema and omits source identifiers;
the CLI prints SHA-256 for the input and output and writes a private,
non-overwrite file. Keep the original private input and independently reviewed
source/coverage/candidate receipts. This is a report producer, not a new
qualification gate, a statement of data authenticity, or authority to run
load. Feed the derived report into the same reviewed capacity workflow only
after independent source and runtime verification.

## Reserve capacity

The checked-in first review plan uses:

```
expected_peak_concurrency = 10
min_reserve_ratio = 1.5
```

Therefore both reports must demonstrate at least 15 offered concurrent tasks.

This is an initial review assumption, not a claim that 10 concurrent model calls are Shuddho's production peak. Replace it with observed demand before relying on the result for a larger rollout.

## Initial qualification thresholds

The template currently requires, among other controls:

**Simulated/infrastructure**
- at least 10 distinct synthetic accounts;
- at least 200 tasks;
- ≥99% completion success;
- ≤1% rejection;
- submission p95 ≤500 ms and p99 ≤1 s;
- completion p95 ≤15 s and p99 ≤30 s under the simulated model;
- max queue age ≤30 s.

**Live provider**
- at least 5 staging accounts;
- at least 20 real-provider tasks;
- ≥95% completion success;
- ≤5% rejection;
- completion p95 ≤120 s and p99 ≤180 s;
- provider failure rate ≤5%;
- provider p95 ≤90 s;
- average accounted tokens ≤20,000 per completed task.

These are conservative starting thresholds and must be reviewed against real product expectations and provider contracts.

## Fresh health after the load

Both load reports must be fresh, and the operator status supplied to the gate must be generated **after both reports**.

That status must still be:

- `CONTINUE_COHORT`;
- zero breaches.

This prevents a load test from "passing" while leaving the actual cohort unhealthy afterward.

## Run

```bash
uv run python scripts/cohort_capacity_qualification.py \
  --plan docs/cohort-capacity-plan.template.json \
  --rollout /secure/release/cohort-rollout.json \
  --progression /secure/release/cohort-25-progression.json \
  --simulated-report /secure/capacity/simulated.json \
  --live-report /secure/capacity/live-provider.json \
  --operator-status /secure/release/post-capacity-status.json \
  --output /secure/release/capacity-qualification.json
```

A successful output means only that the measured evidence is eligible for human capacity review. New operational runs bind the exact rollout-manifest SHA-256 into the qualification so later scale review cannot reuse capacity evidence across a changed rollout.
The capacity CLI parses, validates and hashes the same bounded, stable
snapshot of each of its six input files. Duplicate or ambiguous JSON and
symlinked/non-regular evidence are rejected by the shared evidence reader.
Use a new output pathname inside the protected evidence directory for every
run: the report is created atomically with private permissions and never
overwrites a prior report nor an input. Negative qualification reports are
retained too. Hashes attest the bytes used by the gate, not that an operator
actually ran the load or independently authenticated the receipts.

It is **not** authorization to:
- exceed 25 users;
- increase provider spend;
- add regions;
- claim billion-user scale;
- remove backpressure or rate limits.

## Next review

After qualification, capacity review should decide the next bounded stage from measured demand, cost, provider quota, error budget and operational staffing.

Do not hard-code a 25 → 100 or 25 → 1000 expansion before those measurements exist.


The file readers and in-memory qualification functions use the same plan
and measurement validators. All entrypoints reject malformed or foreign
release/kind reports, nonfinite/negative measurements, impossible terminal
counts or provider counts, and thresholds substituted outside the approved
plan. Genuine threshold failures still produce negative qualification reports;
a malformed input is not evidence and cannot qualify. This does not
authenticate the operator or permit any capacity activation.

## Dynamic post-scale requalification

The original qualification path starts after the fixed `cohort-25` canary reaches `final_stage_reached`.

After a schema-v4 bounded expansion has been deployed and verified, later stages are not added to the original 5 → 10 → 25 canary plan. Instead, run [post-scale cohort observation](POST_SCALE_COHORT_OBSERVATION.md).

When that gate returns `ELIGIBLE_FOR_REQUALIFICATION`, set this capacity plan's `final_stage` to the exact dynamic stage name and use the post-scale observation artifact as the progression input.

The same simulated and live-provider capacity thresholds then apply again. A post-scale HOLD or STOP result cannot enter capacity qualification.

For dynamic requalification, the report generation timestamp and declared test
duration must allow the entire test to fit after the new activation epoch.
A pre-epoch report or a duration that cannot fit after activation does not
qualify, even if it is still inside the freshness limit. The post-load health
timestamp must not be in the future. These are necessary timing checks:
schema-v1 generation time is not independently verified test start/end evidence.
The operator must retain the actual observed window and candidate-bound receipts
for review; a timestamp check alone cannot establish operated capacity or SLO.

## Before the initial private pilot (Rukh-05 Pass B)

The 25-user completion prerequisite remains mandatory for **expansion**. A
separate pre-admission mode of the existing evaluator lets the operator review
staging-only capacity of the exact frozen 5–10-user pilot candidate without
pretending a canary has already run. Set the reviewed capacity plan's
`final_stage` to `pilot-preflight`; retain the same simulated and live-provider
threshold fields. Do not conflate the proposed pilot's size with its peak task
concurrency. Both reports require actual, independently authenticated synthetic
staging measurements; obtain budget approval before any live-provider run.

Pass the private version-2 Day 9 candidate manifest (metadata only; this does not
read any heldout cases) and an independent binding receipt in place of
`--progression`:

```bash
uv run --extra coworker python -m scripts.cohort_capacity_qualification \
  --plan /secure/pilot/capacity-plan.json \
  --rollout /secure/pilot/cohort-rollout.json \
  --pilot-manifest /secure/pilot/frozen-candidate-manifest.json \
  --pilot-binding /secure/pilot/capacity-binding.json \
  --simulated-report /secure/pilot/simulated-report.json \
  --live-report /secure/pilot/live-provider-report.json \
  --operator-status /secure/pilot/post-load-staging-health.json \
  --output /secure/pilot/capacity-qualification.json
```

The post-load operator status is a schema-version 2 envelope containing exactly
`schema_version`, `release_id`, `environment: "staging"`,
`decision: "STAGING_HEALTHY"`, an empty `breaches` list, `generated_at`,
`source_revision`, `rollout_manifest_sha256`, `candidate_identity_sha256`,
`snapshot` (original sanitized aggregate produced by the existing cohort health
collector), and `thresholds` (original reviewed health threshold object).
The timestamp must follow both load reports and agree with the snapshot's
observed UTC instant. The candidate digest is canonical JSON of the frozen
runtime identity. Re-evaluate using the existing health gate and the reviewed
thresholds; reconcile counts and rates and require measured task/provider
samples and known provider latency. A healthy label alone, identity drift, or
a snapshot breaching health thresholds cannot qualify. The existing binding
receipt binds the entire operator envelope's bytes, not an independently
authenticated data source. Preserve old reports; regenerate a new report only
from authentic original measurements, never from a fabricated snapshot.
The private binding receipt has exactly:

- `schema_version`: integer 1; `release_id` and `source_revision`: exact candidate.
- `environment`: staging; `frozen_at` and `verified_at`: timezone-aware dates,
  with both entire measured durations fitting after the freeze, and the
  independent review following staging health and not in the future.
- `candidate_runtime_verified`, `synthetic_accounts_only`, `budget_approved`:
  boolean true only after the authorized operator independently verifies those claims.
- `evidence_ref`: the private independent review reference.
- `artifact_sha256`: exact raw-file digests of `capacity_plan`,
  `rollout_manifest`, `candidate_manifest`, `simulated_report`,
  `live_report` and `operator_status`.

The resulting `ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW` (or
`CAPACITY_NOT_QUALIFIED` if thresholds fail) is distinct from the existing
expansion decision; it cannot satisfy the scale review gate. The report retains
source revision, canonical candidate-identity digest, raw candidate-manifest
digest, bound rollout, measurements and all actual input digests. Store it
privately and never overwrite an earlier decision. This is source support for
the pre-pilot capacity review, not a live capacity run or approval for admission;
the required Day 10 evidence composition and independent human review remain
separate. No 99.9% availability claim follows from a load test.
