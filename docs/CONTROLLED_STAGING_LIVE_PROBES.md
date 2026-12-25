# Controlled Staging Live Probes

This phase turns the production release checklist into executable, non-destructive staging evidence.

## Command

Run from the deployed staging environment with backend-only credentials available to the process:

```bash
uv run --extra coworker python scripts/staging_live_probe.py \
  --output /secure/path/staging-live.json \
  --base-evidence /secure/path/staging-evidence.json \
  --live-model
```

The probe never enables a feature flag and does not use user content.

## What is verified automatically

- managed identity JWKS endpoint is reachable and exposes supported asymmetric signing keys;
- PostgreSQL is reachable in a repeatable-read, read-only TLS transaction, the active schema is `shuddho_coworker`, and the schema-qualified Alembic table contains exactly the source's frozen migration head;
- private S3-compatible object storage can complete an isolated authenticated write/read/delete round trip, and unsigned anonymous object-read plus bucket-list attempts are denied;
- the configured Temporal namespace is reachable over TLS and the expected Shuddho task queue has at least one workflow poller and one activity poller;
- when `--live-model` is supplied, the checked-in planner evaluation runs against live DeepSeek and must score 100%.

The output contains only statuses and concise evidence text. It must never include credentials, raw JWTs, database URLs, object keys, provider response bodies, model reasoning, or user data.

## Read-only exact-release database qualification

The database connectivity probe must not credit an earlier or unknown migration
revision (for example, `0070_pin_worker_guard_search_path`) as qualified.
For the database gate alone, run the following **only after the operator approves
the actual staging project, runtime-role credentials and reviewed candidate**:

```bash
SHUDDHO_COWORKER_ENV=staging \
SHUDDHO_STAGING_ALLOW_DATABASE_PROBE=true \
SHUDDHO_SOURCE_REVISION=<reviewed-candidate-sha> \
uv run --extra coworker python scripts/staging_live_probe.py \
  --database-only --rollout /secure/path/day10-rollout.json \
  --base-evidence /secure/path/staging-evidence.json \
  --output /secure/path/new-staging-database-evidence.json
```

This uses only the approved Supabase staging runtime-role session-pooler URL
with verify-full TLS and the pinned root certificate. It checks database name,
authenticated role, server TLS, read-only transaction, and exact single Alembic
head against the source migration graph and frozen schema contract. The new
0600 receipt binds the fresh attempt to the exact reviewed rollout bytes and
candidate source SHA, retains a failed result as failed, and never overwrites
an old file. No identity, model, object storage or Temporal connectivity calls
or credentials are needed for this mode. It does not migrate the DB, prove
the deployed API/worker actually uses this database, or authorize a release;
independent deployed-runtime and operator verification remain required.

## Fail-closed composite gates

A connectivity probe is not enough to satisfy every production gate. The following results intentionally remain `partial` until a higher-level staging exercise is recorded:

- **identity**: JWKS connectivity does not prove owner isolation;
- **storage**: authenticated object storage round trip plus denied anonymous read/list proves the bucket/object path is not public, but does not prove API authorization for owner-scoped signed downloads;
- **temporal**: namespace connectivity plus active workflow/activity pollers proves the worker is attached to the reviewed queue, but does not prove worker restart/replay or duplicate suppression.

The existing `scripts/staging_gate.py` accepts only `status: passed` with a non-empty evidence reference, so these partial checks cannot accidentally produce a production GO.

## Remaining controlled-staging exercises

After the live probe succeeds, complete and record:

1. two-account owner-isolation checks across workspace, source, task, artifact, memory and action boundaries;
2. API upload and owner-scoped signed-download verification;
3. worker replacement during an active legacy task and AgentWorkflow v2 parallel run;
4. backup and restore drill against isolated staging data;
5. retention/deletion exercise covering source cleanup, task/account erasure and orphan object cleanup;
6. v2 parallel fan-in/no-duplicate validation and flag rollback to v1;
7. live Tavily evidence checks if research will be enabled;
8. live Google approval/execution/receipt checks if Google actions will be enabled;
9. live Microsoft Graph approval/execution/receipt checks if Microsoft actions will be enabled;
10. live [Agent action-selection verification](CONTROLLED_STAGING_ACTION_SELECTION.md) if bounded planner selection of attached action drafts will be enabled.

Only after the requested evidence records are updated to `passed` should `scripts/staging_gate.py` return `GO`. Microsoft uses its own `--require-microsoft-actions` gate so Google evidence cannot implicitly authorize Microsoft rollout.


The action-selection exercise is intentionally separate from provider execution tests. It never approves or sends an action; it verifies the live Agent/planner boundary, unselected-draft release behavior, and explicit approval pause. Use `--require-action-selection` with `scripts/staging_gate.py` only after that evidence is recorded as passed.
