# Rukh AI integration runbook

Use the combined React application in `apps/web-editor`. Its Vite dev server and Vercel builds forward `/backend/<path>` to FastAPI as `/<path>`. The optional Node gateway remains available by explicit configuration. The lightweight root Docker image alone lacks the Coworker dependencies.

## Current CI policy — 26 December 2026

The owner clarified that the original **`test-and-build`** entry should be
restored, with nothing extra. GitHub ruleset `27324410` and
`infra/github/main-ruleset.json` require only that existing GitHub Actions check
with the original up-to-date branch setting. No new workflow or job is added.
`coworker`, `ci-merge-gate` and the other jobs remain diagnostic; they are not
additional merge requirements. CI continues to report actual results.

The staging source guard validates the exact current `main` revision without
querying Actions runs or jobs. Continue the approved staging work without
waiting for CI. The staging workflow's own source identity, environment approval,
writer freeze, archive verification, database and access checks still apply.
CI results do not establish hosted acceptance or production qualification.

## Clean setup

Use Node 22+, uv, Python 3.11–3.14 and Docker Compose. Run from the repository root.

```bash
npm ci
uv lock --check
uv sync --frozen --group dev --group ci-runtime-imports --extra coworker
test -f .env.coworker || cp .env.coworker.example .env.coworker
test -f apps/web-editor/.env.local || cp apps/web-editor/.env.example apps/web-editor/.env.local
git check-ignore .env.coworker apps/web-editor/.env.local
```

1. In the web app's local file, set `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` to your development project's public settings. Use `/backend` for both API bases. Keep the browser override, fallback and demo modes off. With both identity values blank, only anonymous Writing is usable. Production account builds require both values.
2. Use the matching HTTPS issuer ending in `/auth/v1` in `SHUDDHO_AUTH_ISSUER` and audience `authenticated`. Use a supported asymmetric identity project and allow only the intended application return destinations in its dashboard. Configure real email, recovery and Google sign-in separately from Google connector authorization. Keep all service credentials server-side.
3. Review `.env.coworker` before startup. Remove unused example values. Compose overrides the database, storage, Temporal and service mount settings for development. It runs a migration job, API and separate worker. Use only isolated accounts. Keep provider inference disabled until the approved keys, access policy and limits are in place. Never enable inference in an unprotected public test deployment.
4. In one terminal run `docker compose -f infra/compose.coworker.yml up --build`. After migrations succeed, in another run `docker compose -f infra/compose.coworker.yml exec api python -m services.coworker.migrate --check` and then `npm run dev:web-editor`. Open http://localhost:5173. Do not start a competing API on port 8000. Use `docker compose -f infra/compose.coworker.yml down` to stop while keeping the volumes.
5. Check `/backend/health`, `/backend/health/deep` and `/backend/version` for JSON and check diagnostics. Signed-out `GET /backend/api/v1/me` should return 401. HTML means a routing error. A 404 suggests the wrong build, prefix or disabled service. Confirm a successful signed-in profile before exercising paid features.

## Account redirects and release checks

Use the same public identity project for the browser and the backend issuer **within each environment**. Set both public variables in the intended Vercel build scope and rebuild. Changing a running API cannot repair an already published Vite bundle. Use a development project on local origins. Keep ordinary previews anonymous or point them at an isolated non-production stack. Never send test identities through the production rewrite. Use the dedicated staging configuration below. The build rejects the pinned staging project or staging API in production and rejects recognizable privileged Vite settings. A syntactically valid public key still needs a real provider check.

| System | Required setting |
| --- | --- |
| Google web OAuth client | Register the callback shown by the matching Supabase project, normally `https://<project-ref>.supabase.co/auth/v1/callback`. Keep the client secret in the provider settings. |
| Supabase Auth | Confirm the Site URL for this environment and allow only reviewed frontend origins and callback paths. The browser returns to `/auth/callback` for Google, confirmation and resend, or `/reset-password` for recovery. Test the actual URLs with their `returnTo` and SDK `sb_flow_id` query fields. Preserve the separate `/oauth/google/callback` for workspace connectors. |
| Production | Use `https://rukhai.vercel.app/auth/callback` and `https://rukhai.vercel.app/reset-password` on the production project. |
| Protected staging | Use the two paths on the approved protected staging origin. Verify access survives the provider round trip. Never allow every Vercel preview. |
| Local development | For example, use `http://localhost:5173/auth/callback` and `http://localhost:5173/reset-password`. Register a different test host or port only when used. Keep the same host throughout a flow. |

Confirm admin approval **before** changing Google credentials, redirect policy, email confirmation, password or abuse controls. Verify confirmation is enforced, the server password policy matches the product and rate limits are active. New PKCE links require the initiating browser profile. Never paste a link, verifier, token or password into diagnostics. Exclude query strings and fragments from hosting logs and analytics. The client clears callback data, but cannot remove copies already captured by an upstream service.

Run these credential-free probes before signed-in checks.

```bash
node scripts/test-production-api.mjs --require-auth
node scripts/test-production-api.mjs --via-frontend --require-auth
SHUDDHO_PRODUCTION_API_URL=https://shuddho-api-staging.onrender.com node scripts/test-production-api.mjs --require-auth
```

The frontend probe compares the branded manifest with both direct and proxied revisions, then checks the public configuration flags and anonymous denial. A legacy manifest has unknown configuration. A 401 with `sign_in_required` verifies the boundary only. For the protected staging preview, compare its own manifest and proxied `/backend/version` with the approved commit, then check `/backend/api/v1/me` through that preview. Direct cross-origin clients also need an exact allowed origin for the authorization preflight. Keep the same-origin proxy as the default.

Before enabling traffic, use two approved synthetic accounts and separate browser profiles. Complete real registration, a confirmation resend, sign-in, recovery, cancellation and Google callback. Verify ownership after refresh, logout and tab changes. Check signed-in `/me`, entitlement freshness, permitted Chat modes, Coworker, Fly, document isolation and anonymous Writing. Fail closed on missing evidence. Keep approval and paid execution controls in place.

## Account provisioning

The first authenticated workspace read ensures the account exists. Until a trusted source supplies a fresh decision, enforced access is unknown. See [the routing contract](coworker-roadmap/CHAT_ACCESS_ROUTING.md) before configuring this job.

- The approved upstream billing or provisioning process authenticates the event and binds it to the correct issuer and subject. It defines account creation, trials, grace, cancellation, refund and suspension policy. No default plan is inferred by this repository.
- Only that private job may invoke `python -m services.coworker.provisioning`. Supply one UTF-8 JSON object on stdin, then EOF, at most 8192 bytes. The process boundary and restricted database role establish trust. Do not expose this command as a webhook or connect browser input to stdin. Do not pass receipts through shell arguments or logs.
- Use a dedicated role scoped to the existing private account, entitlement and audit operations. The job loads server settings, including the matching issuer, database, `SHUDDHO_ACCESS_POLICY_ENABLED`, `SHUDDHO_ENTITLEMENT_SOURCE`, `SHUDDHO_ENTITLEMENT_SOURCE_VERSION` and `SHUDDHO_ENTITLEMENT_MAX_AGE_SECONDS`. The schema must be migrated. The writer cannot create a customer account. If provisioning preceded registration, reconcile against the authority once the account exists.
- Input fields are `issuer`, `subject`, `source`, `source_version`, `tier` (FREE, PAID or UNKNOWN), `revision`, `sequence` (positive integer), `observed_at` and `expires_at` (ISO timestamps with offsets). Match the expected environment, use ordered updates per account and refresh before expiry. Freshness is limited to 300 seconds or the configured shorter bound.
- On failure, reconcile the authoritative record. A retry of a still-valid identical receipt cannot extend access. An older or conflicting update fails. Send a new ordered decision only after a fresh authoritative observation. Check `/api/v1/me` again. Never write raw membership rows manually.
- For routed chat, review conversation storage and replies, access policy, tier routing and Free admission separately. Configure approved positive Groq limits, free account verification and reserved paid capacity. Paid Chat uses DeepSeek. Credentials, quotas and gates are documented in `.env.coworker.example`. Free requests are current plain text only. Keep history and cleanup available on downgrade. Do not enable billing or grant access from a client preference.

## UI and API coverage

All paths in this table use the browser proxy and the `/api/v1` prefix except Auth and Writing. The full policy exceptions live in [CHAT_ACCESS_COVERAGE.md](coworker-roadmap/CHAT_ACCESS_COVERAGE.md). “Fixture” means synthetic identity or service data. Every hosted journey still needs staging evidence.

| Surface and component | Method and input | Handler or authority | Access and gate | Verification and status |
| --- | --- | --- | --- | --- |
| Home, account routes and policy links in WorkspaceShell and CoworkerGate | Supabase login, signup, verify, resend, OAuth, reset and logout | Managed Auth, pinned JWT verifier | Public entry, authenticated owner for private routes | Integrated #1227. Run authentication-browser and app-routes. Real mail, OAuth and published policies need operator verification. |
| CoworkerWorkspace and SettingsWorkspace | GET /me, PUT /preferences with permitted preference fields | me, preferences | Auth, cohort, fresh server plan at execution | Fixed router errors, profile validation and retry. Local two-account check and workspaceAccess tests. |
| ConversationWorkspace | POST /conversations with title and idempotency key, POST messages with client_request_key, GET messages by cursor, PATCH title with expected_updated_at, DELETE | create_conversation, append_conversation_message, list_conversation_messages, rename_conversation, delete_conversation | Conversations and owner checks | Fixture duplicate append and history pass. See client and conversationUsability tests. |
| Chat replies | POST messages/{id}/reply or reply/stream with expected_sequence and mode | reply_to_conversation_message, stream_reply_to_conversation_message | Fresh allowed mode, provider and capacity | Fixed buffering. Split UTF-8 delta, abort, replay and proxy tests. Stop receiving only stops this view. Reload the stored message before considering a deliberate new one. |
| WritingAssistant and Editor | POST /api/check with text and options, review job readback, rewrite and tone | check_canonical and existing writing handlers | Local rules available anonymously. Paid AI checked independently. | Local FastAPI Bangla check passed. Test paid failure diagnostics separately with writing_paid_access. |
| ProjectWorkspace and FilesWorkspace | POST /projects with name, POST resources with revision and resource ID, POST /documents metadata then PUT content | create_project, create_document, upload_content | Projects, ownership, work access, format and size limits | Local fixture linked a document and denied cross-account reads. |
| Editor versions and Trash | GET/POST versions, version content, POST trash or restore with revision and key | DocumentLifecycleRepository | SHUDDHO_DOCUMENT_LIFECYCLE_ENABLED and route support | Integrated #1227. Fixed timestamp equality across time zones. PostgreSQL retries and lifecycle tests. |
| Drafts and downloads | POST /tasks with TaskCreate and key, GET status/events, POST cancel, GET artifact download then authorized content | create_task, worker, download | Work, artifacts, owner, worker readiness | Fixed independent history, catalog and file recovery. Local fixture produced a parsed Bangla DOCX. Hosted bucket pending. |
| AgentWorkspace, research and memory | POST /agent-runs with AgentRunCreate, events, cancel, GET /memory and POST /memory-proposals/{id}/accept | create_agent_run, AgentRuntime, list_memory, accept_memory_proposal | Agent, search and memory permissions, source revocation and budgets | Gated. Run agent, context-memory and research tests. Live provider evidence pending. |
| Goals, automations and notifications | POST /goals, POST /automations, pause/resume/cancel, GET /notifications, PUT notification-preferences | create_goal, create_automation, list_notifications | Owner, goals, automations and optional push credentials | Gated. Verify one occurrence, pause, recovery, read status and opt-out with isolated recipients. |
| Plugins, approvals, Fly and sandbox | GET /connections, provider start/finish, DELETE connection, POST /actions, project-scoped GitHub routes | connections, action approval and GitHub services | Explicit scoped grant, actions, connector and isolation gates | Integrated supported navigation. Verify test tenants, revocation and review. Unsupported adapters stay unavailable. |
| Plan display and subscriptions | GET /me access projection | Trusted upstream job and access_policy | Unknown blocks new inference and Work | Adapter tested with normalized receipts. Approved source mapping and periodic delivery still required. |

## Repeatable tests

```bash
npm test
npm run build
uv run --frozen --extra coworker --group ci-runtime-imports pytest -q -rs
bash scripts/test-rukh-proxy.sh
```

Stop local services using 5173 and 8000 before the proxy test. It launches isolated Vite and FastAPI processes with synthetic JWT sessions and model outputs, a migrated temporary database, local file storage and a Temporal test worker. Temporal's test server must be available. The check exercises conversation replay, stream history, a project and upload, output parsing and cross-account denial. It cannot verify real model quality, email or S3.

Use `SHUDDHO_TEST_POSTGRES_URL` only with a disposable database. Run `tests/test_coworker_postgres.py`, `tests/test_chat_access_postgres.py`, `tests/test_chat_routing_postgres.py`, `tests/test_writing_roundtrip_postgres.py` and `tests/test_coworker_document_lifecycle.py`. Use `SHUDDHO_TEMPORAL_TESTS=true` for `tests/test_coworker_temporal.py`. Run the workflow's Chromium jobs for account, Writing, navigation, narrow layouts, cross-owner and worker behavior. Skips are not passes.

## Isolated staging and rollback

1. Record the PR commit, intended staging accounts, previous working builds, limits, backup and rollback operator. Use a dedicated staging deployment of the same commit on every service. Review `infra/render.staging.yaml` first. Its defaults target main and leave the Coworker mount off. Use `Dockerfile.coworker` or its locked Python extra, native rendering libraries and fonts. Validate TLS, the private bucket, queue, namespace, issuer and test-only egress.
2. Rehearse the previous revision through the final Alembic head on a disposable copy. With the approved migration role run `python -m services.coworker.migrate` once, then run it with `--check` under each runtime role. The integration includes 0074 and 0075. Verify `shuddho_coworker.cw_alembic_version`. Do not stamp over missing DDL.
3. Use the Render web command `uvicorn services.api.shuddho_api.app:app --host 0.0.0.0 --port "$PORT"` and separate `python -m services.coworker.worker`. Verify worker registration, queue, heartbeats and access-policy identity. Enable the approved cohort and specific capabilities only after prerequisites pass.
4. From a clean checkout linked to a **separate staging Vercel project** with repository root as project root, use `vercel deploy --local-config vercel.staging.json` for a preview. The ordinary Vercel configs target production. Never test staging accounts through them. Use only staging public settings, same-origin default paths and an observed full Git revision from the build system. The staging guard requires Vercel preview mode and the repository-pinned Supabase staging project. The hosting or CI process must supply `VERCEL_ENV=preview` and the observed revision through `VERCEL_GIT_COMMIT_SHA`, `GITHUB_SHA` or `SHUDDHO_BUILD_REVISION`, in that precedence order. A Vite environment file cannot supply deployment identity. Public `VITE_` settings still follow normal Vite file and process precedence. The guard and `shuddho-rollout-manifest.json` use the same process identity. Do not manufacture a revision to pass it. Keep preview protection enabled and arrange authorized reviewer access before hosted acceptance.
5. Compare the frontend rollout manifest, backend version and authenticated runtime manifests including `?chat_access_policy=true` to the intended release and worker fleet. Inspect proxy status, first delta, file size and response types. Test registration through logout, account switch, Free, Paid, stale, downgrade, files, worker restart and denial with real isolated services. Keep credentials, customer text, signed URLs and receipts out of evidence. Run the reviewed chat qualification bundle and existing release gates.
6. On a mismatch or incident, close affected admission first. For Free Chat close `SHUDDHO_FREE_CHAT_ADMISSION_ENABLED` while retaining enforcement. Reconcile in-flight receipts, jobs and leases, drain mismatched workers, restore compatible builds and verify access and history. Preserve additive data and receipts. Do not downgrade 0074 or reopen legacy paid paths to free accounts.
