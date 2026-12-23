# PA-10 controlled-staging release freeze

Controlled staging must start from one exact reviewed non-production release. Do not use `docs/cohort-rollout.template.json` for this step: that template is production-specific.

The dedicated contract is:

- `docs/pa10-staging-rollout.template.json` — narrow PA-10 staging capability/rollback declaration;
- `python -m scripts.staging_release_freeze prepare` — binds the intended source SHA, runtime build digest, schema, model, Temporal queue, build/image reference, deployment reference, rollout hash, provider-policy hash and synthetic-account reference before deployment;
- `scripts/staging_release_freeze.py verify` — authenticates to the deployed staging API and proves `/api/v1/runtime-manifest/v3` and its healthy worker inventory exactly match the prepared candidate.

## Why two phases

A hand-written note saying “deploy main to staging” is not release identity. The prepare artifact is immutable input to deployment; verify proves the running API really exposes the exact SHA/environment/capabilities/providers/cohort expected by that prepared artifact.

The verifier rejects:

- any runtime-manifest schema other than the current v3 shape, including unknown identity or capability fields;
- a build digest, schema, model provider/model ID or Temporal task queue different from the prepared identity;
- a runtime or worker-inventory digest that does not match its observed fields, an empty or blocked worker fleet, or worker identity drift;
- production environments;
- non-HTTPS or credential-bearing API origins;
- a source revision different from the frozen candidate;
- capability drift;
- action-provider drift;
- cohort-control drift;
- a provider-policy plan for another release;
- missing PA-10 capabilities;
- unrelated high-authority capabilities such as browser automation, code execution, transaction adapters, social publishing or Agent action proposals.

## Prepare before deployment

Copy the PA-10 staging rollout template to a reviewed secure release location and replace every placeholder/reference. Use the reviewed provider-policy plan for the same `release_id`. Obtain the expected runtime build digest, exact model ID and Temporal task queue from the approved candidate's build/release evidence. The runtime build digest is a lowercase SHA-256 fingerprint; the separate build/image reference remains a human-auditable immutable reference and does not replace that fingerprint.

The current prepared-state contract requires `deepseek` and schema `0073_worker_runtime_identity`. The schema value is fixed by the verifier, not a CLI override. Preparing a receipt does not migrate a database or authorize an API/worker deployment, provider call or paid resource.

```bash
export SHUDDHO_STAGING_ALLOW_RELEASE_FREEZE=true
export SHUDDHO_STAGING_SYNTHETIC_ACCOUNT=true

uv run --locked --extra coworker python -m scripts.staging_release_freeze prepare \
  --rollout /secure/release/pa10-staging-rollout.json \
  --provider-policy-plan /secure/release/provider-policy-plan.json \
  --expected-source-revision "<40-char candidate SHA>" \
  --expected-build-digest "<reviewed lowercase runtime-build SHA-256>" \
  --expected-model-provider deepseek \
  --expected-model-id "<approved exact model ID>" \
  --expected-task-queue "<approved exact Temporal task queue>" \
  --build-reference "<immutable image/build reference>" \
  --deployment-reference "<approved staging change/deployment reference>" \
  --synthetic-account-reference "<approved synthetic account/cohort reference>" \
  --state /secure/release/pa10-staging-freeze-state.json
```

Do not put tokens, OAuth secrets, provider credentials or raw account identifiers in these references.

## Deploy exactly the prepared candidate

After the separately required operator authorization and original-state backup/restore prerequisites, deploy the exact source/build and reviewed staging configuration to the API and persistent workers. The runtime identities must agree on source revision, build digest, schema, model provider/model ID and task queue. The rollout template intentionally enables only the capabilities required for the full PA-10 controlled-staging program and keeps unrelated high-authority capabilities off.

For the same release identity, Google and Microsoft provider availability is required because the implemented PA-10 provider matrix includes both families. If provider credentials/admin setup are not available, record that as an external blocker rather than weakening the freeze contract.

## Verify the running staging release

Use one authorized synthetic staging identity:

```bash
export SHUDDHO_STAGING_API_BASE_URL="https://<staging-api-origin>"
export SHUDDHO_STAGING_TOKEN_A="<synthetic staging access token>"

uv run --locked --extra coworker python -m scripts.staging_release_freeze verify \
  --state /secure/release/pa10-staging-freeze-state.json \
  --output /secure/release/pa10-staging-release-freeze.json
```

Choose a fresh output filename for each verification. The verifier rejects an
occupied destination before making an authenticated request. The final write
still creates the receipt exclusively so a concurrent write is preserved.

A successful artifact has `status="frozen"` and binds:

- release ID;
- exact source SHA;
- runtime build digest and database schema revision;
- exact model provider/model ID and Temporal task queue;
- canonical runtime identity and matching healthy worker-inventory digests;
- non-production environment;
- immutable build/image reference;
- deployment reference;
- reviewed rollout SHA-256;
- reviewed provider-policy SHA-256;
- exact runtime capability set;
- exact action-provider set;
- cohort controls;
- canonical runtime-manifest SHA-256;
- reviewed-skills SHA-256;
- prepare and verify timestamps.

All subsequent PA-10 scenario evidence should reference the same release identity. A meaningful code/config/provider-policy change invalidates the freeze and requires a fresh prepare/deploy/verify cycle.

## Runtime-manifest v3 identity and compatibility

The PA-10 **rollout/freeze-evidence schema remains v1**. Its current verifier
uses the authenticated **`/api/v1/runtime-manifest/v3`** endpoint and requires
**runtime schema v3**, `0073_worker_runtime_identity`, a `reviewed_skills`
object, exact API identity fields and a nonempty matching healthy worker
inventory. A legacy v1/v2 runtime response or prepared state lacking the
required build/model/queue fields cannot qualify this release; prepare new
evidence for the reviewed candidate instead of relabeling an old receipt.

The reviewed rollout and workers retain exactly 43 capability flags. The API
additionally reports the derived `grounded_conversation_replies` indicator,
which must equal `conversation_replies`; it is not a new permission. Unknown
capability keys or a changed derived value fail closed. The bounded PA-10
rollout still requires unrelated features such as `conversations`, `projects`,
`fly_github`, `conversation_replies`, `agent_browser_read` and
`reviewed_research` disabled. This documentation correction changes no flags,
provider authority, runtime behavior or release decision.

For local source verification, inspect `prepare --help` and `verify --help`
through the module invocation above and run
`tests/test_staging_release_freeze.py` with the locked Coworker dependencies.
Its current cases reject legacy v2 responses, build/schema/model/queue drift,
missing or mismatched workers, and altered capability fields. Synthetic
tests are not an authenticated hosted freeze or a pilot GO.

The v3 verifier additionally requires the full registry projection returned
by the authenticated API: exactly the reviewed research skill record, with
explicit null publication/review/source/workflow/generation fields for an
unselected skill, or a selected publication version, SHA-256 review and
publication references, full source revision, supported workflow version and
positive integer selection generation. Matching self-reported API and worker
digests cannot make a missing, partial, unknown or malformed registry record
qualify. An inactive but selected historical publication remains observable;
the PA-10 rollout's reviewed-research capability stays disabled. This is a
typed readback check, not authentication of a live registry review.
