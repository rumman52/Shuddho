# Controlled Staging Retention and Deletion Exercise

This gate verifies real Coworker deletion operations using a dedicated synthetic staging account.

It covers task erasure, full account erasure, referenced-object protection and inventory-based orphan cleanup.

## Safety model

The retention service is intentionally **not** exposed as a public API route in this increment. It is an administrative backend capability used by controlled operations.

Account erasure is rejected while owned tasks, Agent runs or external actions are active.

Database records are erased transactionally first. Physical object deletion follows. If object deletion fails, the object becomes unreferenced and is recoverable through the orphan-cleanup inventory process.

Orphan cleanup:
- compares storage inventory against durable DocumentVersion, Artifact and export-checkpoint references;
- is dry-run first;
- ignores objects newer than the minimum age;
- never deletes referenced objects.

## Phase 1 — prepare

Set only after separate operator approval of the dedicated synthetic staging account and scoped deletion exercise:

```bash
SHUDDHO_STAGING_ALLOW_DELETION_EXERCISE=true
SHUDDHO_STAGING_SYNTHETIC_ACCOUNT=true
```

Then run:

```bash
uv run --extra coworker python scripts/staging_retention_deletion.py prepare \
  --state /secure/path/new-retention-state.json \
  --rollout /secure/path/day10-rollout.json
```

For exact-release qualification, configure the independently reviewed full
candidate source SHA (for example, `SHUDDHO_SOURCE_REVISION`) before preparation. Both preparation and verification
require the approved staging Supabase identity, runtime-role DB session-pooler
URL with verified TLS, and exact private staging S3 endpoint/bucket/region.
The state file is written privately and never overwritten. Retain the returned
state SHA-256 separately and independently review the synthetic owner/fixture
before authorizing the verification invocation.

This creates a new synthetic Coworker account, one uploaded source, one completed synthetic task/output artifact, and one deliberately unreferenced object.

No customer account or customer content is used.

## Phase 2 — wait for the orphan safety window

The default minimum orphan age is one hour. This prevents a just-written object from being deleted merely because its database transaction has not committed yet.

Do not reduce the production cleanup age below the documented operational safety window.

## Phase 3 — verify

```bash
uv run --extra coworker python scripts/staging_retention_deletion.py verify \
  --state /secure/path/new-retention-state.json \
  --state-sha256 <independently-reviewed-preparation-digest> \
  --rollout /secure/path/day10-rollout.json \
  --base-evidence /secure/path/staging-evidence.json \
  --output /secure/path/staging-evidence.deletion.json
```

Verification refuses to operate if the state digest, canonical synthetic
subject-derived owner, resource IDs, exact object paths, original rollout/source
or the prepared inventory do not match. The runtime-role destination, one-hour
minimum orphan age for release evidence, approved state hash and private output
destination are checked before administrative erasure, including the actual aged-orphan inventory. Task/account erasure transactions recheck the reviewed object sets and prohibit connected provider authority for this scoped synthetic exercise. Existing historical
invocations without a rollout may produce legacy summaries only; the state
digest and synthetic staging guards are still mandatory. Never retrofit an old
state into a new release-bound receipt.

Verification passes only when:

- the synthetic standalone task is erased from the database;
- its output artifact is physically removed;
- dry-run inventory detects the aged orphan;
- the still-referenced source object is **not** classified as orphaned;
- real orphan cleanup rechecks the exact reviewed single-object candidate set and deletes only that synthetic orphan;
- full synthetic-account erasure removes account/workspace/documents/tasks and related Coworker records;
- the remaining owned source object is physically removed;
- no physical deletion reports failure, and direct typed not-found plus complete inventory readback confirm absence (permission errors are not deletion proof).

Only then is the `deletion` staging gate promoted to `passed`. The release mode records the actual prepared-state digest, reviewed release/source/rollout, and exercise start/verification chronology in a new private immutable file. This is evidence of the dedicated synthetic fixture only, not permission to delete user data or activate production.

## Operational boundary

This increment provides the deletion mechanism and staging proof. Product/legal retention periods still need an approved policy describing when automated task/account erasure is initiated and which minimal security/audit records, if any, may be retained independently.
