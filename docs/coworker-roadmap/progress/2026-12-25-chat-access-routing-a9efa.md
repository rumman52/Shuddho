# Rukh Chat access and routing implementation

- Objective and user-visible behavior: affirmative FREE accounts receive Free Chat; PAID accounts choose Free/Premium Chat and may start Coworker work. Unknown access fails closed for new execution. Retained history and cleanup survive plan changes.
- Dependency tasks and current evidence: two uploaded 25 December routing/review specifications. The user's latest instruction explicitly authorizes implementation and one PR, superseding the documents' earlier local-only/per-phase PR instructions.
- Base branch/SHA: main `a9efa0547550733276f5e2495f610fa743baa050`.
- Work branch/PR: `work/rukh-chat-access-routing`; [PR #1226](https://github.com/rumman52/Shuddho/pull/1226). All implementation and regression corrections remain in this one PR.
- Existing interfaces to reuse: ConversationReplyService and durable message claim; existing provider lease/advisory lock; PostgreSQL; Temporal services/activities/outboxes; existing DeepSeek/Gemma adapters; owner authentication; existing frontend composer.
- Exact files to create/modify: access policy, additive migration 0074, Chat adapter/routing/projection, provider capacity, Work service/worker guards, Writing AI authorization, API capability projection, frontend access/mode controls, focused tests and qualification documentation. Final inventory is the single PR diff.
- New interface signatures/schema and compatibility: optional reply_mode and message intent; additive /me access; server-only entitlement projection with ordered source receipts; additive lease lane/window receipt; all new flags default off. Existing messages are never reclassified.
- Acceptance scenarios and assertions: full tier/mode matrix, no paid fallback, no paid Writing bypass, current-message-only free context, durable at-most-one claim, legacy replay, independent paid budgets/capacity, downgrade/outage/automation semantics, retained readback and cleanup, multi-replica quota tests.
- Reproduction/initial failure: all Chat used one deployment provider, account identity did not establish a plan, free Chat bootstrap loaded Work resources, and capacity had no route dimension.
- Expected failure outcomes: UNKNOWN 503; unpaid premium/new Work 403; unavailable free route 503; free quota/capacity 429 before claim. Post-dispatch ambiguity remains terminal, never automatically retried.
- Tests and required CI commands: targeted backend/transport/frontend/release tests; mandatory actual PostgreSQL races in repository CI. The local host denies PostgreSQL server sockets; SQLite results are not used as PostgreSQL evidence.
- Secrets/owner/grant/approval/egress boundaries: no client tier/provider/model authority; no new public entitlement writer; fixed Groq endpoint; no live inference, credential changes, billing actions, merges, deployment or activation.
- Budget/timeout/cancellation/revocation: durable route quotas and cooldown; bounded deadline/output; reserved paid concurrency; safe replay/cleanup; dispatched calls settle conservatively.
- Default-off gate and rollback: independent access enforcement, tier routing and free admission controls. Close free admission first, preserve access guards, drain durable claims. Never reopen legacy paid paths for free accounts.
- External prerequisites: authoritative billing/provisioning mapping, approved actual Groq account/model limits and data handling, qualified worker fleet/build/schema, measured staging isolation, Bangla/English quality checks, authorized rollout cohort.
- Out of scope: inventing subscription business rules, fabricating entitlement data, deployment, billing/account changes, removing features/data, claiming zero infrastructure cost.

## Completion evidence

| Level | Status | Exact revision/evidence |
| --- | --- | --- |
| Implemented | Yes, default-off | This branch; see CHAT_ACCESS_ROUTING.md |
| Repository-verified | Local suites passed; exact-head CI is reported on the PR | Test evidence below and PR checks |
| Staging-verified | No | External activation prerequisites |
| Production-qualified | No | External activation prerequisites |
| Activated | No | New flags default off |

These runs overlap and must not be summed as a unique test count:

| Local verification | Result |
| --- | --- |
| Combined Chat and existing conversation/reply regressions | 182 passed |
| Groq final audit, integrated usage accounting and post-reservation expiry cases | 43 passed, 46 intentionally deselected |
| Work, conversational dispatch/briefs, Agent terminal finality and sandbox regressions | 139 passed |
| Latest Work access suite, including downgrade-during-inference settlement | 30 passed |
| Focused legacy model settlement/cancellation/decision replay | 3 passed |
| Policy/capacity, Writing and release qualification integration | 50 passed |
| Post-lock timestamp correction with policy/capacity/retention/qualification | 46 passed after two red reproductions |
| Post-snapshot Work/Chat integration | 78 passed |
| Writing/release regression group | 222 passed |
| Qualification and account erasure | 12 passed |
| Day 8 FK schema-head compatibility | 85 passed |
| Current/historical archive, preseed, competition, live-probe and Days 3–6 compatibility | 697 passed |
| Exact Day 2 CI source contract group after schema-fixture corrections | 639 passed, no skips |
| Day 10, Ruke pilot and Day 7 release contract suites | 1,210 passed, no skips |
| Final competition migration guard selection | 7 passed |
| Final policy, legacy memory-context and cohort-capacity compatibility | 156 passed |
| Web editor and standalone editor | 454 and 48 passed; both production builds passed |
| Final frontend capability-refresh cleanup | 11 focused cases and production build passed |

- CI evidence: [PR checks](https://github.com/rumman52/Shuddho/pull/1226/checks). The initial [run 51826997869](https://github.com/rumman52/Shuddho/actions/runs/51826997869) passed frontend builds/tests and browser qualification, then exposed current-schema fixtures/collectors still requiring 0073. This PR updates current-head checks to 0074 while retaining historical receipts and negative cases. The PR records final-head status and required PostgreSQL results; an earlier successful job is not claimed as final-head qualification.
- Review findings and resolution: expired entitlement after admission-lock wait; post-lock quota timestamps; free-only UI readiness without changing the legacy worker hash; replay after downgrade; explicit Free preference during rollback; new notification dispatch after downgrade; owner-record erasure; conflicting Groq usage receipts; and retained inert results from already-admitted model calls.
- Residual risks: trusted entitlement source/status mappings and actual free-provider account are not configured by this code change. Observed FREE pauses schedules durably; an unobserved FREE-to-PAID interval is not a historical execution cutoff. No performance or zero-total-cost claim is made.
- Next exact action: review and merge the single PR only after its required checks pass; separately qualify approved entitlement/provider/runtime/load evidence before any activation. All new activation flags remain off.
