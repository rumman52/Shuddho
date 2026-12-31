# Staging worker, free replies and Chat / Work switching

## Task contract

- Objective and user-visible behavior — Let a signed-in user switch modes without losing text, keep execution subject to the account's Work entitlement, and protect the free provider pool when Groq rejects its credential.
- Dependency tasks and current evidence — Build on #1240, which owns UTC quota reset, free provider rotation and per-message dispatch. The staging API and its embedded worker ran revision 31676fdb1b1610cb5940bc3867d1d55c9edcbe7e with schema 0075_document_lifecycle.
- Base branch/SHA — fix/free-chat-daily-pool-e0f311d at 31676fdb1b1610cb5940bc3867d1d55c9edcbe7e.
- Work branch/PR — fix/staging-chat-work-31676fd. Record the exact head, CI and staging observations on the PR.
- Existing interfaces to reuse — Authenticated workspace profile, runtime manifest, message intent, provider lease, worker heartbeat, hosted prerequisite check and vercel.staging.json.
- Changed backend files — scripts/competition_staging_supervisor.py, services/api/shuddho_api/app.py and services/coworker/{config,repository,worker}.py.
- Changed frontend files — apps/web-editor/scripts/check-auth-config.mjs and apps/web-editor/src/coworker/{ConversationWorkspace.tsx,client.ts}.
- Changed tests and docs — Editor workspace access, auth configuration and browser tests. Python staging launcher, worker readiness and free provider pool tests. This note.
- Interfaces and compatibility — No schema or request format changes. The default topology is unchanged. The dedicated API replaces the launcher with one API process. The dedicated worker separately checks the staging environment and migration revision before polling.
- Acceptance scenarios — Preserve a Bangla draft and the Chat reply selection through repeated switches. Reject ineligible Work submissions. Recover from a failed capabilities read without resending. Reject mismatched worker policy, schema, source, queue and stale heartbeats. Reject account-only preview builds.
- Reproduction — A free account could not select Work. A failed workspace capabilities read had no Work retry. Synthetic signed-in requests to the pilot reached Gemini and OpenRouter successfully, then Groq returned HTTP 401. A provider cooldown alone allowed recurring failures.
- Failure behavior — On the named staging-free API only, check the verified Groq account with one non-generating catalog GET per boot. A 401 or 403 excludes it for that boot only. No prompt, response body, redirects, paid fallback or automatic replay. A timeout or rate limit is inconclusive. Renew the server credential privately and redeploy to recheck.
- Secrets and scope — Preserve server-only credentials, cohort, access policy, single provider slot and rate limits. No changes to entitlements, billing methods, production project settings, stored messages, quota counters, CI or migrations.
- Default-off gate and rollback — Dedicated staging requires SHUDDHO_STAGING_DEDICATED_WORKER=true and SHUDDHO_COMPETITION_COLOCATED_WORKER=false on both named services. Match revision, task queue, cohort, issuer, model and policy. Confirm the old consumer has drained before activating the other. To roll back, drain and suspend the separate worker, reverse those switches on the API and redeploy the last healthy embedded revision. Check /health/worker and the registry before admitting work.
- External prerequisites — Render billing clearance, an active Groq credential, and a Vercel preview with public staging identity and same-origin staging rewrite. Keep the preview-only routing config out of main.
- Out of scope — Production promotion, broadening the pilot, changing paid access and executing paid tasks.

## Completion evidence

- Implemented — Code and test tree bdfe03dd90f3a26bf9f3965200678c27221d52a3 before this note.
- Repository-verified — 550 editor tests, the staging Vite build, 127 API and repository tests, and 20 staging launcher tests passed locally. The browser switch case passed at 360, 768 and 1280 pixels. See the PR for the full browser and temporary PostgreSQL runs.
- Staging-verified — Record the deployed version, worker type, health and separate provider outcomes on the PR. A green embedded health check cannot establish a dedicated worker is running.
- Production-qualified — Outside this staging change.
- Activated — Dedicated cutover remains gated on billing, matching configuration and a verified heartbeat. A provider catalog response alone does not establish a successful reply.
- Residual risks — Deploying the latest main instead of the reviewed staging revision would omit the pending pilot fixes. The staging API may sleep independently of the dedicated worker.
