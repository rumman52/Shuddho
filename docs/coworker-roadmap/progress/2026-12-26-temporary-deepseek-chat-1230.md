# Temporary DeepSeek chat — PR #1230

- **Objective:** Connect the existing Rukh frontend's temporary text chat directly to the server-side DeepSeek function while the database is unavailable. Preserve the existing backend, database, saved-chat access checks, and CI.
- **Work branch / PR:** `fix/temporary-deepseek-chat-20261226`; [PR #1230](https://github.com/rumman52/Shuddho/pull/1230).
- **Source inspected:** Initial chat head `18042c4e1350d53204e56a9a181c0ee880191c21`, based on main `7e73a1fa7967156a67c3a6c19137128a49a95eda`; this follow-up builds on `7d9c517d6629b00b3122abb738eb9caa63d691f5`. Continue the existing PR; do not create a second chat implementation.
- **Existing interfaces:** `POST /api/chat`, the temporary React chat page, BotID Basic verification, and the server-only `DEEPSEEK_API_KEY`. Only recent plain-text turns from the current page are sent. There are no database writes, tools, workers, or automated actions.
- **Changes in this follow-up:** Bound server verification to 8 seconds, the single DeepSeek attempt to 90 seconds, and the temporary chat client to 100 seconds. Set `functions["api/chat.mjs"].maxDuration` to 120 seconds in both Vercel configuration files while retaining `supportsCancellation: true`. The client settles on cancellation even while a browser challenge is waiting; its aborted signal prevents late native dispatch. Add fixed-field diagnostics separating verification, provider headers, and provider body waits. No API signature or schema changes.
- **Reason:** The original live preview request passed verification, reached DeepSeek, and returned HTTP 504 after approximately 45 seconds. The new deadline allows a longer bounded response without retrying. Reproduced tests also showed that a stalled verification could ignore cancellation. The fix stops admission on timeout or cancellation; it does not bypass BotID or claim to stop provider work already accepted.
- **Acceptance:** Explicit sends and follow-ups return text; invalid, cross-origin, bot, oversized, or unconfigured requests never dispatch to DeepSeek; errors preserve the draft without automatic retry; New chat clears page memory and ignores stale responses.
- **Secrets and scope:** Keep the DeepSeek key in the intended Vercel environment as a server-side secret, never with a public prefix or in source, browser assets, logs, or this note. Existing Render configuration and credentials remain unchanged. No backend, database, CI, automation, or new infrastructure changes.
- **Activation and rollback:** The temporary entry is compiled only when the Vercel build has the server-side key. Installing a key requires rebuilding the intended source. Removing the key and rebuilding restores the previous default entry. Preserve existing deployment protection.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete for this follow-up | Both Vercel roots configure the existing function; bounded verification, client cancellation, longer provider deadline, and sanitized diagnostics are implemented. |
| Repository-verified | Focused local checks passed | 17 UI/API tests passed, 0 failed, 0 skipped; TypeScript, Vite production build, and rollout manifest generation passed. Five added regressions failed before the corresponding fixes. |
| Browser-verified | Locally unavailable | `/usr/bin/chromium` exists as a launcher, but its `/usr/lib/chromium/chromium` executable is missing. The browser test stopped before application assertions. |
| Staging-verified | New deployment pending | The original preview admitted the browser and reached DeepSeek but timed out at 45 seconds. A successful live answer on this follow-up remains unverified. |
| Production-qualified | Not assessed | This note does not qualify the database-backed application or wider project. |
| Activated | Preview configured; working reply not confirmed | The secret was configured for Preview. Production credential expansion was rejected by automatic approval review because secure confirmation covered Preview only; no Production activation is claimed. |

Commands completed successfully:

```bash
node apps/web-editor/test/run-tests.mjs TemporaryChat temporary-chat-api
npm run build:web-editor
```

The build reported unavailable account access because local public authentication settings were absent. The temporary chat tests use simulated provider responses and BotID verification; they are not live-provider evidence. One fixture confirms that provider HTTP 200 headers followed by a stalled body produce a `provider_body` timeout diagnostic with the numeric upstream status and exactly one dispatch. Logs contain no prompt, key, request headers, response body, or raw exception text. Existing required CI remains unchanged; exact-head CI and deployment identities belong in the PR update.

**Residual limits:** Chats are held in page memory and cleared on refresh or departure. Burst counters apply within each warm function instance and do not enforce an account-wide spending cap. A canceled or timed-out request can still have reached the provider. The BotID SDK does not expose cancellation for its internal verification fetch; the handler bounds its wait and prevents a late verification result from dispatching to DeepSeek. Longer deadlines permit longer waits and do not guarantee provider availability.

**Next action:** Deploy this follow-up commit to the configured Preview, then verify a real browser send, follow-up, and reset. Record the deployment URL, commit, and observed outcome without disclosing credentials. Production requires the missing explicit credential-scope confirmation before a Production secret write.
