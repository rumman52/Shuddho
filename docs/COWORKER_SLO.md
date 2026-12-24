# CW-18 — Availability SLI and SLO measurement contract

Status: **proposed measurement contract; not observed, not release authorization**. The 99.9% target is not a production claim. This contract fills CW-18 Step 1 and Part 05 §8; approval of endpoint deadlines, collection source and workload is required before measurement.

## Primary availability SLI

Request-based, over one complete rolling 30-day UTC window [start, end). Freeze the release SHA, rollout digest, API/worker build, database/model identity, approved member scope and per-route deadline before collecting the window. Split evidence on material identity/policy changes; never blend another release or silently reset a poor window.

Eligible denominator: every attempt reaching the approved service boundary for an enabled, in-scope user-facing route by an authorized member, within approved quotas and supported request schema. Include eligible requests whose response is lost, times out or cannot reach the application because of DNS/TLS, gateway, server, dependency, database or provider failure; use the approved ingress/client-side observation boundary to detect those failures, not application-success logs alone. Each retry is a separate request. A request is good only if its contractually correct response, including an explicit legitimate needs-input state, arrives before the frozen endpoint deadline. A transport-level 200 hiding an application failure is bad. An accepted 202 is good for admission only if durable admission is confirmed; it is not evidence of completed work.

Excluded, recorded separately: authenticated negative access tests, expected malformed/invalid requests, expected unauthorized/nonmember or revoked access denials, explicit above-contract quota requests, non-user health probes, load-test traffic and user cancellation before the service accepted work. Do not exclude system-imposed overload, capacity errors, unclassified 429s, server/provider failures, planned maintenance or failures hidden by fallback. If classification is uncertain, keep it in a separate unknown bucket and mark the observation incomplete rather than dropping it.

Report exact integers: eligible_good, eligible_bad, each exclusion reason, unknown, missing collection intervals, total observed attempts; reconcile mutually exclusive counts. Availability = eligible_good / (eligible_good + eligible_bad); error fraction = eligible_bad / eligible. Target is 999/1000, compared exactly: 1000 × good >= 999 × eligible. Allowed failed requests = floor(eligible/1000). Zero eligible attempts or incomplete/unreconciled ingress coverage means **not measurable**, not 100%. Example: 999/1000 exactly meets the point target; 998/1000 misses it. Do not imply future reliability from a small cohort. The 43.2-minute figure applies only to a separately defined time-based 30-day SLI, not this request SLI.

Measure per route class and pooled: writing/review, enabled coworker read/admission, owner-authorized artifact access. Freeze the actual route allowlist and deadlines from the exact release with Owner C; disabled capabilities are not added to the denominator. Report eligible counts, p50/p95/p99 end-to-end, status/error class counts, and the window completeness. Also report distinct, non-substitutable SLIs: accepted durable task completion within the frozen workflow deadline, queue wait from admission to first claim, scheduled occurrence timeliness under approved schedule/pause semantics, and restore/recovery RTO/RPO. Cancelled/needs-input/blocked jobs must have explicit outcome accounting; never call them successful deliverables unless the task contract defines that outcome as useful and a reviewer confirms it.

### Derive admitted-run completion counts from an independent inventory

The existing cohort observability exporter also supports a private, offline
admitted-completion count mode. Unlike retained outbox diagnostics, the
expected inventory must account for independently inventoried admissions even
when no terminal row survives, and for non-admissions and approved test
exclusions. This does not read or modify a live database:

```bash
uv run --frozen --extra coworker python -m scripts.cohort_observability_export \
  --admission-observations /secure/qualification/admission-observations.json \
  --admission-definition /secure/qualification/reviewed-sli-definition.json \
  --admission-policy /secure/qualification/reviewed-workflow-deadlines.json \
  --admission-counts /secure/qualification/admission-counts.json
```

The independently reviewed policy has exactly `schema_version: 1`,
`release_id`, `revision`, `rollout_manifest_sha256`, `definition_sha256`,
`approved_at`, and `workflows`. Each workflow key is an opaque SHA-256 of the
reviewed workflow identity; its rule contains positive integer `deadline_ms`
and a unique, nonempty list of `accepted_states`: completed, needs_input,
blocked or cancelled only where that specific outcome is explicitly useful
under the approved workflow contract. Failure and unknown can never be
accepted states. Policy approval must follow definition approval and precede
the observation window.

The bounded private observation object has exactly `schema_version: 1`,
the same release, revision, rollout and definition digests, `policy_sha256`,
`window_start`, `window_end`, `observed_through`, and:

- `coverage` with original nonnegative `missing_collection_intervals` and
  `incidents` counts.
- `expected`: each unique opaque `admission_sha256` has `entry_at`,
  `admission_state` (admitted, not_admitted, unknown),
  `workflow_sha256`, `deadline_at`, `exclusion` and `evidence_sha256`.
  An admitted entry must be the original durable admission instant inside the
  measured window, deadline equal to that instant plus reviewed workflow
  deadline. Only evidenced allowed test/load exclusions apply to admitted
  work. Non-admissions must use the not_admitted exclusion and have no
  deadline/workflow; unknown admission state has no exclusion or deadline.
- `observed`: each unique matching admitted key has actual terminal
  `state` (completed, failed, cancelled, needs_input, blocked, unknown),
  `observed_at`, original `evidence_sha256`, `review` (accepted, rejected,
  unreviewed), `reviewed_at` and `review_evidence_sha256`. Accepted/rejected
  require independently authenticated review at/after the terminal instant;
  unreviewed has null review time/evidence. Acceptance requires the reviewed
  policy to permit the observed state.

An on-time reviewed useful outcome is good; late, unsuccessful or rejected
terminal work is bad. A completed event without the required review stays
unknown; missing admitted events after deadline are bad only with complete
collection, otherwise unknown (including right-censored work). Explicit
unknown outcomes/admissions are never successes or exclusions. Duplicate,
unbound, mismatched deadline or impossible chronology is invalid. The private
non-overwrite output retains raw input, definition and policy digests but
omits opaque source identities and yields the exact aggregate
`admitted_run_completion` count object for the existing SLI report.
It never authenticates upstream coverage or human review, performs load,
makes a target decision, or qualifies a cohort. Independently validate
inventory completeness, original durable deadlines and actual reviews before
binding the full release evidence.

## Evidence and privacy

Use the existing `scripts/core_agent_observability.py` exports for task/model/tool economics and `scripts/cohort_health_gate.py` for health and STOP signals; neither run counts nor health samples prove request availability. Collect request-level measurements only from an independently approved ingress or monitoring source with missing-interval detection. Retain sanitized aggregate counts and provenance: release ID, revision, rollout digest, UTC window, metric/version, route class, status class, counts/latencies, receipt SHA and operator reference. Do not collect prompts, source content, URLs with query strings, account identifiers, raw tokens or personal message contents. The private evidence directory, region, consent, retention and deletion require separate approval; PostHog capture remains disabled until #584 is resolved. A missing source or incomplete coverage blocks any observed SLO claim.

Do not lower mandatory Day 8/9/10 quality, recovery, security or approval thresholds. Availability is not permission to launch; any unauthorized access, duplicate mutation or other safety violation remains independently disqualifying.

## Private aggregate reporting helper

The existing observability command has an offline, report-only mode:

```bash
uv run --frozen --extra coworker python -m scripts.core_agent_observability \
  --sli-input /secure/qualification/observed-sli-counts.json \
  --sli-report /secure/qualification/observed-sli-summary.json
```

Supply a schema-version 1 JSON object containing `revision` (40 hex digits),
`rollout_manifest_sha256`, `definition_sha256` (approved scope/deadlines and
classification definitions), `source_evidence_sha256` (actual private aggregate
source receipt), and timezone-aware `window_start` / `window_end`. Set
`enabled_route_classes` to the reviewed unique subset of `writing_review`,
`coworker_read_admission`, `artifact_access`; `request_availability` must contain
exactly those keys. Also supply distinct `admitted_run_completion` and
`scheduled_timeliness` count objects. Each count object has integer
`eligible_good`, `eligible_bad`, `unknown`, `missing_collection_intervals`,
`total_observed`, `incidents`, and an `excluded` map of allowed reason counts
(omit unused reasons). Request reasons are `expected_negative_test`,
`malformed_request`, `unauthorized_or_revoked`, `above_contract_quota`,
`health_probe`, `load_test`, and `cancelled_before_admission`. Work metrics allow
`expected_negative_test` and `load_test`; only completion allows `not_admitted`
and only schedule allows `approved_paused_occurrence`. Provider/system failures,
late/missed eligible work and unknown results are not exclusions.

Counts reconcile independently before pooling; unknown, missing intervals,
unreconciled counts or zero denominator suppress the affected ratio. The
request target and integer error budget are evaluated only for a full 30-day
window with complete eligible counts, using exact integer comparison. Shorter
windows can show descriptive ratios, never a target decision. Final Day 10
review requires a strictly positive eligible denominator and a consistent
measured ratio for every declared request class, pooled request counts,
admitted-run completion, and scheduled timeliness. An empty or entirely
excluded interval can have reconciled counts and no missing collection
intervals, but it does not provide a measurable SLI and cannot satisfy the
final review gate. Pooled incident
and missing-interval sums represent route incidences, **not** distinct incidents
or time intervals. No target is inferred for completion or scheduled timeliness.
The command hashes the actual input bytes, refuses to overwrite an existing
result, and never connects to a database/provider or emits telemetry. The
success exit code confirms report generation only, not target achievement.
Input identity digests are declared references: their independent custody,
classification correctness, source coverage, actual deadlines/latencies,
incident review, release binding and operated evidence still require Owner C/D
verification. No SLO claim or release authorization is generated.

### Derive request counts from independent ingress/client observations

An aggregate request count cannot itself detect missing or late responses.
Use the existing observability command's report-only ingress-count mode with
private original source observations and the exact reviewed SLI definition:

```bash
uv run --frozen --extra coworker python -m scripts.core_agent_observability \
  --sli-request-observations /secure/qualification/ingress-observations.json \
  --sli-definition /secure/qualification/reviewed-sli-definition.json \
  --sli-request-counts /secure/qualification/request-counts.json
```

The bounded original JSON object has exactly `schema_version: 1`,
`release_id`, `revision`, `rollout_manifest_sha256`, `definition_sha256`,
timezone-aware `window_start`, `window_end`, `observed_through` (capture
through end or later, never future), and three source collections:

- `coverage`: exact route keys from the reviewed definition, each containing
  original nonnegative integer `missing_collection_intervals` and `incidents`.
  An uncertain boundary or missing intervals cannot be certified complete.
- `expected`: one opaque unique `request_sha256` for every independently
  inventoried ingress/client attempt in the approved window, with
  `route_class`, `started_at`, `classification` (eligible, excluded or unknown),
  `exclusion` (null except an allowed reviewed reason), and the original
  `classification_evidence_sha256`. Each retry is a separate request;
  do not use application successes alone as the inventory.
- `observed`: zero or one independently evidenced response/outcome per key,
  with `request_sha256`, `outcome` (contract_correct, failed, unknown),
  `observed_at`, and `evidence_sha256`. Contract-correct means the complete
  reviewed response contract was met, not merely HTTP 200 or 202. An accepted
  admission must have durable admission confirmation, not inferred completion.

The definition's raw SHA, release and rollout must match, its approval must
precede the observed window, and its original per-route deadlines are used.
A correct response at/before deadline is good, late or failed is bad. Missing
response beyond deadline is bad with complete collection; missing response
before deadline or during incomplete collection stays unknown. Unknown
eligibility/outcome is not success or an exclusion. Duplicate or unexpected
keys, invalid chronology, and unapproved exclusions are rejected.
The result's `request_availability` value uses the existing aggregate count
schema with exact route totals; it omits source identifiers and retains the
input/definition digests. Use that aggregate as one input to the distinct SLI
report together with independently derived admitted-completion and scheduled
timeliness counts. No target or qualification is issued by this reducer.
Independently verify the source's complete coverage, actual classification,
receipts and privacy approval; do not activate telemetry or operate services
from this command. Missing upstream attempt records cannot be discovered by
a local reducer without the independent boundary inventory.

### Bind the reviewed definition and actual source receipt

For a candidate-specific operational review, supply the three additional
private inputs together. The older two-file invocation remains an unverified
report-only summary; it cannot provide reviewed provenance.

```bash
uv run --frozen --extra coworker python -m scripts.core_agent_observability \
  --sli-input /secure/qualification/observed-sli-counts.json \
  --sli-rollout /secure/qualification/cohort-rollout.json \
  --sli-definition /secure/qualification/reviewed-sli-definition.json \
  --sli-source-receipt /secure/qualification/independent-source-receipt.json \
  --sli-report /secure/qualification/observed-sli-summary.json
```

The definition and source receipt both use integer `schema_version: 1`,
`release_id` from the rollout, `revision` from the SLI input, and
`rollout_manifest_sha256` of the exact rollout file. The SLI input records
the three raw file SHA-256 values (rollout, definition, source receipt).

The definition has exactly these additional fields:

- `approved_at`: timestamp at or before the UTC observation start.
- `route_deadlines_ms`: map of every reviewed enabled route class to a positive
  integer deadline, matching the input's route inventory exactly.
- `collection_boundary_ref`, `monitoring_ref`, `alerts_ref`,
  `rollback_owner_ref`, `owner_c_review_ref`: nonempty references to
  independently reviewed monitoring, alerting, responsibility and approval.

The independently authenticated sanitized source receipt has exactly these
additional fields:

- `definition_sha256`, `window_start`, `window_end`: the matching definition
  digest and original observation window.
- `aggregate_sha256`: SHA-256 of the complete SLI aggregate object excluding
  only `source_evidence_sha256` (to avoid circular hashing). Canonical
  serialization is sorted keys, compact separators, UTF-8, no nonfinite numbers,
  matching the existing canonical JSON SHA helper.
- `source_ref`, `verified_at`, `independently_verified`: a private
  evidence reference, timestamp after the observation and not in the future,
  and boolean true only after independent review of the actual source.

The result retains matched raw digests and reviewed route deadlines, but not
private source or operator references. A mismatched release, received count
digest, definition, route scope, deadline, ownership or time is rejected.
`MATCHED_REVIEWED_RECEIPTS` describes local consistency, not independent
authentication. The output is still `REPORT_ONLY`; the three counts and
availability target remain separate and observed-only. No SLI or capacity
result substitutes for safety, recovery, governance or the final pilot
authorization. Missing intervals and unknown or zero denominators never
become a 100% availability measurement.

### Match the complete frozen runtime identity

Release revision and rollout alone do not establish that API/worker images,
schema and model remained fixed. For the candidate-specific handoff, also pass
`--sli-candidate-manifest /secure/qualification/sli-candidate-runtime.json`.
This is a sanitized schema-version 2 runtime envelope, with exactly
`schema_version`, `release_id`, `candidate_revision`, `candidate_model`,
`rollout_manifest_sha256` and `candidate_identity`. Copy the independently
reviewed runtime identity from the frozen candidate without any heldout inputs,
answers, reviewer identities or custody material. The existing Day 9 runtime
validator checks the API/worker source and image digests, exact schema,
provider/model, registries, context budget, all 43 capability flags, canonical-only
disabled flag and readback digests. The rollout capability booleans must match.

Use integer schema version 2 for both the reviewed definition and the independent
source receipt, adding `candidate_manifest_sha256` to each (SHA-256 of the
actual sanitized runtime-envelope bytes). The existing aggregate and definition
hashes and review chronology remain mandatory. A changed/missing envelope,
mismatched identity/flags or omitted binding prevents the bound report.

Version 1 definition/receipt pairs remain readable, with
`candidate_identity_status: UNVERIFIED`; they must not be used to claim the
complete frozen runtime was observed. Version 2 records
`MATCHED_FROZEN_CANDIDATE`, the exact envelope SHA and canonical runtime identity
SHA for comparison against the independently owned Day 10 release.
This is structural matching only, not independent attestation of the runtime,
not a measured 99.9% claim, and not pilot approval. If candidate identity changes
during the window, preserve separate aggregates and obtain new reviewed evidence.


### Reconcile expected scheduled occurrences (required for candidate-bound evidence)

An existing scheduled-ledger diagnostic only describes recorded rows. It
cannot detect an occurrence that never produced a ledger row. For the
candidate-bound SLI report, use schema version 2 of the count object, retaining
all existing fields and adding `scheduled_inventory` with exactly:

- `deadline_ms`: positive integer map for `run_admission` and
  `reminder_enqueue`, matching `scheduled_deadlines_ms` in the reviewed
  definition. These are durable admission/enqueue deadlines, not reminder
  delivery or work completion targets.
- `observed_through`: a timezone-aware capture cutoff at or after the due
  window end, no later than source verification. Capture through the last
  eligible deadline when possible; unobserved right-censored occurrences stay
  unknown.
- `expected`: the independently derived, reviewed occurrence inventory
  from the approved immutable automation revisions and pause history, one
  opaque SHA-256 occurrence key per due event in the half-open UTC due window.
  Each row has exactly `occurrence_sha256`, `kind`, `due_at`,
  `exclusion` (null or documented exclusion reason) and
  `exclusion_evidence_sha256` (null or actual reviewed receipt digest).
- `observed`: independent source observations using the same opaque keys.
  Each row has exactly `occurrence_sha256`, `outcome` (`admitted`
  for run admission, `enqueued` for reminder enqueue, or `failed` /
  `unknown`) and `observed_at`. No duplicate or unknown key is accepted.

Missing eligible observations whose deadlines passed count bad when
collection is complete; if collection gaps exist or the deadline is still
right-censored they remain unknown. Late observations count bad. Exclude
approved pauses only with a receipt and no observed firing. Declared
`scheduled_timeliness` counts must exactly match the reconciliation;
`total_observed` in this schema means total accounted expected occurrences
(including verified misses and exclusions). Incident and missing interval
counts remain independently reviewed, not inferred from occurrence counts.
The source receipt hashes the entire input including the inventory and must
postdate its observation cutoff. Its report retains counts and deadlines only,
not individual keys. A legacy count-only input remains available for
unverified/report-only analysis but cannot bind a frozen candidate. No
scheduler or telemetry is operated by this validation; the independent
reviewer must authenticate both inventories and absence/coverage claims.
