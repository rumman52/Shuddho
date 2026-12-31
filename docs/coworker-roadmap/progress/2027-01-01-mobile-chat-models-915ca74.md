# Mobile Chat and shared free model allowance

## Task contract

- Objective and user-visible behavior — Select Chat or Work on a phone even when the API is waking up. Preserve drafts and let an authorized user choose a free model with a single visible allowance.
- Dependency tasks and current evidence — #1240 implemented UTC windows and free rotation. #1241 separated Work drafting from execution. The public alias still served e0f311d at diagnosis. Its existing pilot uses a direct API for conversations.
- Base branch/SHA — main at 915ca74ced36618b4b7d414e81d9c567ee64c9f2.
- Work branch/PR — fix/mobile-chat-models-915ca74. See the linked pull request for its final revision and check runs.
- Existing interfaces to reuse — Workspace access, reply intent, authenticated profile, streaming and ordinary reply claims, free admission windows and route health.
- Backend files — services/coworker/{api,conversation_providers,conversation_replies,conversation_schemas,provider_capacity}.py.
- Frontend files — apps/web-editor/src/coworker/{ConversationWorkspace.tsx,CoworkerWorkspace.tsx,client.ts,conversation-enhancements.css,workspaceAccess.tsx,workspaceAccess.test.tsx} and apps/web-editor/test/authentication-browser.test.mjs.
- Tests and documentation — tests/test_chat_provider_pool.py, docs/coworker-roadmap/CHAT_ACCESS_ROUTING.md and this task note.
- Interface and compatibility — Optional free_model on both reply endpoints, optional free_chat on /me. Existing clients keep automatic routing. No migrations.
- Acceptance scenarios — Tap between modes on narrow screens, retain a Bangla draft, keep Work execution gated and block sends when the API is down. Pin the selected model before sending, share counts across choices and enforce the service cap across accounts.
- Reproduction — With startup requests returning 503, both mode buttons failed the touch test. The first picker tests found no selector, profile status or reply argument.
- Expected failures — Reject unverified, cooling and paid routes. Prevent redispatch after a saved answer. Exclude free credentials rejected with HTTP 401 for this process lifetime. Keep the request charge and settle only unambiguous token usage.
- Tests and CI — Run the editor suite, Chromium authentication scenarios, frontend builds, provider pool, routing, access, conversation and PostgreSQL tests. Require repository checks before merge.
- Secrets and authority — Existing server credentials and account identity only. Work stays subject to its own grant. No user-supplied adapter, paid fallback or new egress destination.
- Budget and cancellation — Retain existing deadlines and leases. Unknown usage retains the reserved tokens. Aborted or superseded reads cannot update another account.
- Gate and rollback — Only an allowed free mode with the new profile exposes the picker. Restore the previous deployment to roll back. Keep the quota ledger intact.
- External prerequisites — Verified free provider settings and a matching pilot API. A dedicated worker needs the account suspension resolved before any cutover.
- Out of scope — Billing changes, key rotation, changing the identity project, paid access and a second worker polling alongside the first.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Source and regression tests on this branch |
| Repository-verified | Local checks | Touch tests at 320, 360 and 390 pixels, tablet and desktop cases, offline startup, synthetic provider transports and disposable PostgreSQL |
| Staging-verified | Pending release | Record live API revision and worker observations on the pull request |
| Production-qualified | Pending release | Verify the actual public alias and bundle after deployment |
| Activated | Pending release | A passing build alone does not confirm activation |

- Counts, revision and CI links — Record on the pull request after the commit exists.
- Review findings — The workspace uses the existing live pilot. A healthy legacy gateway cannot verify its Chat API. The worker heartbeat alone cannot prove job execution.
- Residual risks — Free quota and upstream availability vary. A suspended dedicated worker cannot be validated through the embedded worker.
- Next action — Check the merged API and client together, preserve the pilot identity and verify the user-facing origin.
