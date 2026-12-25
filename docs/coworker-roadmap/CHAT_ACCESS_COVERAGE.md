# Chat and Work access coverage

## Scope and interpretation

This is the implementation handoff map for the additive Chat access/routing
change. It maps HTTP handlers to service admission and worker/provider boundaries.
It describes source behavior with `SHUDDHO_ACCESS_POLICY_ENABLED=true`; the switch
defaults off. It is not evidence of deployment, provider billing qualification,
production performance, or activation. See
[CHAT_ACCESS_ROUTING.md](CHAT_ACCESS_ROUTING.md) for the product contract,
configuration, runtime evidence, and rollout requirements.

Unless explicitly written otherwise, endpoint paths below are relative to
`/api/v1`. Their handlers and authentication dependencies are in
[services/coworker/api.py](../../services/coworker/api.py). Braces identify route
parameters; a listed suffix belongs to the preceding resource path. Method names
and linked source files identify the implementation without depending on line
numbers that move during review.

`require_work_access` in
[access_policy.py](../../services/coworker/access_policy.py) reads the trusted local
entitlement projection. Fresh PAID permits new Work; FREE returns
`paid_access_required` (403); absent, invalid, stale, or UNKNOWN authority returns
`entitlement_unavailable` (503). It performs no remote billing request. Client
mode, intent, profile, source selection, stored memory, and model output do not
grant entitlement. Existing ownership, cohort, feature, source-currentness,
budget, grant, approval, expiry, and cancellation checks continue to apply.

### Shared boundaries

| Boundary | Implementation | Meaning and retained behavior |
| --- | --- | --- |
| HTTP early Work gate | `api.work_account`; `WorkIdentity` | Explicit new-work routes reject before expensive preparation. `Identity` remains on replay-capable service routes and cleanup/readback routes. An `Identity` annotation alone does not mean a mutation is free: the service guard below owns admission. |
| Local paid admission | `access_policy.require_work_access`; `resolve_entitlement` | No entitlement lookup when enforcement is off. Enabled decisions must be fresh and bound to the configured authority. This is an admission decision, not an atomic fence against every remote billing transition. |
| Paid model reservation | [provider_capacity.py](../../services/coworker/provider_capacity.py): `acquire_provider_lease` | Every new legacy-paid lease rechecks Work access after the shared admission lock, then checks decision freshness before and after flushing the reservation. Exact existing lease recovery precedes new admission. `settle_provider_lease` and `release_provider_lease` remain available. |
| Worker policy compatibility | [repository.py](../../services/coworker/repository.py): `register_worker`, `_require_compatible_worker_fleet`; [worker_claims.py](../../services/coworker/worker_claims.py): `lock_running_worker` | A separate immutable access-policy fingerprint is checked for policy-enabled dispatcher claims. Existing strict runtime identity is retained. Worker compatibility does not replace per-owner execution authorization. |
| Durable operation identity | Existing message claims, outboxes, invocations, occurrences, approvals, provider leases, and checkpoints | Same-binding recovery may return stored work without authorizing a new effect. Different payloads/bindings remain conflicts. An ambiguous dispatched effect is reconciled under its existing claim, never rerouted or blindly retried as a fresh paid call. |

## Chat and conversational Work

| Endpoint family | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /conversations`; `POST /conversations/{conversation_id}/messages` | [conversation_repository.py](../../services/coworker/conversation_repository.py): `ConversationRepository.create`, `append_message` | Plain conversation/message storage performs no inference. `append_message` checks Work access for `intent="work"` or selected resources, after matching an existing request key. Saving a plain message does not reserve a provider or start Work. |
| `POST /conversations/{conversation_id}/messages/{message_id}/reply` and `/reply/stream` | [conversation_replies.py](../../services/coworker/conversation_replies.py): `ConversationReplyService.reply`, `prepare_stream` → shared `prepare_reply` / `_prepare_reply` | Ownership, scope, immutable replay, and current sequence precede a new route decision. `_fresh_decision` rechecks authority under the account lock; `require_chat_access` authorizes the mode. Both routes commit one message claim and capture one adapter. Free uses `acquire_free_chat_lease`; premium uses `acquire_provider_lease`. Decision expiry is checked after reservation waits. |
| Free Chat context within those reply routes | `ConversationReplyService._prepare_reply`; `build_free_reply_messages` | FREE and PAID selecting free share the same `groq_free` quota lane. Project context, linked project/resource context, selected sources, and Work intent are rejected before grounding/extraction and reservation. Only the current explicit plain message and fixed instruction are serialized. No paid fallback is permitted. |
| `POST /conversations/{conversation_id}/messages/{message_id}/task-brief/propose` | [conversation_task_briefs.py](../../services/coworker/conversation_task_briefs.py): `ConversationTaskBriefService.propose` | `WorkIdentity` plus service checks before context preparation and in the planner-reservation transaction. `acquire_provider_lease` guards paid planner dispatch. Proposal itself can spend model capacity, before final Work dispatch. Its dispatched response and lease can settle. |
| `POST /conversations/{conversation_id}/messages/{message_id}/task-brief/preview` | `ConversationTaskBriefService.validate` / `validate_in_session` | `WorkIdentity` guards this deterministic review helper. It validates the brief, sources, pins, and digest without starting a planner or Agent run. |
| `POST /conversations/{conversation_id}/messages/{message_id}/dispatch` | [conversation_dispatch.py](../../services/coworker/conversation_dispatch.py): `ConversationDispatchService.dispatch` / `_dispatch_once` | Work access is checked after exact linked-run replay and before direct `AgentRun` creation. This path creates run records itself; guarding only `AgentRepository.create` is insufficient. Its outbox subsequently passes Agent dispatcher/planner/tool boundaries. |
| `POST /conversations/{conversation_id}/messages/{message_id}/steer` | `ConversationDispatchService.steer` | `WorkIdentity` plus a service guard before new steering. Subsequent planner/tool effects have their own admission checks. |

Conversation GETs, rename, deletion, activity history, and message-linked
`POST .../cancel` retain owner authorization without a paid-only dependency.
Stored replies use the same public receipt allowlist for history, ordinary
replies, and SSE. Replay returns the original mode/result; changing the selector
does not create another attempt. A generating or interrupted claim does not
authorize a replacement call.

## Tasks, Agents, files, projects, and memory

| Endpoint family | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /tasks` | [repository.py](../../services/coworker/repository.py): `Repository.create_task` | Exact replay precedes new admission. `claim_outbox` gates queued dispatch; [worker.py](../../services/coworker/worker.py) `Dispatcher.tick` rechecks `require_task_dispatch_access` before workflow start. [runner.py](../../services/coworker/runner.py) `DocumentRunner.phase` calls guarded `begin_phase` for new extract/research/draft work; `reserve_search` and `reserve_model` guard search/model dispatch. Export, completion, and settlement remain available for already-produced results. |
| `POST /agent-runs`; `POST /goals/{goal_id}/run` | [agent_repository.py](../../services/coworker/agent_repository.py): `AgentRepository.create`; goal handler calls the same method | Existing public/idempotent run recovery precedes allocation. `claim_outbox` and `require_dispatch_access` guard queued runs. `Dispatcher.dispatch_agent_run` rechecks before workflow start. |
| Agent planner, replanner, V3 decisions, and child work (no separate public tool-execution endpoint) | [agent_runtime.py](../../services/coworker/agent_runtime.py): `AgentRuntime.plan_for_worker`, `replan`, `decide_v3`, `execute_step`; `AgentRepository.reserve_planner`, `begin_invocation` | Planner reservation checks access after the account lock and uses the central paid lease. New tool invocation checks access after completed-invocation replay. Child tasks also pass `Repository.create_task`; browser/sandbox children pass their guarded create/prepare/claim methods. Stored decisions, completed invocations, and run completion retain recovery semantics. |
| `POST /agent-route` | API `qualify_agent_route` → `qualify_agent_goal` | `WorkIdentity` gates this side-effect-free routing helper. It creates no run/provider reservation. Tool/catalog GETs are retained metadata. |
| `POST /agent-runs/{run_id}/code-proposals`; `/code-proposals/generate` | `AgentRepository.prepare_code_proposal`, `preflight_model_code_proposal`; [model_code_producer.py](../../services/coworker/model_code_producer.py): `ModelCodeProposalService.generate` | New direct proposals require Work. Model generation checks preflight and guarded `reserve_planner`. Existing proposal replay precedes new admission. Dispatched code output may persist inert only through the durable planner receipt described below. |
| `POST /agent-runs/{run_id}/code-proposals/{proposal_id}/review`; `/dispatch` | `AgentRepository.decide_code_proposal`; [sandbox.py](../../services/coworker/sandbox.py): `SandboxRepository.dispatch_reviewed_proposal` | New approval requires PAID; rejection remains allowed. Existing review/dispatch bindings recover before new allocation where supported. New dispatch checks Work after the account lock and exact review/source validation; worker claim rechecks it. `/revoke`, reads, and cancellation remain available. |
| `POST /documents`; `PUT /documents/{document_id}/content` | `Repository.create_upload` / `_create_upload_once`; API `upload_content` → storage `put` → `Repository.finish_upload` | New metadata/storage preparation is guarded after create replay. Content upload checks Work before reading new bytes and before storage mutation. An already-uploaded object accepts only the exact declared size/hash, rechecks lifetime, and returns without rewriting. Finishing the admitted upload remains settlement. |
| `POST /projects`; `PATCH /projects/{project_id}`; `POST /projects/{project_id}/resources` | [project_repository.py](../../services/coworker/project_repository.py): `ProjectRepository.create`, `edit`, `link` | Each new mutation has a service guard. Edit also has `WorkIdentity`. Existing create/link replay/no-op is checked first where implemented. Reads, delete, and unlink remain available. |
| `POST /memory`; `PUT /memory/{fact_id}`; `POST /memory-proposals/{proposal_id}/accept` | [memory_repository.py](../../services/coworker/memory_repository.py): `MemoryRepository.create`, `update`, `accept_proposal` | New facts/edits/acceptance require PAID. Create/update also have `WorkIdentity`; stored acceptance replay precedes new acceptance. `propose_from_agent` is guarded for new suggestions, with the admitted-result settlement exception below. Reads, rejection, and deletion remain available. |

## Goals, automations, reminders, and notifications

| Endpoint family or scheduled source | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /goals`; `PATCH /goals/{goal_id}`; `POST /goals/{goal_id}/resume` | [goal_repository.py](../../services/coworker/goal_repository.py): `GoalRepository.create`, `update`, `_transition` / `resume` | Fresh Work authority is required for create/edit/resume. Exact create replay is retained. `/run` uses `AgentRepository.create` above. Pause/cancel and historical revisions remain available. |
| `POST /automations`; `/automations/weekly-briefing`; `PATCH /automations/{automation_id}`; `POST .../resume` | [automation_repository.py](../../services/coworker/automation_repository.py): `AutomationRepository.create`, `create_weekly_briefing`, `update`, `_transition` | New automation admission is guarded; weekly briefing uses guarded goal/automation paths. Update/resume also have `WorkIdentity`. Create replay, pause/cancel, revisions, and history are retained. |
| Temporal reconciliation and normal/briefing/proactive firings | `AutomationRepository.claim_reconciliation`, `accept_occurrence`, `_occurrence_access`; [worker.py](../../services/coworker/worker.py): `AutomationActivities.accept`, `Dispatcher.tick` | Reconciliation checks active schedules by receipt freshness. New occurrences check policy before new effects. Previously linked occurrence/run replay retains identity; new Agent admission and later planner/tool claims still recheck access. |
| Connected/event and buffered occurrences | `handle_connector_event`, `accept_event_occurrence`, `claim_buffered_occurrences`; `Dispatcher.tick` | Event and buffered retries reenter guarded occurrence admission. Buffered meeting and generic occurrences call their original profile-specific accept method; recovery does not invent another profile/key. Connector network dispatch has its own guard below. |
| Meeting scans/occurrences; deadline scans; non-model reminders | `accept_meeting_scan`, `accept_meeting_occurrence`, `accept_deadline_scan`, `accept_reminder_occurrence` | Meeting scan checks Work directly; occurrence/deadline/reminder admission uses `_occurrence_access`. A reminder without an LLM is still new Work. Existing occurrence identity, expiry, catch-up window, and overlap checks remain authoritative. |
| `POST /personal-suggestions/rank` | [suggestion_relevance_service.py](../../services/coworker/suggestion_relevance_service.py): `SuggestionRelevanceService.rank` → `_reserve` | `WorkIdentity`, a service check after account lock, and central paid reservation guard ranking inference. Ranking settlement remains available; listing/dismissal are retained. |
| Reminder/suggestion inbox and browser-push deliveries (internal dispatcher) | [notification_repository.py](../../services/coworker/notification_repository.py): `_new_work_delivery_error`, `claim_notifications`, `deliver_notification`, `claim_browser_push_deliveries`, `deliver_browser_push` | Both claim and final delivery recheck `automation_reminder`, `personal_suggestion`, and `personal_suggestion_event` kinds/source kinds. FREE suppresses queued new delivery; UNKNOWN retains a bounded lease until existing expiry. Work result/status notices, including automation-started/completed results, remain settleable. Already-delivered history is unaffected. |

**Observed downgrade behavior:** when reconciliation or occurrence admission
observes FREE, `_pause_unpaid_automation` persists `paused`, increments revision,
records `paid_access_required`, and queues reconciliation. Upgrading later does
not resume that paused schedule; the owner must explicitly resume. UNKNOWN keeps
pre-dispatch recovery in existing bounded leases/occurrence records and does not
authorize an ambiguous provider retry. Catch-up and expiry bounds still apply.

The projection stores the latest authoritative state. This change does **not**
synchronously fan out cancellation on every billing publication or record a
global historical downgrade cutoff. A FREE→PAID interval entirely between
worker/reconciler checks may not be observed as a pause. The explicit resume
guarantee applies to schedules actually suspended after FREE was observed.
Rollout claims must preserve this distinction.

Notification preference updates, push subscription/status/deactivation controls,
inbox/digest reads and mark-read operations retain ordinary identity checks.
Those controls do not bypass the new-Work delivery gate.

## Actions, connections, and connected data

| Endpoint family | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /connections/{provider}/start` and `/finish`, for `google`, `microsoft`, `linkedin` | [actions.py](../../services/coworker/actions.py): `ActionService.connect`, `finish_connect`; [action_repository.py](../../services/coworker/action_repository.py): `ActionRepository.start_oauth`, `consume_oauth`, `finish_connection` | `WorkIdentity` plus repository checks before new OAuth/exchange/connection effects. New internal service connections also pass `ensure_service_connection` after existing-connection replay. Connection metadata and disconnect/revocation remain available. |
| `POST /action-recipients`; `PUT /action-recipients/{recipient_id}` | [recipient_repository.py](../../services/coworker/recipient_repository.py): `RecipientRepository.create`, `update` | `WorkIdentity` plus service guards. Listing/deletion remain available. A saved recipient is never approval for a send. |
| `POST /actions`; `POST /actions/{action_id}/approve`; `POST /agent-runs/{run_id}/action-proposals/{proposal_id}/promote` | `ActionRepository.prepare`, `approve`, `promote_proposal` | Service checks follow supported immutable replay. Promotion uses guarded `prepare`, and its public endpoint also has `WorkIdentity`. Existing approval hashes, source/terms bindings, grants, and expiry remain required. Proposal dismissal and action cancel/readback remain available. |
| Queued external actions from any source | `ActionRepository.claim_outbox`, `_authorize_new_execution`, `preflight_execution_access`, `claim_execution`; `ActionService.execute`; `ActionActivities.execute` | Dispatcher claim and pre-network preflight recheck access. Immutable mutation claim rechecks before provider mutation. FREE cancels queued actions; UNKNOWN leaves bounded pre-dispatch recovery. `executing` / `outcome_unknown` enter reconciliation before the new-execution gate. Reconciliation does not authorize a new send. |
| `POST /connector-read-grants`; `POST .../{grant_id}/subscribe`; `/sync` | [connector_reads.py](../../services/coworker/connector_reads.py): `ConnectorReadRepository.create`, `reserve_subscription`, `require_work_access`; `ConnectorReadService.subscribe`, `sync` | Grant creation checks after replay. Subscription checks before network and reservation; sync checks before credentials and each provider read. Subscribe/sync also have `WorkIdentity`. Snapshots/subscription metadata, grant revocation, and provider unsubscribe cleanup remain available. |
| `POST /connectors/google/gmail/events`, `/connectors/google/calendar/events`, `/connectors/microsoft/events`; internal renewal/event queues | `ConnectorReadService.ingest_gmail_push`, `ingest_calendar_push`, `ingest_microsoft_push`, `process_event`, `renew_subscription`; `ConnectorReadRepository.claim_events`, `claim_renewals` | Provider-authenticated ingestion may persist its existing ledger receipt; it does not authorize Work. Processing/renewal reaches guarded `sync`/`subscribe`. FREE events are finished ignored; UNKNOWN follows bounded failure recovery. Ensuing automations use guarded occurrence admission. |

`POST /actions/{action_id}/reconcile`, transaction reconciliation, receipt
readback, and settlement preserve existing uncertainty rules and rate limits.
They may make provider reads to confirm an already-claimed effect; they do not
create a mutation claim or restore entitlement.

## GitHub, Fly, sandbox, and browser

| Endpoint family | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /projects/{project_id}/github/connect/start`; `/github/connect/finish`; `/github/connect/complete` | [github_app.py](../../services/coworker/github_app.py): `GitHubAppService.start_connection`, `finish_oauth`, `complete_install` | `WorkIdentity` and service checks before new connection effects. Installation/repository disconnect and stored metadata remain available. |
| `GET /github/installations/{installation_record_id}/repositories`; `PUT /projects/{project_id}/github/repository`; repository `/tree` and `/file` GETs | `GitHubAppService.list_repositories`, `bind_repository`, `_bound` | These GETs perform live external access, so they are Work despite being HTTP reads. `WorkIdentity` and service checks protect them. Stored installation/repository metadata GETs do not acquire new provider access. |
| `PUT /projects/{project_id}/fly/workspace` | [fly_workspace.py](../../services/coworker/fly_workspace.py): `FlyWorkspaceService.sync` | `WorkIdentity` plus service admission before new workspace mutation. Stored workspace GET remains available. |
| `POST /projects/{project_id}/fly/patch-proposals/generate`; proposal `/review` and `/apply` | [fly_code.py](../../services/coworker/fly_code.py): `FlyCodeService.generate` / `_generate`, `review`, `apply` | Generation checks Work before central paid reservation. New approval checks Work; rejection remains available. Apply checks before new application and before commit, while exact already-applied replay is retained. Stored generated output/review metadata and settlement remain readable. |
| `POST /projects/{project_id}/fly/tests`; `/tests/{execution_id}/repair` | [fly_repository_tests.py](../../services/coworker/fly_repository_tests.py): `FlyRepositoryTestsMixin.run_tests`, `generate_repair` | Tests use guarded `SandboxRepository.prepare_repository_execution`, then worker claim. Repair uses guarded Fly `_generate` and paid reservation. Existing test replay, results/logs, and DELETE cancellation remain available. |
| `POST /sandbox-sessions`; `POST /sandbox-sessions/{session_id}/executions`; `POST /internal/sandbox-worker/claim` | [sandbox.py](../../services/coworker/sandbox.py): `SandboxRepository.create`, `prepare_execution`, `prepare_repository_execution`, `dispatch_reviewed_proposal`, `claim_executions` | Direct/Fly/Agent new sessions/executions have service admission, then a worker claim check. Direct execution preparation also has `WorkIdentity`. FREE fails queued execution and requires cleanup; UNKNOWN delays claiming without spending an execution attempt. Issued claims may complete/fail and clean up. Session cancel, artifacts/previews, and readback remain available. |
| `POST /browser-sessions`; `/browser-sessions/{session_id}` suffixes `/navigate`, `/prepare-form`, `/takeover-frame`, `/takeover-interaction`, `/takeover-input`, `/resume`; `POST /internal/browser-worker/claim` | [browser.py](../../services/coworker/browser.py): `BrowserRepository.create`, `prepare_navigation`, `prepare_agent_read`, `prepare_form`, `prepare_takeover_frame`, `prepare_takeover_interaction`, `prepare_takeover_input`, `resume`, `claim_commands` | New commands have service guards and relevant public `WorkIdentity` dependencies. Worker claim rechecks queued work; FREE fails/cancels it and clears sensitive queued session state; UNKNOWN delays claim. Agent reads also pass `prepare_agent_read`. Claimed command completion/failure is settlement, not another command. |

Browser `POST /browser-sessions/{session_id}/takeover` is the **pause/control**
operation and retains ordinary identity; taking a new frame, sending input,
interacting, or resuming remains new Work. Browser/sandbox worker control,
heartbeat, network checks, complete/fail endpoints retain worker authentication,
claim ownership, egress, and cancellation controls. They do not mint replacement
execution authority. Historical frames/artifacts remain subject to original
lifetime and owner/token checks.

## Transactions, shopping, travel, reservations, and negotiation

| Endpoint family | Service method and source | Worker/reservation guard and exceptions |
| --- | --- | --- |
| `POST /transactions`; `PUT /transactions/{transaction_id}/terms`; `POST .../review`; `/review/confirm` | [transaction_repository.py](../../services/coworker/transaction_repository.py): `TransactionRepository.create_public` / `create`, `set_terms`, `start_review` / `transition`, `confirm_review` | Service guards protect new creation/terms/review transitions; terms/review/confirm also have `WorkIdentity`. Exact create/binding replay precedes new allocation where supported. Cancel/expired/failed transitions remain allowed. |
| `POST /shopping-carts`; `/shopping-carts/{transaction_id}/checkout-binding` | [shopping_carts.py](../../services/coworker/shopping_carts.py): `ShoppingCartService.create`, `create_checkout_binding`, `verify_with_provider` | Creation uses guarded `TransactionRepository.create`; new binding checks Work after existing binding recovery. Any verifier HTTP call checks before dispatch. Independent merchant/terms/approval validation remains required. |
| `POST /travel-quotes`; `/travel-quotes/{transaction_id}/booking-binding` | [travel_quotes.py](../../services/coworker/travel_quotes.py): `TravelQuoteService.create`, `create_booking_binding`, `verify_with_provider` | Same guarded transaction and exact binding semantics; live verification checks before HTTP. Stored quotes/bindings remain readable. |
| `POST /restaurant-reservations`; `/restaurant-reservations/{transaction_id}/prepare-action` | [restaurant_reservations.py](../../services/coworker/restaurant_reservations.py): `RestaurantReservationService.create`, `prepare_action` | New service connection, transaction, availability HTTP request, action preparation, and `TransactionRepository.bind_external_action` are guarded. Matching reservation/action bindings can replay. Execution still passes Action outbox/preflight/immutable claim gates. |
| `POST /negotiations`; `PATCH /negotiations/{case_id}`; `POST .../transition`; `/offers` | [negotiation_repository.py](../../services/coworker/negotiation_repository.py): `NegotiationRepository.create`, `update`, `transition`, `append_offer` | New create/edit/offer and resume-to-active require Work. Public update has `WorkIdentity`. Pause/terminal transitions and existing offer replay remain available. |
| `POST /negotiations/{case_id}/proposals`; proposal `/promote` | [negotiation_service.py](../../services/coworker/negotiation_service.py): `NegotiationProposalService.generate`, `_reserve`, `promote`; `NegotiationRepository.reserve_proposal_promotion` | New inference checks after account lock and uses central paid reservation. Inert generated proposal settlement remains possible. Promotion checks before new action binding, then uses Action preparation/execution gates. Dismissal, exact proposal/promotion replay, and `/record-confirmed-send` receipt settlement remain available. |

Transaction GETs, revisions/events, `/execution/sync`, `/reconcile`, and
cancellation remain available under existing owner/receipt validation. Recording
a confirmed send validates the existing promoted action/result; it is not a way
to send a new message after downgrade.

## Writing AI and deterministic writing

These routes are in
[services/api/shuddho_api/app.py](../../services/api/shuddho_api/app.py), outside
the `/api/v1` router. Writing uses the same authoritative paid entitlement but
retains its provider execution mechanism; it is not moved onto free Groq Chat
or represented as a new Temporal workflow.

| Endpoint family | Service method | Execution guard and exceptions |
| --- | --- | --- |
| `POST /api/check` | `check_canonical`; `writing_access_context`; `_require_writing_paid_access` | Local analysis remains available anonymously. Explicit or automatically configured AI requires authenticated, unexpired, cohort-authorized PAID access. If denied, the canonical check retains local results with AI skipped/error diagnostics rather than making a paid call. |
| `POST /api/ai/check` | `ai_check` → `_run_ai_check` → `_run_provider_chain` | Request dependency captures authentication. Fresh paid checks occur at endpoint/helper and immediately before configured provider dispatch. Profile/user ID is not entitlement authority. |
| `POST /api/llm/review`; asynchronous AI selected by `/api/check` | `create_llm_review` / `_create_llm_review_job`; `_run_llm_job` / `_run_llm_job_impl` → `_run_ai_check` → `_run_provider_chain` | Creation requires PAID and binds job/deduplication key to the authenticated owner. `copy_context` carries authentication into the existing executor; queued execution rechecks token expiry and local entitlement. Downgrade before dispatch prevents provider work. Dispatched responses can finish. |
| `GET /api/llm/review/{job_id}` | `get_llm_review` | Owner-authorized result polling requires no new PAID decision. Internal access metadata is removed. Different/missing owner receives no job data. |
| `/analyze`, `/rewrite`, `/api/rewrite`, `/tone/analyze`, `/api/tone`, local dictionaries/preferences/feedback | Existing local handlers | These local operations are not changed into paid Chat/Work. They retain non-provider behavior. Any AI branch of canonical checking must pass the guarded helpers above. |

Writing provider-result caching does not bypass `_run_ai_check` authorization.
This map does not claim that Writing's executor/cache is the durable Chat lease
ledger. Shared-process/load behavior still requires separate release
qualification.

## Inert planner-result settlement

Downgrade after a paid planner has dispatched must not discard an otherwise valid
inert result or grant authority for the next effect. The narrow settlement path
is [planner_settlement.py](../../services/coworker/planner_settlement.py):
`require_planner_settlement`.

With enforcement enabled, `AgentRepository.reserve_planner` commits a
`planner_work_admitted` checkpoint with the paid reservation. It binds owner,
run, planner call, purpose, result-key digest where applicable, paid route,
entitlement revision, and policy. Unlike a transient lease, this receipt survives
lease settlement/cleanup. It authorizes only inert result persistence:

- `ModelCodeProposalService.generate` supplies its admitted call to
  `AgentRepository.prepare_code_proposal`. The receipt must match the code
  purpose and exact server result key. Output stays unreviewed; it does not
  approve or execute code.
- `AgentRepository.commit_v3_decision` may pass the admitted call to
  `MemoryRepository.propose_from_agent`. The receipt must be for the planner
  purpose, and the memory must exactly match the committed `AgentDecision` for
  that owner/run/call. It creates a proposal, not an accepted fact.

The public proposal schema accepts no `admitted_planner_call` grant. An internal
call number without its receipt, a different result key, or a mismatched memory
payload is rejected. Existing source, run lifetime, cancellation, terminal-state,
and approval checks remain enforced. New planner calls, tools/children, memory
acceptance, code approval, and sandbox dispatch require fresh Work access.
Flag-off execution retains the original call shape and creates no extra
checkpoint.

## Replay, cleanup, and proof boundaries

Coverage is operation-specific. It does not make every POST paid-only or promise
that every mutation has an idempotent replay API. `WorkIdentity` can deny a
repeated mutation before its service is entered; GET/history and cleanup remain
the recovery surfaces there. Replay-capable allocation routes instead let the
service validate the existing identity before authorizing a new effect.

Task/Agent UNKNOWN queues use bounded leases and existing deadlines. FREE
pre-dispatch work is blocked/failed without starting a provider call. Running
work can settle, while its next new planner/tool admission is denied. Browser,
sandbox, action, connector, and notification queues retain their existing claims,
retry bounds, and expiry rules above. No new queue, global cancellation ledger,
Redis service, or orchestration layer is introduced by this map.

Focused evidence is in
[test_work_access_policy.py](../../tests/test_work_access_policy.py),
[test_chat_access_policy.py](../../tests/test_chat_access_policy.py),
[test_chat_tier_routing.py](../../tests/test_chat_tier_routing.py),
[test_groq_chat_adapter.py](../../tests/test_groq_chat_adapter.py),
[test_writing_paid_access.py](../../tests/test_writing_paid_access.py), and
[test_chat_access_postgres.py](../../tests/test_chat_access_postgres.py).
Work tests exercise service/adapter paths with mocked HTTP transports, queued
downgrade/UNKNOWN behavior, action reconciliation, connected-read denial,
notification delivery, and downgrade during dispatched code and memory-producing
planner calls. The latter assert inert retention, exact replay, receipt mismatch
rejection, and denial of subsequent approval/acceptance/tool/execution effects.

The PR/task note records actual local counts and required exact-head CI results.
SQLite/mocked-transport runs do not prove PostgreSQL concurrency, Temporal staging
behavior, provider billing, language quality, or performance isolation. These
evidence and activation requirements remain separate release gates.
