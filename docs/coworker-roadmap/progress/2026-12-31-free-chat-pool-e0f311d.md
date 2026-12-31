# Free Chat daily limits and verified provider pool

- Objective and user-visible behavior — Reset daily allowances at 00:00 UTC, tell users when to retry, and let an authenticated Free Chat session use any of the three verified free routes. Show a connecting state while the free service wakes up.
- Dependency tasks and current evidence — Reuse the shared quota ledger, reply claim and staging-free access policy from main.
- Base branch/SHA — main at e0f311d349931d1f93d9f141cdc2a9ed2c08e606.
- Work branch/PR — fix/free-chat-daily-pool-e0f311d. Record the commit and rollout evidence on its PR.
- Existing interfaces to reuse — ProviderQuotaWindow, ProviderLease, ProviderRouteHealth, typed 429s, workspace profile and stream client.
- Changed backend files — services/coworker/{config,conversation_groq,conversation_providers,conversation_replies,provider_capacity}.py and scripts/competition_staging_supervisor.py.
- Changed frontend files — apps/web-editor/src/coworker/{ConversationWorkspace.tsx,CoworkerWorkspace.tsx,client.ts,client.test.ts,workspaceAccess.tsx,workspaceAccess.test.tsx}.
- Changed tests and docs — tests/{test_chat_access_policy,test_chat_provider_pool,test_groq_chat_adapter}.py, docs/coworker-roadmap/CHAT_ACCESS_ROUTING.md and this note.
- Interfaces and compatibility — Internal rotate_free option defaults off. No schema change, counter deletion or public API change. Keep the historical shared lane.
- Acceptance scenarios — Exercise UTC rollover for account, service and token caps. Protect adjacent minute bursts. Rotate on accepted free admissions only, skip cooling providers, deny unverified Groq and leave paid allocation untouched. Keep sends disabled during startup.
- Reproduction — With a 12-request cap, 10 yesterday and 2 today, main denied the next admission. The patched local simulation admitted 10 more before returning 429. Previously the free-only provider list excluded verified Groq.
- Failure behavior — No paid fallback or replay after dispatch. Keep reservations for unknown usage. Bound the initial staging profile, manifest and list reads at 90 seconds. Keep normal write and reply deadlines, cancellation and access rechecks.
- Secrets and scope — Server-only keys with explicit free account verification. Plain current text only. No new authority, tools, subscriptions, paid services, migrations or CI changes.
- Default-off gate and rollback — Disable SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED to remove Groq. Revert the code revision for the old startup and quota policy without rewriting counters.
- External prerequisites — A verified free-only account for each provider, a healthy API and worker, and a permitted staging cohort login.
- Out of scope — Changing daily caps, paid routing, production entitlements, work authorization or provider billing.

## Completion evidence

| Level | Status | Revision or evidence |
| --- | --- | --- |
| Implemented | Complete | Branch above, source tree before this note 94f5977fb83447bebaeb0167cd028f51ec2cc836 |
| Repository-verified | Local pass | Commands below. No hosted CI result inferred. |
| Staging-verified | Pending release | Check the deployed SHA and worker, then inspect synthetic free receipts. |
| Production-qualified | Outside scope | The public pilot uses the existing staging service. |
| Activated | Pending release | Verify the live alias and all three provider responses after rollout. |

- Local Python — 184 passed with a disposable PostgreSQL instance using python -m pytest tests/test_chat*.py tests/test_groq_chat_adapter.py tests/test_competition_staging_supervisor.py -q. Another 114 passed in tests/test_api_app.py, tests/test_frontend_backend_only.py and tests/test_suggestion_validation.py.
- Local frontend — npm run test --workspace @shuddho/web-editor passed 549 tests. npm run build --workspace @shuddho/web-editor passed. The authentication browser suite passed 21/21 on a complete rerun after one cross-tab sign-out timeout. A separate simulated 70-second wake-up passed with no extra requests.
- Review findings — Preserve the previous minute at UTC rollover. No shared daily budget increase. Keep replay protection and eligibility checks before dispatch.
- Residual risks — Free provider limits may differ from application limits. A cold start longer than 90 seconds can still require a refresh.
- Pilot follow-up — A synthetic Groq streamed turn failed without an upstream status. Request a complete JSON reply for the free-only pilot and preserve the browser event contract. Test success, authorization rejection and throttling. Only a bounded failure category or HTTP status may reach logs.
- Next action — Record the exact PR head, available checks and observed deployment evidence on the PR.
