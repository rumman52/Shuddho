# Rukh Chat access and routing implementation

- Objective and user-visible behavior: affirmative FREE accounts receive Free Chat; PAID accounts choose Free/Premium Chat and may start Coworker work. Unknown access fails closed for new execution. Retained history and cleanup survive plan changes.
- Dependency tasks and current evidence: two uploaded 25 December routing/review specifications. The user's latest instruction explicitly authorizes implementation and one PR, superseding the documents' earlier local-only/per-phase PR instructions.
- Base branch/SHA: main `a9efa0547550733276f5e2495f610fa743baa050`.
- Work branch/PR: `work/rukh-chat-access-routing`; one PR, pending creation after integration checks.
- Existing interfaces to reuse: ConversationReplyService and durable message claim; existing provider lease/advisory lock; PostgreSQL; Temporal services/activities/outboxes; existing DeepSeek/Gemma adapters; owner authentication; existing frontend composer.
- Exact files to create/modify: access policy, additive migration 0074, Chat adapter/routing/projection, provider capacity, Work service/worker guards, Writing AI authorization, API capability projection, frontend access/mode controls, focused tests and qualification documentation. Final inventory is the single PR diff.
- New interface signatures/schema and compatibility: optional reply_mode and message intent; additive /me access; server-only entitlement projection with ordered source receipts; additive lease lane/window receipt; all new flags default off. Existing messages are never reclassified.
- Acceptance scenarios and assertions: full tier/mode matrix, no paid fallback, no paid Writing bypass, current-message-only free context, durable at-most-one claim, legacy replay, independent paid budgets/capacity, downgrade/outage/automation semantics, retained readback and cleanup, multi-replica quota tests.
- Reproduction/initial failure: all Chat used one deployment provider, account identity did not establish a plan, free Chat bootstrap loaded Work resources, and capacity had no route dimension.
- Expected failure outcomes: UNKNOWN 503; unpaid premium/new Work 403; unavailable free route 503; free quota/capacity 429 before claim. Post-dispatch ambiguity remains terminal, never automatically retried.
- Tests and required CI commands: targeted backend/transport/frontend/release tests; actual local PostgreSQL races; repository CI exact head. Results are recorded below after completion.
- Secrets/owner/grant/approval/egress boundaries: no client tier/provider/model authority; no new public entitlement writer; fixed Groq endpoint; no live inference, credential changes, billing actions, merges, deployment or activation.
- Budget/timeout/cancellation/revocation: durable route quotas and cooldown; bounded deadline/output; reserved paid concurrency; safe replay/cleanup; dispatched calls settle conservatively.
- Default-off gate and rollback: independent access enforcement, tier routing and free admission controls. Close free admission first, preserve access guards, drain durable claims. Never reopen legacy paid paths for free accounts.
- External prerequisites: authoritative billing/provisioning mapping, approved actual Groq account/model limits and data handling, qualified worker fleet/build/schema, measured staging isolation, Bangla/English quality checks, authorized rollout cohort.
- Out of scope: inventing subscription business rules, fabricating entitlement data, deployment, billing/account changes, removing features/data, claiming zero infrastructure cost.

## Completion evidence

| Level | Status | Exact revision/evidence |
| --- | --- | --- |
| Implemented | Yes, default-off | This branch; see CHAT_ACCESS_ROUTING.md |
| Repository-verified | Pending | Focused tests and CI |
| Staging-verified | No | External activation prerequisites |
| Production-qualified | No | External activation prerequisites |
| Activated | No | New flags default off |

- Local completed checks at first PR snapshot: 32 policy/capacity checks; 7 Writing authority checks; 12 qualification/retention checks; 222 writing/release regressions; 28 Work policy cases. Frontend: 452 web-editor and 48 editor tests passed before the final two no-fallback cases; final suite/build reruns are in progress. Chat/Groq focused and legacy regression batches are in progress; 48 initial new cases and the two expiry-after-reservation cases passed. PostgreSQL checks require CI because the local host denies server sockets. Final exact results are recorded in the PR.
- Exact-head CI links: pending PR.
- Review findings and resolution: fixed expired entitlement after admission-lock wait, free-only UI readiness without changing the legacy worker hash, replay guards after downgrade, explicit Free preference during rollback, new notification dispatch after downgrade, and owner-record erasure.
- Residual risks: trusted entitlement source/status mappings and actual free-provider account are not configured by this code change.
- Next exact action: publish one PR, finish exact-head regression/CI checks, and keep activation off.
