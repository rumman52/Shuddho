# Staging worker recovery and DeepSeek authentication

## Scope

Recover attended staging runs on the existing free Render web service. Reproduce a provider HTTP 401 in both drafting and streaming Chat with in-memory transport. The existing API health route cannot establish that a worker is polling the correct queue.

- Base `main` at `5edd1642ab70f41d00e40ff7382516e89396b4be`. Branch `fix/staging-worker-deepseek-20261229`. The PR records the reviewed SHA and checks.
- Reuse server credentials, cohort, owner, quota, Temporal, storage, registry and shutdown contracts. No schema, live provider credentials, new workers or production activation in this change.
- In `services/api/shuddho_api/`, change `llm_provider.py`, `llm_deepseek.py` and `app.py`. In `services/coworker/`, change `config.py`, `conversation_replies.py`, `provider_capacity.py`, `drafting.py`, `agent_planning_model.py`, `repository.py` and `worker.py`. Limit lexicon startup allocation in `services/spell/shuddho_spell/engine.py`. Add provider recovery tests and extend the Chat regression suite.
- Trim surrounding whitespace and one copied Bearer prefix. Reject embedded whitespace, control bytes and malformed prefixes. The server alone supplies Authorization. Log response status without headers, content or exception details. Treat an explicit HTTP 401 as a final rejection with no inferred generation usage. Uncertain outcomes keep reservations. Existing historical charges stay untouched.
- Preserve owner and provider lock order for Chat. Settle once using the original owner day. Disconnected viewers, duplicate messages, abandoned attempts and prior days cannot create extra refunds.
- The optional catalog check issues one GET to the fixed DeepSeek models URL per staging boot with a four-second deadline. No redirects, request content or generation. It never gates normal API startup on provider availability.
- The opt-in worker endpoint returns a single readiness boolean with no caching. It rejects old, future, draining and mismatched heartbeats. Keep the deployment manifest and fleet checks for release qualification.

## Run and roll back

1. After CI and approval, deploy the API and worker from the same reviewed revision. Keep the existing validated staging supervisor, cohort, single-call limits and disabled consequential tools.
2. For diagnosis set `SHUDDHO_STAGING_DEEPSEEK_CHECK=true` on the staging API only. Review the status after startup and turn it off after verification. A catalog 200 alone does not prove inference.
3. For manual Writing use `SHUDDHO_ENABLE_LLM=staging_cohort` with `SHUDDHO_LLM_ON_CHECK=manual`. The colocated service requires a verified staging principal in the allowed cohort and preserves any additional paid entitlement checks. Anonymous local Bangla checks remain available. Old code reads this mode as disabled.
4. Verify `/health`, `/health/worker`, a saved Chat response, private Coworker output, a validated Writing result, private Fly proposal when configured, and one authorized review-only automation. Inspect failures and memory. No provider switch, public credential, send, purchase, repository execution or unrestricted fallback.
5. Roll back by setting both opt-ins to false, draining work and restoring the previous matching release. Never edit the migration ledger or an existing failed attempt. Free instances can sleep. Persistent operation and isolated Fly execution require separate qualification.

## Completion evidence

| Level | Evidence |
| --- | --- |
| Implemented | Provider, quota, readiness and spelling fixes. Regression tests first reproduced failed authentication handling and excess daily Chat allocation. |
| Local verification | 77 focused tests including isolated PostgreSQL, 7 Chat regressions, 14 real Temporal tests with simulated providers. See PR for subsequent verification. |
| Repository verification | Pending checks on the PR revision. |
| Staging verification | Requires deployment and authenticated synthetic output. |
| Production qualification | Out of scope. |

Reproduce with a disposable database via `SHUDDHO_TEST_POSTGRES_URL` and pytest on `tests/test_staging_provider_recovery.py`, `tests/test_conversation_replies.py`, `tests/test_deepseek_provider.py`, `tests/test_writing_paid_access.py`, `tests/test_competition_staging_supervisor.py` and `tests/test_spell_engine.py`. Set `SHUDDHO_TEMPORAL_TESTS=true` for the Temporal restart and scheduling suite. Run repository CI before release.
