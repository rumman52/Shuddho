# Rukh Chat access and provider routing

## Product contract

This feature is additive and default-off. It preserves the existing application,
DeepSeek/Gemma legacy configuration, conversations, user records, Temporal
workflows, storage, approvals, and cleanup paths.

| Fresh authoritative plan | Free Chat | Premium Chat | New Coworker/Work |
| --- | --- | --- | --- |
| FREE | Approved Groq route within allowance | Denied | Denied |
| PAID | Same Groq route and allowance | Existing DeepSeek route | Existing qualified execution paths |
| UNKNOWN / stale / absent | No new inference | No new inference | No new execution |

Stored owner-authorized replies and retained Work outputs remain readable.
Cancellation, pause, revocation, disconnection, deletion and reconciliation stay
available. Anonymous/local deterministic Bangla writing remains available.
Writing AI review uses the same paid authorization boundary.

## Entitlement authority and integration seam

`services/coworker/access_policy.py` defines the immutable decision and one
primary-key local projection read. `cw_account_entitlements` is a projection of
an independently controlled authority, not a subscription/billing product.
There is no public HTTP writer, client plan field, preference-based grant, default
FREE record, or seeded production PAID record.

A trusted server integration calls `publish_entitlement` in its own transaction
with authenticated account ID, normalized FREE/PAID/UNKNOWN, configured source
and source version, monotonically increasing sequence, revision, observation and
expiry. The function locks the account, rejects conflicting/reordered receipts,
limits freshness to the configured maximum (at most 300 seconds), and emits an
audit event. Duplicate identical receipts do not extend their expiry. Chat takes
that account lock again and rechecks freshness/revision before winning a claim.

**The business owner must still define and approve** customer-to-account mapping,
new-registration provisioning, trial, cancellation, grace, past-due, refund and
suspension mappings. This PR does not invent those decisions. Missing, expired,
malformed, conflicting or unconfigured evidence grants neither FREE nor PAID.
There is no remote billing request on the inference path and no stale-while-
revalidate authorization cache. A new decision authorizes admission at that
instant; it does not promise atomic synchronization with a remote billing event.

## API and UI

The authenticated `/api/v1/me` response adds a no-store `access` object containing
only enabled/status/tier, allowed reply modes, default reply mode and permission
to start Work. This is display guidance. Each operation rechecks authorization.
With enforcement off, older response/UI behavior remains usable.

The optional reply request enum is `reply_mode: free | premium`. Client tier,
provider, model or billing fields remain forbidden. Omitted mode defaults to free
for FREE and premium for PAID. UNKNOWN returns a typed 503. The optional message
`intent: chat | work | save` records submission intent; it never grants access.

The existing composer has a small mode selector. Submission captures mode and
intent before asynchronous append/reply work. Changing the selector during a
stream does not change the route. Paid users can choose the same Free Chat route
as unpaid users. The client refreshes capabilities after typed entitlement
errors without automatically retrying the rejected mutation or switching modes.

The workspace loads `/me` independently and skips Work/task/document/skill/memory
bootstrap for free or unresolved accounts. Stored histories and cleanup views
remain available. Writing adds Bearer authentication only for the configured
trusted backend, preserves local analysis without authentication, and gates new
uploads/handoffs with the same account projection.

## Free context and privacy

The initial free payload contains the fixed system instruction and current
explicit plain-text message only. No historical turn is automatically forwarded.
The truncation flag records omitted history; stored messages remain intact.
Both FREE and PAID accounts choosing Free Chat have the same policy.

Selected sources, project-scoped conversations, explicit project context, Work
intent and structurally linked resource context are rejected before extraction,
reservation or serialization. The byte limit includes UTF-8 JSON framing and the
system instruction. It never silently clips a Bangla message or discards project
instructions while pretending to use them. Typed/pasted text is deliberately
submitted by the user; the server does not promise semantic detection of every
private fact a user chooses to type.

Private `_routing` receipt data records immutable mode/provider/model, policy,
revision and validity timestamps. One explicit allowlist projection is used by
history, ordinary replies and SSE snapshots/finals. Entitlement/provenance and
provider credentials never appear in those public receipts. Legacy answers are
replayed without inventing a historical mode. `plain_chat_eligible` is never
backfilled, and this release does not enable historical free-context reuse.

## Claim, provider and capacity behavior

Both reply endpoints use the same prepared request. Existing owned results win
before new provider/entitlement decisions. Entitlement resolution occurs outside
admission locks, followed by a second ownership/sequence/replay/freshness check.
The winning transaction persists the existing generating claim, lane reservation
and receipt. Its adapter is captured per attempt; the shared model is never
switched by another request.

There is at most one outbound dispatch per logical message, including ordinary/
stream and free/premium races. A crash after claim may produce zero calls. A lost
response after dispatch never authorizes retry, reclaim or paid fallback. A later
request selecting another mode receives the original stored answer/mode. A new
answer requires a deliberately new message.

The Groq adapter uses one fixed HTTPS endpoint, an allowlisted model, backend
credential, no tools, no redirects, no automatic retries, no reasoning output,
bounded bytes/output/deadline, and strict terminal stream checks. A failed or
partial response is never stored as a completed answer. Streams have a bounded
coalescing queue; disconnect does not cancel the producer or refund uncertain
usage. Actual response quality and account availability still require review.

The existing PostgreSQL advisory lock and ProviderLease ledger now have an
explicit `groq_free` lane. Free reservations never change paid DailyUsage or
ProviderDailyUsage. All calls share the existing physical concurrency ceiling;
a bounded free sublimit leaves a protected floor for paid Chat/Work. Per-account
free concurrency, organization RPM/RPD/TPM/TPD and account RPD use durable quota
windows. Current and previous windows are counted conservatively to cover rolling
limits; this can keep a minute/day allowance closed longer than a provider's own
reset. It intentionally does not promise maximum utilization of a free plan.

Known consistent total usage can settle a reservation. Conflicting or invalid
terminal/trailer usage is untrusted even when the visible answer is valid, so it
never earns a quota refund. Unknown/failed usage remains fully charged; request
counts are never refunded. Admission captures its time after obtaining the shared
lock, so waiting across a window boundary cannot charge an old bucket or shorten
a new lease. The lease key stays
logical-message/attempt based, with no provider in its uniqueness. A durable
route cooldown bounds repeated provider failures across replicas. It closes
only the free route and does not call or debit the paid provider.

## Execution coverage

| Entry point | Admission / execution boundary |
| --- | --- |
| Free/Premium ordinary and SSE Chat | Shared prepared claim; local entitlement recheck; isolated provider lease |
| Conversation task briefs and dispatch | Proposal planner and direct AgentRun creation guards |
| Direct tasks and research | Task creation, outbox dispatch, worker phases, search/model reservation |
| Agent runs / planner / child tools | Creation, outbox dispatch, planner reservation, child/tool admission |
| Goals and schedules | Goal create/edit/resume/run; automation create/edit/resume and every occurrence profile |
| Reminder / meeting / deadline / connected / buffered occurrences | Existing occurrence ledger and worker admission, including non-model reminder effects |
| Fly / sandbox / browser | Proposal, execution, repair, session/command admission and worker claims |
| Projects / files / memory | Service mutations and explicit API Work access; retained owner reads/deletion remain |
| Connector grants / OAuth / connected reads | Grant/connection/subscription/sync and live external access guards |
| Actions / proposals / transactions | Preparation, approval, promotion, binding, reservation and queued execution guards |
| Writing AI / automatic checks | Authenticated request context and fresh policy check immediately before provider dispatch, including queued jobs |

Guards complement existing ownership, grants, approval, source-currentness,
capability and budget checks. They do not replace any of them. Replay-capable
services check stored immutable bindings before authorizing a new allocation.
Pure readback/cleanup routes do not use a blanket paid-only identity dependency.
The endpoint-to-service-to-worker mapping and the retained-operation exceptions
are recorded in [CHAT_ACCESS_COVERAGE.md](CHAT_ACCESS_COVERAGE.md).

UNKNOWN pre-dispatch task/Agent work remains queued with bounded leases/deadlines.
Automation UNKNOWN uses the existing occurrence ledger and bounded recovery/catch-
up behavior. When a worker or reconciler observes a confirmed FREE decision, it
pauses the active schedule persistently; a later upgrade does not resume that
schedule or replay its backlog. The owner must use existing explicit resume
controls. The projection stores the latest authoritative state: a FREE-to-PAID
interval entirely between checks is not a separate durable cutoff, and publishing
an entitlement does not synchronously fan out cancellation to every resource.
Already dispatched work can settle its result; new planner/tool/child/external
mutation admissions recheck paid access.

Generated code drafts and memory suggestions from an already admitted paid model
call can be retained for owner review after a downgrade. A durable, server-authored
planner admission checkpoint binds that inert settlement to the owner, run, call
and purpose; memory suggestions also match the persisted decision. A client field
cannot authorize this path. Approval, accepted memory and execution still require
fresh paid access, and existing cancellation/deadline/source checks still apply.

## Schema, runtime identity and qualification

Migration `0074_chat_access_and_capacity` is additive: entitlement projection,
message provenance, lease lane/receipt, quota/cooldown tables, and immutable
worker access-policy fingerprint. Existing rows have legacy defaults and no
inferred entitlement. Account erasure removes owner-specific new records while
retaining anonymous organization cost counters. Destructive migration downgrade
is intentionally refused; operational rollback retains receipts.

Strict runtime v3 keys/hash remain unchanged. New Work-policy enablement, resolver
binding and freshness are separately hashed in worker registrations and checked
at dispatcher claims. Old/mixed/missing/stale worker attestations fail access
qualification. Worker policy cannot be changed in place; drain and replace the
worker. API-only Groq credentials/settings and individual plans do not enter the
legacy worker fingerprint.

An authenticated opt-in `/api/v1/runtime-manifest?chat_access_policy=true` extension
binds Chat/Work policy to the exact source, build, schema and worker fleet. It does
not weaken strict v3 validation. `scripts/chat_access_qualification.py` validates
a versioned bundle with reviewed entitlement mapping, provider billing, data,
language quality, mixed-load isolation and rollback evidence, all bound to the
same runtime digest. It checks evidence completeness and binding; it cannot
itself establish the truth of an account's billing setting or human review.
It never enables flags or claims activation.

## Rollout and rollback

All new switches in `.env.coworker.example` default off. Approved organization
quota limits default to zero, which closes Free Chat. Missing Groq keys or invalid
optional free settings close only that route; they do not crash paid services.

Before activation, require the trusted projection writer/status mapping, approved
actual free provider account without paid overflow, model/data review, exact
schema/build/policy/fleet evidence, real PostgreSQL concurrency results, and
measured paid-service isolation. Measure paid admission/first-token latency, Work
admission, error rates, DB lock/pool pressure, active streams and process CPU/
memory with free traffic idle, saturated, timed out and disconnected. Agree the
acceptance budget from those measurements. Mocked tests are not production
performance or language-quality qualification. Database/storage/network/support
still cost resources; this is not a zero-total-cost or zero-slowdown guarantee.

Preferred partial rollback closes `SHUDDHO_FREE_CHAT_ADMISSION_ENABLED` while
keeping access enforcement and paid routing operational. In-flight producers
retain captured routes and settle the same durable claims. Inspect generating
ConversationMessage receipts and ProviderLease rows across all replicas; do not
use one process's stream task set as drain evidence.

If tier routing is disabled while access enforcement remains enabled, free-mode
requests are unavailable and unpaid callers cannot fall into the legacy paid
route. Full rollback to old code requires closing affected new admission first,
draining/terminally interrupting durable claims, and proving no free account can
reach legacy paid execution before reopening. Keep receipts/history/schema.

## Verification status

The single PR/task note records exact local results and exact-head CI. Local
transport tests use mock HTTP transports and injected authoritative receipts.
No live inference, credential/billing change, deployment, merge or activation is
performed by this implementation task. Real PostgreSQL tests are mandatory in
the repository's existing CI PostgreSQL jobs. The local execution host blocks
server sockets, so local SQLite results are not claimed as PostgreSQL evidence.
