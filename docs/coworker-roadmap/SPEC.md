# Coworker evolution specification

## Outcome

Present one continuous Shuddho coworker that remembers authorized project context,
tracks goals, resumes bounded work, produces inspectable artifacts, schedules useful
work and prepares consequential actions for exact human approval.

## Multilingual personal agent and Coworker

A user can delegate a task now or give Rukh an ongoing responsibility. For example,
a user can ask in Arabic for a Spanish project briefing every Monday, using only
the selected documents. They can later open that briefing in the original
conversation, ask in English for a change, or pause future briefings. This is a
target user journey. Hosted acceptance requires evidence for each step.

| User action | Existing component and responsibility |
| --- | --- |
| Ask, clarify or switch language | Coworker conversation retains the original instruction. The reviewed brief identifies the requested deliverable, output language and versioned sources. A language switch alone grants no new access. |
| Delegate ongoing work | The personal goal owns the objective, owner, budget and allowed resources. An approved automation binds the schedule, timezone, output language, pause state and read scope. Each valid occurrence can admit one bounded run. |
| Do the work | Temporal resumes durable work. Runtime v3 selects enabled, registered tools for private document generation and brokered browser reads. Writing opens eligible outputs for revision. Fly handles coding through its own reviewed repository and isolated execution workflow. |
| Return, revise or act | The originating conversation links the verified private artifact. External sends, reservations and other consequential operations use their existing exact preview and approval. An uncertain outcome goes through reconciliation. |

Keep interaction language, source language and requested output language distinct.
Preserve original text alongside source/version references. A task-specific language
choice takes precedence over the run default. When the desired language is unclear,
show the choice in the reviewed brief before admitting work. Keep UI translation,
intent routing and generated-output quality as separate acceptance criteria.
When language or phrasing makes intent uncertain, the target behavior is a
clarifying question in the user's interaction language. Tool names, ownership
checks, approval bindings and execution identifiers stay server-owned across
languages. An English follow-up can revise a Spanish artifact without changing
its approved output language unless the user requests that change.

For each language and workflow offered for release, exercise the same intent,
clarification, cancellation and approval boundaries. Include mixed-language turns,
right-to-left text and regional tags. Have fluent reviewers assess delivered content
and source fidelity. Measure elapsed time and tokens or cost per accepted result.
Protected Bangla and English pilot cases remain an initial evaluation cohort within
this multilingual product. Additional release claims require their own evidence.

## Preserve

Preserve the free multilingual/Bangla writing experience, local fallback engines,
explicit provider diagnostics, backend-only DeepSeek credentials and configurable
model, and explicit Gemma rollback. Do not select a provider silently.

Preserve PostgreSQL application/approval records, Temporal durable execution and old
history compatibility, private object storage, the existing ExternalAction ledger,
owner-bound context, permission gateway and credential broker.

## Durable conversation contract

Create owner-scoped conversations/messages with an explicit client request key and
payload fingerprint. One request identity admits at most one dispatch. Identical replay
returns the same message and linked task/run/action; changed input conflicts.

Store references to existing goals/tasks/runs/actions/artifacts rather than duplicate
their state. Concurrent independent messages can link separate runs. Steering/cancel
targets an explicit run and expected revision; late observations cannot undo cancellation.
SSE/polling uses durable cursors; reconnect never dispatches work.

Accepting an automation or approving a mutation requires a deterministic UI/API control.
A natural-language "yes" in unrelated chat, source document or retrieved memory grants
no execution authority.

## Context and files

Maintain owner/resource/version/provenance/checksum/deletion linkage for selected files.
Start with existing document/artifact records; introduce a logical workspace manifest
only for relationships/versioning those records do not support. Do not build a second
filesystem truth store.

Conversation context is bounded and purpose-authorized. Recheck revoked/deleted
sources at use. Inferred facts remain reviewable memory proposals. Memory conveys no
permission. Distinguish source observations from user instructions and model inference.

## Reasoning and tools

Reuse Runtime v3's observe -> decide -> execute -> verify cycle. Validate typed decisions;
only verified outputs/receipts can support completion. Keep model/account/run capacity
reservations and exact versioned tool metadata.

Add a read-only brokered browser tool first; a browser click never authorizes purchase/send.
Generated Python must become a stored immutable code proposal, show the source/inputs/
limits/destinations to the user, and execute only that reviewed hash in isolated compute.
Keep the existing exact-user-supplied Python path compatible. Generating a skill or tool
inside the sandbox does not register it as trusted production authority.

Code/browser workers have no production secrets, host filesystem, container socket or
cross-owner access; enforce resource, network and cleanup limits outside generated code.

## Proactivity and transactions

Reuse the existing scheduler, occurrence dedupe, connector ingestion and notification
ledger. Require consent, quiet hours, expiry, overlap policy, bounded catch-up, source
freshness and kill-switch checks at admission and before paid/mutating work.

Use exactly one approved execution identity and existing external-action claim. Bind
owner, counterparty/destination, amount/currency, terms, source revision, expiry, preview
hash and provider/operation. Changed terms invalidate approval.

Classify uncertainty after possible provider dispatch. Reconcile read-only receipts;
never blindly reclaim an uncertain mutation. Shopping/travel require concrete registered
providers and a user-present hosted handoff; handoff creation is not booking/purchase
success. Provider confirmation needs exact receipt validation.

## Qualification

Separate statuses: planned, implemented, repository-verified, staging-verified,
production-qualified and activated. A status change carries exact revision and evidence.
CI provides diagnostic test results with the relevant dependencies. Under the
owner's 26 December 2026 policy, no CI check, completed run or successful result
is required for merging or staging source validation. Record failures, skips and
unrun tests accurately; optional CI does not turn them into verification evidence.

Define all 16 Phase 11 outcomes in ROADMAP.md. Prove dispatch/recovery through actual
public API, PostgreSQL, Temporal and process interruption where relevant. Pure model
or ORM mocks are not deployment proof.

Use existing stricter quality thresholds. Proposed pilot target: at least 90% human-
accepted outcomes for the selected workflows, with counts and per-language results.
Zero observed cross-owner access, unauthorized mutations, secret exposure and duplicate
approved mutations in the qualification suite. Define 99.9% availability separately and
measure over an operated window; do not certify it from CI or chaos cases.

## Authorization scope

This request authorizes the roadmap, reusable engineering skill, coding instructions and
reviewable repository setup. It does not activate production, broaden financial authority,
create paid infrastructure, send messages or execute purchases. Future execution must
follow the concrete task's authorized scope and current release contract.

