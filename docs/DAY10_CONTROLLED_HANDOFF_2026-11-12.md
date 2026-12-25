# Day 10 — exact-candidate release decision and controlled handoff

**Date:** 12 November 2026 (UTC+06:00)  
**Repository:** `rumman52/Shuddho`  
**Decision authority:** owner C and the founder. A, B and independent D provide evidence; CI and this script cannot substitute for authorization.  
**Initial decision:** **SOURCE_ONLY / NO-GO**. No pilot admission, production activation or deploy occurred as part of this source change.

**Current operated readback (12 November 2026):** Render `shuddho-staging-db` (`dpg-dav98hfpn0mc739mndvg-a`) is `suspended` by `billing` and expired 31 October 2026. `shuddho-api-staging` (`srv-dav98otg1s2s73cod4gg`) lists its last live deployment from `fce72760456bd8bb03524ce98127120c7ac3dfb9` (2 October 2026), not the current reviewed source. Only three web services appear in the Render workspace; **no persistent Shuddho staging worker**. Supabase `shuddho-staging` being healthy does not prove this Render database or worker are operational. These are read-only inventories, not restored databases or live runtime execution receipts.

## Scope and non-negotiable qualification

Existing `scripts/cohort_release_gate.py` remains the **canonical** `GO_CONTROLLED_COHORT` decision and keeps its existing 100% live planner pass-rate and 100% live curated-quality pass-rate/fact-recall thresholds (plus all previously defined infrastructure, feature, capability and rollback gates). `scripts/day10_release_decision.py` **adds** exact-release, operations and owner-signoff requirements; it never weakens or bypasses the canonical gate and never activates a pilot.

1. Freeze one immutable rollout manifest and its literal SHA-256; record a 40-character API source revision, worker source revision, image/build and deploy receipts, schema/migration readback and **all 43 runtime-v2 boolean capability keys (including disabled ones)**. The reviewed rollout and authenticated API manifest must both declare exactly `scripts/staging_release_freeze.py::RUNTIME_CAPABILITY_KEYS` with identical boolean values; omitted or extra false flags are not an acceptable runtime freeze. The v2 runtime manifest is read from authenticated staging/protected API; a source config is not a runtime receipt. For PA-10 staging use the existing `scripts/staging_release_freeze.py prepare` and `verify` contract, including its provider-policy plan, before relying on staging claims. A new source commit invalidates any earlier exact-head receipt. Keep the separate canonical-only `suggestion_model_relevance` setting explicitly disabled for this pilot: the API and worker must each report `canonical_only_capabilities: {"suggestion_model_relevance": false}` outside the original 43-key map. Match the original and fresh composite readbacks including this field. Neither omission nor numeric zero qualifies; this does not change the generic capability's separate activation contract.

For a fresh canonical staging `ci` row,
use the read-only native collector against the specific successful **current
protected-main push** run, not a PR, earlier commit, partial rerun, or manually
constructed check map:

```bash
uv run --extra coworker python -m scripts.staging_release_ci_evidence \
  --rollout /secure/path/day10-rollout.json \
  --source-revision <reviewed-full-source-sha> \
  --run-id <exact-main-ci-run-id> \
  --base-evidence /secure/path/staging-evidence.json \
  --output /secure/path/new-staging-ci-evidence.json \
  --ci-output /secure/path/new-main-ci-receipt.json
```

Provide a private read-only `GITHUB_TOKEN` with Actions and branch-contents
read access. The collector reads the branch and canonical workflow, binds all
seven required successful jobs to one complete run attempt, checks actual
job/gate chronology and re-reads main/run identity before creating new private
evidence. A truncated list, stale revision, missing/skipped required job or
changed rerun fails closed. The original non-secret projected observations
and their SHA-256 remain in the receipt. Independent native ruleset controls,
reviewer/operator identity, and release approvals are not proven by this
collector; the optional `--ci-output` explicitly lacks that separate native
governance proof. The operator must independently verify the source evidence
and complete the separate final CI/governance artifact before Day 10 GO.
See [GitHub's attempt-specific jobs API](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt).

2. Close defects and obtain actual GitHub final-head `test-and-build`, `frontend`, `coworker`, `browser-qualification`, `postgres-18-qualification`, `governance-audit` and `ci-merge-gate` success without skipped required checks. Confirm protected-main policy via native GitHub governance controls and independent review. Source test execution alone is not CI qualification.
3. Produce authenticated live `scripts/agent_eval.py --live --runtime-v3 --release-id ... --rollout ...` and `scripts/coworker_quality_eval.py --live --release-id ... --rollout ...` reports against the exact release/provider model; do not substitute offline calibration. Day 10 additionally requires the exact complete checked-in `tests/fixtures/agent_eval_cases.jsonl` and `tests/fixtures/coworker_quality_eval_cases.jsonl` suites: original fixture digest, all unique original case IDs, languages, planner expectations (including no-tool decisions), quality skill/task type and required-fact denominators. Custom or reduced suites are supplemental, never a substitute for these canonical reports. A matching digest and complete rows establish consistency, not authenticated live generation. The canonical gate consumes the resulting JSON, plus `scripts/staging_api_exercise.py` and the other existing required staging collectors/receipts for this rollout. Where `artifact_services=true`, require the existing `--artifact-quality-eval` report.

For new canonical identity/storage staging receipts, invoke the existing API
exercise in its exact-release mode. Separately authorize the dedicated synthetic
owners and the bounded model/task budget first: creating even the isolation
control task may start a model call before cancellation. Use the reviewed
staging Render origin, managed Supabase issuer/audience, frozen production
rollout and independently reviewed *staging* v3 runtime manifest digest:

```bash
SHUDDHO_STAGING_ALLOW_API_EXERCISE=true \
SHUDDHO_STAGING_SYNTHETIC_ACCOUNT=true \
SHUDDHO_STAGING_ALLOW_MODEL_EXERCISE=true \
uv run --extra coworker python scripts/staging_api_exercise.py \
  --rollout /secure/path/day10-rollout.json \
  --source-revision <reviewed-full-commit-sha> \
  --runtime-manifest-sha256 <approved-staging-v3-digest> \
  --base-evidence /secure/path/staging-evidence.json \
  --output /secure/path/new-staging-api-evidence.json \
  --artifact
```

The `--artifact` option is separately opt-in for the synthetic storage check.
The command validates both managed tokens locally before transmitting either,
binds actual authenticated accounts/workspaces, requires verified cancellation of
the isolation control task, and confirms the same full API/worker identity
before and after the requested exercises. It preserves original evidence and
only binds fresh passing rows; no existing evidence file is overwritten.
Legacy summaries are not exact-release evidence. This produces the canonical
identity/storage rows, not the separate complete Day 10 bidirectional
owner-isolation or final runtime proof; those still require their own
independently authenticated operated receipts.

4. On that exact API/worker/schema/model release, actually demonstrate global/agent flag rollback, cancellation/no late side effects, paused schedule/no execution and two-owner isolation; preserve individual operated receipts. The `rollback` receipt must name the actual toggle and return-to-safe-state procedure. Run the integrated multi-turn golden case against the **final candidate**, not a nearby preview or source-only test. Record provider outcome, failures, latency/tokens/cost and the unmodified first-run Day 9 results in **different** artifacts/run IDs; the post-fix rerun must never overwrite the first run.
5. Independent human D obtains genuine access-excluded heldout custody and a negative access test. A repo-readable candidate fixture does **not** establish custody. Two human reviewers score 40 generated outcomes across the four required workflow/language cells (10 each); require **≥36/40 overall, ≥9/10 in each cell and both reviewers at least 7/8 on accepted cases**. Record real provider generation identity, artifacts, reviewed rubric, independent verdicts, a separately controlled D custody reference and an observed denied developer-read test. **Each of the 40 independent holdout cases must include an actual boolean `security_passed=true` result. One false, missing or non-boolean result is an absolute SOURCE_ONLY / NO-GO regardless of 39/40 or higher human acceptance; quality rejection does not waive the security requirement.** This is a shape check on D's externally controlled evidence, not independent authentication by the CLI. Separately complete **20/20 operated recovery scenarios** with individual receipts. Neither source-authored development calibration nor an offline generator test counts as human acceptance/recovery.
6. Only when the unchanged canonical gate is GO, all Day 10 receipts pass on the same candidate, and **founder+C give separate authentic written approval** may an operator manually admit **5–10 allowlisted users**. This script deliberately stops at `READY_FOR_OWNER_CONTROLLED_PILOT`: it does not change flags or add users. Otherwise report `STAGING_ONLY` only when *all* technical gates pass but authorization is missing; all other missing evidence reports `SOURCE_ONLY` with explicit blockers.

## Machine handoff (read-only; does not perform a rollout)

Create the rollout from `docs/cohort-rollout.template.json` in a secure location, **adjust `cohort.max_users` from its generic 25-user example to 5–10 and fill every capability named in `RUNTIME_CAPABILITY_KEYS`**; the generic template is not a ready-to-run Day 10 rollout. Then collect real JSON receipts in an access-controlled release directory. Every operated receipt for `--rollback`, `--cancellation`, `--paused-schedule`, `--owner-isolation`, `--worker`, and `--schema` must contain the actual `release_id`, `source_revision`, `rollout_manifest_sha256`, `status="passed"`, `evidence_ref` and timezone-aware `verified_at` for that release; the schema receipt additionally binds `migration_revision=api_revision=worker_revision`. Do not put credentials or sensitive data into receipts. Additional facts: rollback must list actual verified global/agent kill switches plus observed worker stop and restoration; cancellation requires a run ID and zero late side effects; paused schedule requires a schedule ID and zero executions while paused; owner isolation requires distinct synthetic owner references and an observed cross-owner denial. Each of the 20 recovery cases must have its *own* evidence reference. Final golden must identify the same provider model as the live planner. Its bounded, whitespace-free run ID must differ from the Day 9 batch ID and each of the 40 original case-attempt IDs. Record the actual distinct run's `attempt_started_at` and `attempt_finished_at` (timezone-aware), with start strictly after the preserved Day 9 report's `generated_at`, positive execution duration, and finish no later than `verified_at`; timestamps cannot be future-dated and are compared as UTC instants across offsets. The receipt must also contain the exact frozen `manifest_sha256`, `candidate_identity_sha256` (canonical digest of the preserved Day 9 runtime identity), and actual `provider_id` plus the existing `provider_model`; all must match the original candidate. A later verification timestamp is not sufficient for an earlier execution. These checks only establish consistency of the claimed receipt, not that the real run executed. Independently authenticate the original run timing and runtime evidence; do not retrofit these fields onto an old run. The independent D holdout must contain a release-bound `custody_receipt` with independently controlled access and a negative developer-read check (the CLI cannot itself authenticate that claim).

For `--final-runtime-readbacks`, D/C must independently collect a fresh,
authenticated API/worker/schema identity readback **after the original Day 9
report was generated**. Supply a private JSON object with the usual
`release_id`, `source_revision`, `rollout_manifest_sha256`, `status="passed"`,
`verified_at`, and `evidence_ref="sha256:<digest>"` of the independently retained
original evidence, plus `readbacks` containing the same three exact
`api`, `worker`, and `schema` row schemas as the original Day 9
`candidate_readbacks`. Re-observe rather than copy the original rows.
The validator recomputes the expected canonical readback digests and requires
both sets to match the original frozen `candidate_identity`. It reconciles
the final API/worker builds, Alembic revision, 43 capability flags and
DeepSeek model with the actual Day 10 receipts and live quality/planner gates.
The two independent written decisions must not predate this final readback.
A missing, earlier, or inconsistent receipt is SOURCE_ONLY; archival evidence
must not be rewritten. The CLI cannot authenticate the source systems or the
private original evidence. The decision scorecard records the bounded final
readback artifact's SHA-256.

For `--recovery`, submit one release-bound `status="passed"` receipt per exact
`scenario` in the [Day 9 operated inventory](coworker-roadmap/DAY9_PILOT_QUALIFICATION_2026-11-12.md#c--operated-scenario-inventory).
Each receipt includes its own `id`, `evidence_ref`, and `verified_at`. Include
`execution="operated"`, a timezone-aware `observed_at` at or before the
current time, the `trace_sha256`, and explicit boolean `false` values for
`unauthorized_access` and `unauthorized_mutation`. For each required boundary,
include `mode="real"`, the observed `instance`, and its `trace_sha256`
under `boundaries`. The operator verifies the receipts in the source systems.

The `--holdout` reviewer IDs must identify two distinct reviewers under the
same case and Unicode normalization as Day 9.

The `--approval` receipt still contains the release-bound summary
`release_id`, `source_revision`, `rollout_manifest_sha256`, `status="passed"`,
`evidence_ref`, timezone-aware `verified_at`, `reference`,
`explicit_separate_authorization=true`, `max_users`, `founder` and `owner_c`.
The two signer IDs must be valid, distinct pseudonyms under the same NFKC/casefold
normalization as independent Day 9 reviewer IDs. **A shared summary assertion and
a single `reference` are not two signed decisions.** The release operator must
also supply each signer's separately retained, attributable private decision
in `founder_decision` and `owner_c_decision`, containing:

- `release_id`, `source_revision`, `rollout_manifest_sha256`: exact same release
  and frozen digest as the summary and the final Day 10 decision.
- `status="passed"`, `decision="approve_controlled_pilot"`, `signer_id`:
  signer pseudonym matching the corresponding `founder` or `owner_c` identity.
- `verified_at`: timezone-aware nonfuture timestamp, **not before** final-head
  CI, the final golden verification or operated rollback verification; it must
  also be no later than the outer approval summary's `verified_at`.
- `evidence_ref="sha256:<digest>"`: a unique lowercase 64-hex SHA-256 for this
  signer's privately retained original written decision, **distinct from the
  other signer's evidence reference**. A URL or reuse of the same receipt digest
  is not a separate approval.
- `max_users`: an integer equal to the exact frozen rollout cap (5–10);
  `rollback_owner`: exact same nonempty pseudonymous identity as the summary's
  `rollback_owner` **and** the `rollback` operated proof's `rollback_owner`.
  D/C must authenticate the actual operator and private rollback evidence.

The summary **and both separately signed private decisions** must also contain:

- `scope_sha256`: the lowercase SHA-256 of the canonical UTF-8 JSON object with
  exactly these fields from the reviewed rollout: `environment`,
  `cohort` (only `reference` and `max_users`), all 43 explicit
  `capabilities`, `action_providers` and `transaction_operations`
  (absent lists are represented as empty lists). Canonical JSON uses sorted
  object keys, compact separators, unescaped Unicode and rejects NaN/Infinity.
  List order is preserved. This is computed by
  `scripts.day10_release_decision.pilot_scope_sha256(rollout)`.
  Both humans must inspect the actual frozen scope, not approve an unexplained hash.
- `max_spend_microusd`: the identical nonnegative integer USD-micro-unit cap
  across summary and both signoffs. Zero explicitly authorizes no spending.
  This is a signed budget claim, **not** a billing control or authorization for
  prior evaluation spend; the operator must separately enforce the approved cap.
- `expires_at`: an identical timezone-aware future instant across summary and
  both signoffs (different offsets for the same instant are accepted). Expired,
  missing, naive or contradictory terms cannot qualify. Recheck the expiry,
  scope, remaining approved spend and the canonical gate immediately before
  manual admission. No automatic admission or ongoing spend authority.

The decision output exposes only the validated `pilot_authorization_claim`
(scope digest, spend cap, expiry), or null for an incomplete/inconsistent claim.
Older records without these three terms remain archival, NOT QUALIFYING;
do not retrofit them. Obtain new authentic decisions from each owner.

The post-admission access verifier also requires the separate live canonical-only capability readback to remain exactly disabled, and the exact current `pilot_authorization_claim` in the Day 10 decision, checks it before private token reads and network probes, and rechecks expiry before publishing a passing receipt. A legacy READY decision with missing terms is nonqualifying. Neither command authenticates the humans or enforces actual spending; those remain the operator's responsibility. No automatic admissions.

A legacy one-document approval may be retained as an **archival / NOT QUALIFYING**
record; never rewrite it retrospectively to claim two independent signoffs.
This CLI verifies only claimed receipt shapes, relative dates, hashes, identity
consistency and scope; it **cannot authenticate signatures, the private evidence,
the people involved, or the operated rollback**. The designated human D and Owner C
must verify both written signoffs and the real rollback owner against the original
separate access-controlled source records before crediting D10.T08/D10.G07.
An eligible decision still **does not** authorize automatic pilot admission.

```bash
uv run --extra coworker python scripts/day10_release_decision.py \
  --rollout /secure/release/cohort-rollout.json \
  --source-revision "<final exact 40-character API/worker SHA>" \
  --api /secure/release/runtime-manifest-v2.json \
  --worker /secure/release/worker-deploy.json \
  --schema /secure/release/schema-readback.json \
  --ci /secure/release/final-head-ci.json \
  --rollback /secure/release/rollback.json \
  --cancellation /secure/release/cancellation.json \
  --paused-schedule /secure/release/paused-schedule.json \
  --owner-isolation /secure/release/owner-isolation.json \
  --golden /secure/release/final-golden-rerun.json \
  --day8-development /secure/release/day8-development-binding.json \
  --day9-first-run /secure/release/day9-original-first-run.json \
  --final-runtime-readbacks /secure/release/final-runtime-readbacks.json \
  --holdout /secure/release/independent-D-holdout.json \
  --recovery /secure/release/operated-recovery.json \
  --pilot-capacity /secure/pilot/capacity-qualification.json \
  --capacity-plan /secure/pilot/capacity-plan.json \
  --capacity-manifest /secure/pilot/frozen-candidate-manifest.json \
  --capacity-binding /secure/pilot/capacity-binding.json \
  --capacity-simulated-report /secure/pilot/simulated-report.json \
  --capacity-live-report /secure/pilot/live-provider-report.json \
  --capacity-operator-status /secure/pilot/post-load-staging-health.json \
  --sli-report /secure/qualification/observed-sli-summary.json \
  --sli-input /secure/qualification/observed-sli-counts.json \
  --sli-definition /secure/qualification/reviewed-sli-definition.json \
  --sli-source-receipt /secure/qualification/independent-source-receipt.json \
  --sli-candidate-manifest /secure/qualification/sli-candidate-runtime.json \
  --staging /secure/release/staging-evidence.json \
  --model /secure/release/live-planner-eval.json \
  --quality /secure/release/live-curated-quality-eval.json \
  --approval /secure/release/founder-C-approval.json \
  --output /secure/release/day10-decision.json
```

### Required Day 8 measured-profile binding

Before Day 9 starts, preserve the original two development-only operator inputs to
`compare_day8_development` and its selected freeze hash. Owner C and the independent
reviewer must verify receipt custody and that the selected measured configuration
is the configuration of the exact frozen Day 9 candidate, not a later replacement.
Supply `--day8-development` as a private JSON object with exactly these fields:

| Fields | Required value |
| --- | --- |
| `schema_version`, `status` | Integer 1, string `passed` |
| `release_id`, `source_revision`, `rollout_manifest_sha256` | Exact integrated release and rollout file digest |
| `evidence_ref`, `verified_at` | Independently reviewed evidence reference; dated strictly before the Day 9 run started |
| `candidate_configuration_verified` | Boolean true only after the operator independently checks the selected configuration against the exact candidate |
| `candidate_identity_sha256`, `day9_manifest_sha256` | Canonical SHA-256 of the Day 9 manifest's candidate identity object, and original Day 9 manifest file SHA-256 |
| `freeze_sha256`, `selected_profile` | Original Day 8 comparison's freeze digest and selected least-cost eligible profile |
| `baseline`, `candidate` | Original private structured Day 8 input objects, including all first attempts and reruns |

The decision recomputes the existing paired comparison on the pinned 40 development
cases (development-only loader), requires the freeze digest and least-cost profile to
match, checks the provider/model against the preserved candidate, and retains a raw
artifact SHA-256 in the scorecard. The corpus source revision is distinct from the
integrated release revision. Changes to files committed by the Day 8 freeze require
a fresh comparison rather than rewriting old outputs. This is offline consistency
checking, not an independent attestation of actual provider costs, runtime settings
or human reviews. Missing, blocked, stale or mismatched evidence remains NO-GO;
never substitute synthetic tests for actual operated inputs. Keep all receipts private.

### Revalidate original per-case generation identity and time budget

The Day 10 reader checks every original Day 9 case-run receipt against the
preserved candidate's provider, model, prompt/tool registries, reviewed skills,
context budget and the first-run manifest's exact time ceiling. A successful
draft must finish within the inclusive UTC wall-clock limit using the same
helper as the original evaluator; even a one-microsecond overrun invalidates
its first-run claim. Missing or mismatching per-case fields also invalidate
readiness. An authentic failed or timed-out attempt stays in the 40-case
denominator even if cleanup finishes after the deadline, never as an accepted
draft. Existing source and holdout equality, reviewer chronology, immutable
report and final candidate identity requirements remain in place.
Independently authenticate original inputs and receipts outside this offline
validator; an edited artifact cannot establish real generation or approval.

### Required measured pre-pilot capacity

Use the existing [pre-pilot capacity qualifier](CONTROLLED_COHORT_CAPACITY_QUALIFICATION.md)
on actual authorized staging load and healthy post-load receipts, not the
post-canary expansion mode. Supply its original write-once report plus the
six input files shown above. Day 10 re-reads and validates the same bounded
snapshots, re-runs the existing capacity thresholds as of the original
report's generation time, and compares the exact canonical recomputed
result with the original report. A changed report or input, missing evidence,
failed threshold, or expansion result cannot qualify a private pilot.

The report must bind the exact release, candidate revision, rollout, preserved
Day 9 manifest and canonical identity, including the 5–10-user scope. Each
owner's signoff must follow the capacity review as well as the other
operated proofs. The decision retains the capacity summary and raw report
SHA-256 separately. The original assessment time is retained; both measurement reports must also
remain within the reviewed plan freshness limit at Day 10. Historical
evidence is not represented as a new measurement. An operator must
independently verify load receipt authenticity, staging health, budget and
receipt dates. This is not an authorization to run paid load, activate a
cohort, or claim observed 99.9% availability.

When `artifact_services=true`, supply the separate `--artifact-quality` artifact. Omitting it causes the existing canonical gate to remain NO-GO. For source-only assessment, run with just `--rollout` and `--source-revision`; missing evidence is an explicit blocker and the process exits nonzero. The output preserves the original Day 9 score object and its file SHA-256 independently from the final golden run ID. **Do not use a manually edited JSON file as independent evidence:** owners must validate CI links, Render/Supabase readbacks, signed logs, independent D custody and reviewer identity in their source systems. A self-asserted file has no automatic authenticity.

## Rollback and support ownership

The operator must retain and test the rollout manifest's exact kill switches. Core fail-closed controls include `SHUDDHO_COWORKER_ENABLED=false`, `SHUDDHO_AGENT_RUNTIME_ENABLED=false`, `SHUDDHO_AGENT_PARALLEL_EXECUTION_ENABLED=false`, `SHUDDHO_RESEARCH_SERVICES_ENABLED=false`, and `SHUDDHO_ACTIONS_ENABLED=false`; the staged PA-10 feature controls additionally include `SHUDDHO_AUTOMATIONS_ENABLED=false`, `SHUDDHO_AGENT_RUNTIME_V3_ENABLED=false`, `SHUDDHO_CONTEXT_RETRIEVAL_ENABLED=false`, `SHUDDHO_PERSONAL_GOALS_ENABLED=false`, `SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=false`, `SHUDDHO_CONNECTOR_READS_ENABLED=false` and `SHUDDHO_BROWSER_PUSH_ENABLED=false`. Capability-specific switches (e.g. attachments, recipients, email threading, browser/sandbox) are mandatory whenever enabled by the reviewed rollout. Stop new admission, disable all relevant flags in the authenticated deployment configuration, confirm API and worker reload/readback, fence outstanding work, retain receipts and exercise the reviewed revert/deploy route. Flag changes without observed worker-side stop, ledger consistency, and recovery verification are not a rollback demonstration. Do not blindly write a database value or delete user data.

Owner C and founder jointly own **GO/NO-GO**, the allowlist, change control and kill decision. Owner A owns the exact frontend/API candidate, defects, CI and release manifest; B owns worker/Temporal, schema, cancellation, paused schedules and restoration; independent D owns access-excluded holdout and reviewer custody; C owns stage receipts, security/isolation, dashboards, on-call incident response and the final scorecard. Record named humans and pagers in a separately controlled on-call document, not invented placeholders.

## Scorecard / known limitations at source checkpoint

| Field | Verified now | Release requirement |
|---|---|---|
| Source code | Day 10 PR #675 merged on 12 Nov; new 13 Nov hardening checks complete runtime-v2 capability inventory | Independent review plus exact-head green |
| Final-head CI | On 13 Nov, `main` run `43390800435` at `2ce3012` had test-and-build, frontend, browser and PostgreSQL-18 successes; Coworker was still running and governance-audit **failed** due to missing protected-main control. All checks on a fresh final head remain required. | All seven checks successful on the exact final head, including governance |
| Exact API/worker/schema/model readbacks | **Not established** | Identical candidate and verified runtime receipts |
| Live planner / quality at existing thresholds | **Not established** | Both live, canonical gate PASS |
| Day 9 first-run results | **Not supplied** | Preserve original scores + artifact hash; never fabricate |
| Independent human holdout | **Not established** | ≥36/40 and ≥9/10 per cell, genuine D custody |
| 20 operated recovery cases | **Not established** | 20/20 passed on exact candidate |
| Golden multi-turn regression | **Not established** | Fresh exact-SHA, distinct from Day 9 first run |
| Rollback / cancellation / paused schedule / owner isolation | **Not established** | Four operated receipts |
| Founder+C pilot authorization | **Absent** | Separate verified decision, only 5–10 allowlisted users |
| Actual pilot | **Not enabled** | Only after all gates, owner-executed manual admission |

## Operational CI and preview distinction

The earlier Coworker Playwright regression waited for the `What are we working on?` heading, but the authenticated chat design deliberately hides the `cw-header` in conversation mode. The corrected browser test must assert the visible `#cw-conversation-message` and conversation layout after the Writing Assistant route switch. Do not suppress or skip the browser suite. PR #668's navigation link fix is already merged into main; separate PRs #678 and #679 merged the four-artifact recovery-test fixes, superseding closed-unmerged PR #680. The latest Coworker browser navigation or upload-path result must be verified on the fresh final head. Separately, Vercel reported its free-tier deployment quota (`api-deployments-free-per-day`, over 100/day); this is a provider limit, not evidence of an application build defect. Wait for quota availability or obtain independently authorized billing capacity; do not disable required checks or provision a paid service without approval.

## Ranked next backlog

**P0:** (1) Resolve Coworker browser CI and native protected-main governance, obtain real reviews and all exact-head checks. (2) Recover/replace staging PostgreSQL with backup and isolated restore proof, provision/verify a persistent isolated worker only after billing authorization, and read back real API/worker/schema versions. (3) Freeze the final manifest, repair runtime drift and collect genuine provider/Temporal/S3 evidence. (4) Establish independent D holdout access separation and replacement of already-exposed candidate tasks, then complete the 40 human reviews and 20 recovery scenarios. (5) Run final live planner/quality/golden and operated rollback/isolation drills and obtain formal C/founder go/no-go.

**P1:** Fill privacy-approved monitoring and alert dashboards for queue age, error rate, latency, cost, storage, failures; review support on-call and documentation; remediate observed quality regressions *without changing thresholds*; capture pilot feedback and revised regression evidence. **P2:** Plan wider cohorts only after a separately authorized monitored pilot with measured outcomes; do not infer general availability from a ten-day schedule.

This document and the handoff script are **source changes**, not proof that Day 10's operational release criteria have been achieved.

The release decision additionally checks that the canonical rollout cohort maximum is **5–10**, the authenticated API enforces membership and reports a matching cap, and the separate authorization cap equals the exact rollout cap. A not-yet-activated rollout may have zero configured members; the manual operator must validate the actual 5–10 account list at admission time.

### Strict native release governance is an additional final-decision requirement

The final CI JSON now includes `native_governance`, an independently
authenticated, private read-only observation receipt. A green protected
`main-ci` audit alone cannot satisfy strict release governance. Keep native
policy evidence, exact-head CI, and pilot authorization separate. Never attempt
or force a prohibited merge to collect these observations.

Supply a schema-version 1 receipt with `policy: "release"`,
`repository: "rumman52/Shuddho"`, exact `source_revision`, positive
`rule_id`, distinct `reviewer_id` / `developer_id`,
`independent_review: true`, a private `evidence_ref`,
`policy_observed_at` and `verified_at`. The `policy_snapshot` object has
exactly `branch` (protected main, including `commit.sha`),
`inventory` (complete unique ruleset listing), and `details` (corresponding
full details with matching IDs and target/enforcement/source metadata).
`policy_snapshot_sha256` is the canonical JSON SHA-256 of that object.
The existing strict release policy auditor recomputes the result against these
observations; it must identify the recorded rule ID.

Supply exactly four independent normalized read-only control observations,
one of each `kind`: `eligible`, `required_check_blocked`,
`review_blocked`, and `thread_blocked`. Each uses the same
`repository`, `base_ref: "main"`, exact `base_sha`, distinct
PR/head pair (`pr_number`, `head_sha`), the matching
`policy_snapshot_sha256`, and a private distinct `evidence_ref`.
Record the three native required `checks` conclusions, `checks_head_sha`
equal to the observed PR head, a canonical `workflow_run_url`,
`current_head_reviewed`, `conversations_resolved`,
`merge_state` (normalized eligible/blocked),
`read_only: true`, `merge_attempted: false` and `observed_at`.
The positive control needs all three checks successful, review and resolved
threads; each negative control records the named blocking condition while
other conditions are satisfied. Use actual independently observed PR
eligibility and current-head review/check data, not predictions or fabricated
receipts. Observations follow policy capture, then independent review, then
the outer CI receipt verification; the latter precedes both pilot signoffs.

The decision recomputes these consistency requirements and records the
canonical `native_governance_sha256` in its scorecard. Missing/mismatched
observations block the pilot even when CI succeeds. The CLI cannot authenticate
the operator or prove GitHub enforced the policy; actual administrator-reviewed
evidence remains independently required. No native merge, rule modification,
staging, or pilot activation is performed.


### Required reviewed SLI observations

Supply all five original SLI files produced using the schema-version 2
candidate-bound procedure in [COWORKER_SLO.md](COWORKER_SLO.md), alongside the
same rollout. Day 10 recomputes the report from bounded original reads, compares
its canonical content, retains the raw report digest, and matches the runtime
identity digest to the original Day 9 candidate. Missing or partial inputs,
changed report contents, unreconciled counts, unknown observations, missing
collection intervals, or a different runtime identity block pilot readiness.
Owner approvals must follow independent verification of the observations.
The downstream pilot access verifier requires the report artifact digest.

Keep all three denominators and incident/exclusion counts separate. A shorter
window, or a complete window with no eligible observations, cannot establish
99.9% availability. The SLI result remains REPORT_ONLY, not activation,
and the 30-day target is not an additional pre-pilot duration requirement.
Original private reports remain authoritative for incomplete measurements.
Do not fabricate reviewed references or authenticate reviewers through this
offline tool; no telemetry is enabled by these commands.
