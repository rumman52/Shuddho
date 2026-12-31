# Rukh Chat access and provider routing

## Product contract

This feature is additive and default-off. It preserves the existing application,
DeepSeek/Gemma legacy configuration, conversations, user records, Temporal
workflows, storage, approvals, and cleanup paths.

| Fresh authoritative plan | Free Chat | Premium Chat | New Coworker/Work |
| --- | --- | --- | --- |
| FREE | Groq, Gemini or OpenRouter within allowance | Denied | Denied |
| PAID | Same free routes and allowance | DeepSeek or Grok | DeepSeek only |
| UNKNOWN / stale / absent | No new inference | No new inference | No new execution |

Stored owner-authorized replies and retained Work outputs remain readable.
Cancellation, pause, revocation, disconnection, deletion and reconciliation stay
available. Anonymous/local deterministic Bangla writing remains available.
Writing AI review uses the same paid authorization boundary.

## Set up the free Render staging service

Keep the existing Free web service `shuddho-api-staging` and the colocated Python
worker. Keep the dedicated worker suspended. Use the existing staging supervisor,
database, auth, Temporal and storage bindings. No additional service or schema
migration is needed on an installation already at `0075_document_lifecycle`.

### Server credentials

Add credentials in **Render → shuddho-api-staging → Environment**. Enter just the
secret value. Keep keys out of Vercel, client code, source control and logs.
The names also appear in the [server example](../../.env.coworker.example).

| Route | Server secret | Additional setting | Fixed model or router |
| --- | --- | --- | --- |
| Free Chat | `GROQ_API_KEY` | `SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED=true` | `openai/gpt-oss-20b` |
| Free Chat | `GEMINI_FREE_API_KEY` | `SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED=true` | `gemini-3.1-flash-lite` |
| Free Chat | `OPENROUTER_API_KEY` | `SHUDDHO_OPENROUTER_FREE_ACCOUNT_VERIFIED=true` | `openrouter/free` with zero price limits |
| Premium Chat and paid Work | `DEEPSEEK_API_KEY` | `SHUDDHO_LLM_PROVIDER=deepseek` | Existing `DEEPSEEK_MODEL` |
| Premium Chat only | `XAI_API_KEY` | `SHUDDHO_GROK_PREMIUM_ENABLED=true` | `grok-4.7` |

Each free provider needs a dedicated account or project with paid overflow
disabled. Confirm quota, model availability, data handling and user eligibility
before setting its verification flag. The flag records an operator decision.
The server cannot verify billing from a key. Keep Gemini separate from the
legacy `GOOGLE_API_KEY`. OpenRouter can choose different downstream models.
Set an account spending limit for each paid provider, including reasoning usage.
Replace a rejected DeepSeek key in Render. Grok cannot rescue a rejected Work run.

### Free-only staging

With `SHUDDHO_ENTITLEMENT_SOURCE=staging-free` and version `v1`, the authenticated
staging cohort can use plain Free Chat. Enable access policy, tier routing and
free admission. Use only the verified free routes in the table above. No paid
identity or paid provider credentials are required for this mode. To check the
pool, send one small synthetic message per healthy route within the shared
limits. Check each saved routing receipt and confirm paid usage stays unchanged.
Do not force cooldowns or replay a dispatched request to test another route.
For Groq in this mode and for OpenRouter, the server validates one complete
JSON reply before forwarding visible text over the browser's event stream.
Gemini streams request a final token count with `stream_options.include_usage`.
An absent or inconsistent count leaves the original reservation in place.

### Choosing a free model

For accounts allowed to use Free Chat, `GET /api/v1/me` also returns a
`free_chat` object with `models`, `daily_limit`, `daily_remaining` and
`reset_at`. The list contains only configured, healthy free routes. The
remaining count is bounded by the account and service allowances. The minute,
token, concurrency and provider limits can still reject a request before the
displayed count reaches zero. Changing the model never resets a counter.

In a normal or streaming reply, omit `free_model` for automatic selection or
send `reply_mode` set to `free` with a single listed alias (`gemini`,
`openrouter` or `groq`). An unavailable selection fails before inference.
OpenRouter Free chooses its underlying model within the existing zero-price
ceiling. The request cannot set a key, endpoint, vendor model ID or price.
A replay returns the stored answer even if the current selection changed.
Clients using an older profile retain automatic selection.

When the free pilot rotates providers automatically, it prefers routes that
have been clear of cooldown for at least one hour. If every available route
recently recovered, rotation uses all routes currently out of cooldown.
Explicit selection and the model list use the normal cooldown. An upstream
HTTP 429 counts as one request. The failure explains this to the user. No
message is sent twice and the server keeps uncertain token reservations.

On touch devices, Chat and Work select the draft mode even when the startup
reads fail. Switching modes makes no request. Sending still requires current
access, a loaded conversation list and the applicable server checks.

### Rejected Free Chat credentials

The staging API checks a verified Groq key at startup without generating a reply.
An HTTP 401 or 403 on that catalog check excludes Groq for this boot. Keep
`SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED=false` for a deliberate opt-out across boots.
Gemini and OpenRouter can operate independently. Grok uses the separate xAI
credential and remains premium-only.

If a Free Chat endpoint returns HTTP 401 before generation, the server saves the
failure and excludes that provider for the lifetime of the reply service. A new
message can use a different verified free route. If none remain, admission stops
before claiming the message or reserving tokens. An existing failed message is
never automatically sent again. Other replicas still observe the shared cooldown.
After correcting a key privately, reload the API with the new settings. Check
one fresh synthetic reply after the cooldown and confirm that a free route was
used. Do not clear quota rows, retry prior messages or enable paid fallback.

### Two test accounts and one shared slot

Use two approved disposable accounts in the staging identity project. Use
their existing `cw_accounts.id` values (the 64-character account IDs returned
by authenticated `/api/v1/me` for authorized cohort members). Keep the IDs private.
Set the same mapping and expiry on the API and worker. The colocated launcher
already shares the environment. Use a short future UTC deadline, replace the
angle-bracket values and lower the example quota caps to the most restrictive
verified limits across enabled providers.

```dotenv
SHUDDHO_ACCESS_POLICY_ENABLED=true
SHUDDHO_CHAT_TIER_ROUTING_ENABLED=true
SHUDDHO_CONVERSATIONS_ENABLED=true
SHUDDHO_CONVERSATION_REPLIES_ENABLED=true
SHUDDHO_ENTITLEMENT_SOURCE=staging-cohort
SHUDDHO_ENTITLEMENT_SOURCE_VERSION=v1
SHUDDHO_STAGING_FREE_ACCOUNT_ID=<free-account-id>
SHUDDHO_STAGING_PAID_ACCOUNT_ID=<paid-account-id>
SHUDDHO_STAGING_PLANS_EXPIRE_AT=<YYYY-MM-DDTHH:MM:SSZ>
SHUDDHO_COWORKER_COHORT_ENFORCED=true
SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS=<free-account-id>,<paid-account-id>
SHUDDHO_COWORKER_ENV=staging
SHUDDHO_COMPETITION_COLOCATED_WORKER=true
SHUDDHO_PROVIDER_MAX_CONCURRENT_CALLS=1
SHUDDHO_PROVIDER_MAX_CONCURRENT_PER_WORKSPACE=1
SHUDDHO_FREE_CHAT_MAX_CONCURRENT_CALLS=1
SHUDDHO_FREE_CHAT_MAX_CONCURRENT_PER_ACCOUNT=1
SHUDDHO_FREE_CHAT_PAID_RESERVED_CALLS=0
SHUDDHO_FREE_CHAT_RPM=2
SHUDDHO_FREE_CHAT_RPD=12
SHUDDHO_FREE_CHAT_TPM=16000
SHUDDHO_FREE_CHAT_TPD=80000
SHUDDHO_FREE_CHAT_ACCOUNT_RPD=6
SHUDDHO_FREE_CHAT_ADMISSION_ENABLED=true
SHUDDHO_PREMIUM_CHAT_PRIMARY=deepseek
```

These are routing overrides for an existing staging setup. Retain the Work
services, Agent runtime, intelligent planner and runtime v3 settings required by
the existing Work composer. Keep task/run concurrency at one and external actions
off. Changing the cohort restricts access for everyone outside the two IDs,
including users of any live site sharing this backend. Coordinate the test window
before changing it. Use the existing `vercel.staging.json` preview configuration
for the same-origin `/backend` route. Keep production deployment settings separate.

The staging resolver checks the issuer, subject, owner, cohort and absolute
deadline. It issues decisions for up to 300 seconds and never writes a plan.
An existing projection row, a mismatch or expiry yields UNKNOWN. This mode is
excluded from release qualification. For real accounts, use the existing trusted
projection writer described below. Avoid combining sources in the same test.

In this staging configuration only, Free Chat can take the single idle slot.
Queued or running unexpired Work has priority over new free requests. A busy
slot returns 429 without a new claim. In-flight replies run to completion.
A free reply can delay Premium Chat until the slot is released. The free service
can sleep and its colocated worker cannot provide continuous background execution.

### Check the preview

1. Confirm the deployed revision and `/health/worker`. Inspect authenticated
   `/api/v1/runtime-manifest?chat_access_policy=true` for configured routes and
   worker readiness. A configured key still needs a real provider check.
2. Check `/api/v1/me` for each user. Free gets only free replies and no Work.
   Paid gets both reply modes and Work when DeepSeek is configured.
3. With synthetic text, check Bangla Free Chat, Premium Chat and a reviewed
   document task without external actions. Inspect saved output. Check for
   a typed 403 on a Free user's Premium or Work request. Verify a repeat read
   of a saved message issues no second provider call.
4. To test individual routes, enable one verified free provider at a time, or
   select `SHUDDHO_PREMIUM_CHAT_PRIMARY=grok` for the paid chat test. Restore
   the normal settings and remove temporary grants when testing finishes.
   Leave access enforcement on while switching back to the trusted source.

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

Each free adapter and Grok use a fixed HTTPS endpoint, an allowlisted model, backend
credential, no tools, no redirects, no automatic retries, no reasoning output,
bounded bytes/output/deadline, and strict terminal stream checks. A failed or
partial response is never stored as a completed answer. Streams have a bounded
coalescing queue; disconnect does not cancel the producer or refund uncertain
usage. Actual response quality and account availability still require review.

The existing PostgreSQL advisory lock and ProviderLease ledger now have an
explicit `groq_free` lane. Free reservations never change paid DailyUsage or
ProviderDailyUsage. All calls share the existing physical concurrency ceiling;
outside the single-slot staging exception, a free sublimit protects paid capacity. Per-account
free concurrency, organization RPM/RPD/TPM/TPD and account RPD use durable quota
windows. Daily request and token allowances reset at 00:00 UTC. Prior daily
rows stay available for settlement and retention. The current and previous
minute are both counted to guard against bursts, even at midnight. Upstream
providers can have different reset times and may still rate limit requests.

Known consistent total usage can settle a reservation. Conflicting or invalid
terminal/trailer usage is untrusted even when the visible answer is valid, so it
never earns a quota refund. An explicit HTTP 401 releases only that attempt's
token reservation. The request still counts. Timeouts, HTTP 403 or 429, malformed
responses and other uncertain failures retain their full reservations. An error
code in a response body cannot trigger a refund. Admission captures its time after obtaining the shared
lock, so waiting across a window boundary cannot charge an old bucket or shorten
a new lease. The lease key stays
logical-message/attempt based, with no provider in its uniqueness. A durable
route cooldown bounds repeated provider failures across replicas. For a new
message in `staging-free`, the service rotates through healthy verified routes
(Groq, Gemini, OpenRouter) using the shared UTC day's admission count. Other
modes keep ordered free selection or the configured premium primary followed by
its paid alternate. A dispatched message never moves to another provider. The API
keeps all free traffic on the shared quota ledger even when the provider changes.
Work always uses its existing DeepSeek adapter.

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
worker. API-only Chat credentials/settings and individual plans do not enter the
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
quota limits default to zero, which closes Free Chat. Missing provider keys or invalid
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
performed by this implementation task. Use a disposable PostgreSQL database for concurrency tests. These tests clear
capacity tables and must never run against staging or customer data.
