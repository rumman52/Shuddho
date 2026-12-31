# Free Chat availability after a rate limit

## Task contract

- Objective and evidence — Prefer an unaffected free route on Auto. OpenRouter returned HTTP 429 on two distinct public test messages two minutes apart. Gemini succeeded.
- Base and work branch — main at b5a0cbc6a3adaf37dd488ecb074f3cd56e5f7518 and fix/auto-free-recovery-b5a0cbc, following #1242.
- Interfaces and files — Reuse ProviderRouteHealth and the free admission lock in services/coworker/provider_capacity.py. Map a free HTTP 429 to safe text in services/coworker/conversation_replies.py. Cover both transports and route choice in tests/test_chat_provider_pool.py. Update CHAT_ACCESS_ROUTING.md and this note.
- Compatibility and gates — No schema or API change. Only automatic free rotation prefers routes with no cooldown in the past hour. Explicit choices, account access, premium routes and Work keep their original checks.
- Reproduction and acceptance — Three regression cases failed before the fix. After cooldown, a manual choice is eligible. Auto prefers a stable peer for one hour, then resumes rotation. With no stable peer, all currently eligible routes can rotate.
- Failure and budget — Disclose the rate limit and request charge without upstream text. Retain token reservations for unknown usage. Preserve replay, cancellation, timeout and paid isolation. Never retry a dispatched message.
- Scope and rollback — No new credentials, grants, provider endpoints or purchases. Upstream capacity is external. Roll back with the prior release while retaining the same shared ledger.

## Completion evidence

- Implemented and locally verified — Three affected cases passed after the fix. Six routing and admission tests passed on disposable PostgreSQL.
- CI and activation — Record the reviewed head, full test totals, required checks, release and worker verification on the PR. Activation requires the verified deployment.
- Residual risk — A manual model choice can still encounter provider rate limits. A successful build cannot guarantee free capacity.
