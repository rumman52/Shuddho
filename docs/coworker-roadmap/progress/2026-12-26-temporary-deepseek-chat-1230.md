# Temporary DeepSeek chat — PR #1230

- **Objective:** Connect the existing Rukh frontend's temporary text chat directly to the server-side DeepSeek function while the database is unavailable. Preserve the existing backend, database, saved-chat access checks, and CI.
- **Work branch / PR:** `fix/temporary-deepseek-chat-20261226`; [PR #1230](https://github.com/rumman52/Shuddho/pull/1230).
- **Source inspected:** PR head `18042c4e1350d53204e56a9a181c0ee880191c21`, based on main `7e73a1fa7967156a67c3a6c19137128a49a95eda`. Continue the existing PR; do not create a second chat implementation.
- **Existing interfaces:** `POST /api/chat`, the temporary React chat page, BotID Basic verification, and the server-only `DEEPSEEK_API_KEY`. Only recent plain-text turns from the current page are sent. There are no database writes, tools, workers, or automated actions.
- **Changes in this follow-up:** Add `functions["api/chat.mjs"]` with `maxDuration: 60` and `supportsCancellation: true` to both `vercel.json` and `apps/web-editor/vercel.json`. This covers deployments rooted at the repository or web-editor app. No API signature or schema changes.
- **Reason:** The handler has a 45-second provider deadline and forwards the request's abort signal. Vercel requires explicit cancellation support before a browser disconnect signals the function; a 60-second function limit leaves room for verification and response handling. Cancellation does not establish that a provider has stopped work already accepted.
- **Acceptance:** Explicit sends and follow-ups return text; invalid, cross-origin, bot, oversized, or unconfigured requests never dispatch to DeepSeek; errors preserve the draft without automatic retry; New chat clears page memory and ignores stale responses.
- **Secrets and scope:** Keep the DeepSeek key in the intended Vercel environment as a server-side secret, never with a public prefix or in source, browser assets, logs, or this note. Existing Render configuration and credentials remain unchanged. No backend, database, CI, automation, or new infrastructure changes.
- **Activation and rollback:** The temporary entry is compiled only when the Vercel build has the server-side key. Installing a key requires rebuilding the intended source. Removing the key and rebuilding restores the previous default entry. Preserve existing deployment protection.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete for this follow-up | Both supported Vercel roots configure the existing chat function's duration and cancellation. |
| Repository-verified | Focused local checks passed | 11 UI/API tests passed, 0 failed, 0 skipped; TypeScript, Vite production build, and rollout manifest generation passed. |
| Browser-verified | Locally unavailable | `/usr/bin/chromium` exists as a launcher, but its `/usr/lib/chromium/chromium` executable is missing. The browser test stopped before application assertions. |
| Staging-verified | Pending | Frontend deployment and secure environment configuration are in progress; no live DeepSeek or BotID success is claimed. |
| Production-qualified | Not assessed | This note does not qualify the database-backed application or wider project. |
| Activated | Not confirmed | Await the intended deployment and real browser verification. |

Commands completed successfully:

```bash
node apps/web-editor/test/run-tests.mjs TemporaryChat temporary-chat-api
npm run build:web-editor
```

The build reported unavailable account access because local public authentication settings were absent. The temporary chat tests use simulated provider responses and BotID verification; they are not live-provider evidence. Existing required CI remains unchanged; exact-head CI and deployment identities belong in the PR update.

**Residual limits:** Chats are held in page memory and cleared on refresh or departure. Burst counters apply within each warm function instance and do not enforce an account-wide spending cap. A canceled or timed-out request can still have reached the provider.

**Next action:** Finish the frontend's existing-project repository connection and branch-scoped secret configuration, deploy this PR's exact commit, then verify a real browser send, follow-up, and reset. Record the resulting deployment URL, commit, and observed outcome without disclosing credentials.
