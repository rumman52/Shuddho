# Pause background conversation reads

## Task contract

- A hidden tab should stop its periodic history, activity and conversation list requests. A returning user should see current results without submitting a message again.
- Base `main` at `3a63d5691bc115b2b1dada55b307f6a4ca6a5099`. Branch `perf/chat-visibility-20261230`.
- Keep the selected conversation effect and refresh ordering in `apps/web-editor/src/coworker/ConversationWorkspace.tsx`. Keep one initial list lookup for discovery and the five-second cadence for visible Chat.
- Use the existing React fixture in `apps/web-editor/src/coworker/conversationUsability.test.tsx`. Register the editor tests before executing them in `apps/web-editor/test/run-tests.mjs` so other modules cannot import a temporary Chat window.
- A refresh that started before the page became hidden may finish. Coalesce repeated returns during that read. Use the existing abort signal on teardown. Leave streaming, retries, grants, timeouts and all user actions unchanged.
- No new API, settings, credentials, permissions, provider requests, migrations or external services. Revert this change and rebuild the editor to restore previous polling. No separate activation switch.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Two initial visibility states, a pending read, rapid switches, stream continuity and cleanup |
| Local verification | Passed | Node 22 and Node 24 each passed 544 editor tests with zero failures or skips. TypeScript and local Vite build passed. |
| Repository CI | Pending | See PR checks for the exact revision |
| Staging verification | Pending | Confirm request counts after loading a preview with account access |
| Production qualification | Pending | No hosted cutover |
| Activated | No | Review required |

- The three new tests failed against the original polling effect. The updated tests simulate 20 minutes hidden with no extra reads, followed by one refresh on return and another after five seconds.
- The original runner could load App while the Chat fixture had replaced the browser window. Reproduced with `node test/run-tests.mjs conversationUsability.test App.test.tsx` in `apps/web-editor`. All 80 tests in that combination passed after registration was separated from execution.
- Repeat with `npm run test --workspace @shuddho/web-editor` and `npm run build --workspace @shuddho/web-editor`. The local build used no hosted authentication settings.
- Visible tabs still poll. This change does not establish service throughput, guarantee sleep or change the lifetime of submitted work. Next, review the PR checks and verify a tab switch with streaming in the preview.
