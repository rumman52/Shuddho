# UI-01 — Complete the audited frontend journeys

- Objective and user-visible behavior: Complete the authentication, navigation, document history/recovery, and plugin entry gaps identified in the 26 December frontend audit. Keep this user-authorized work in one pull request.
- Dependency tasks and current evidence: Main already contains Supabase authentication, shared workspace routing, document/version storage, source ownership checks, and provider connection foundations. The public sign-in entry currently reports unavailable authentication configuration.
- Base branch/SHA: main / 84df1925aa431c5fa259ccb08b080aa5cb6d6d27.
- Work branch/PR: `work/rukh-ui-completion-20261226`; [PR #1227](https://github.com/rumman52/Shuddho/pull/1227). All implementation and verification updates stay in this PR.
- Existing interfaces to reuse: CoworkerGate, shared @rukh/auth, CoworkerClient, Document/DocumentVersion, existing private storage and provider connection services.
- Exact files to create/modify: Authentication gate/entry/styles/tests; route helpers and tests; Writing Assistant library and document API/client tests; additive schema migration only where existing document state is insufficient; plugin catalog/connection UI and tests; deployment validation/documentation.
- New interface signatures / schema and compatibility: Additive `0075_document_lifecycle` follows `0074_chat_access_and_capacity`. Adds document Trash timestamp/revision, version creation/publication/base/restore bindings, and owner-scoped operation receipts. Existing permanent `DELETE /documents/{id}` remains permanent. Version 1 upload retries keep their original identity after later saves; existing reads select the latest published revision and never substitute older content for a revoked/expired current revision.
- Acceptance scenarios and assertions: Email and Google entry, signup confirmation/resend, password reset/recovery/expired links, safe intended-route returns, desktop/mobile layout, persistent document versions, recoverable Trash, correct connector availability, accessible policy links, meaningful regression tests.
- Reproduction / initial failure: Public Sign in displays a configuration error. Auth URLs resolve to the directory. Signup/recovery have notices but incomplete dedicated states. History and Trash show unavailable placeholders.
- Expected failure outcomes: Configuration/provider errors remain actionable and honest; unknown/missing data does not create success state; users cannot access another account's documents or history.
- Tests and required CI commands: Targeted frontend tests, type checks/builds, document lifecycle backend/API/migration tests, applicable browser qualification, and exact PR-head CI.
- Secrets / owner / grant / approval / egress boundaries: Reuse existing identity and authorization checks. No service-role credentials in browser bundles. No fabricated provider connection or legal-policy claims.
- Budget / timeout / cancellation / revocation behavior: Version creation uses current paid-work admission, upload/account storage limits, an expected base version and a stable request key. Trash transitions use both expected version and lifecycle revision. Active tasks/agents block Trash; restoring retained content cannot extend its expiry. Browser reads/downloads remain bounded and authenticated. Owner/view changes abort private reads and suppress late results.
- Default-off gate and rollback: Preserve existing backend capability gates; additive migration where necessary. No production activation as a side effect of this PR.
- External prerequisites: Existing Vercel/Supabase settings and provider credentials; current Figma frames; published policy destinations where not already present.
- Out of scope: Rebuilding deliberately retired Web Editor screens, unrelated core-agent/qualification PRs, merging the PR, paid provisioning, production rollout, external messages or transactions.

## Completion evidence

| Level | Status | Exact revision / evidence |
| --- | --- | --- |
| Implemented | Yes | Auth routes/forms, destination continuity, supported plugin setup, document lifecycle API/SQL/UI, configuration checks and policy routes |
| Repository-verified | Local tests/build passed; exact-head CI pending | Commands and evidence below; final exact-head results are recorded on PR #1227 |
| Staging-verified | Pending | Hosted connections unavailable in this session |
| Production-qualified | Pending | |
| Activated | No | |

- Test pass/fail/skip counts at initial implementation publication: Full web suite 497 passed; auth-focused suite 32 passed; final Writing suite 76 passed (including persistence/reload/account guards); lifecycle backend suite 28 passed; existing Writing backend suite 22 passed; broad Coworker/retention suite 157 passed (run began before the final cross-writer fixes; those are covered by the final lifecycle suite); schema/head/access/release/backup suite 313 passed / 7 prerequisite skips; targeted outdated-schema rejection 9 passed; worker registration and dual-parent migration slice 20 passed / 3 PostgreSQL prerequisite skips. All three app production builds passed, and final persistence TypeScript checks passed. Exact-head build/browser results are recorded in PR verification updates.
- Exact-head CI links: PR #1227 check runs are authoritative for the final source revision. Local browser launch was blocked before execution: the installed Chromium wrapper references an absent binary. New authentication and Writing lifecycle browser scenarios are included in mandatory CI; local static checks are not presented as browser execution proof.
- Review findings and resolution: Added stale-session-restore fencing, same-owner token-refresh preservation, explicit recovery-event authority, owner-change recovery invalidation, canceled lifecycle control recovery, expiry-aware action availability, immutable history reads, lost-response replay keys, and legacy version-1 upload retry preservation. Project-scope/Fly/retention consumers retain published identity across unfinished saves and older writers. Copy persistence checks current metadata and does not rely on a truncated manifest to verify accepted uploads. All three app builds reject supplied invalid/private auth settings before bundling; manifest flags match Vite resolution. Current schema guards retain historical ancestry and require the new head; no receipt, ownership or no-skip gate was weakened.
- Residual risks: Hosted authentication/provider activation, live policy destinations and current Figma canvas verification remain external prerequisites. Notion and Slack have no server-side integrations; their UI truthfully offers manual Files input. Production configuration and live sessions have not been changed by this PR.
- Next exact action: Complete exact-head CI on this same PR, then review it for release. Merging, hosted migration and production activation are separate actions.

### CI compatibility follow-up

The first published implementation passed the frontend job and real Chromium qualification: Writing 10/10, authentication 8/8, delayed-auth mobile navigation 2/2 and the browser-worker boundary 3/3. The core Python run found two existing context/memory revocation tests failing because the shared idle guard had unintentionally extended permanent DELETE's historical Task-only restriction to active Agent runs. The follow-up preserves the original Task-only permanent-delete boundary and keeps the stricter Task-and-Agent guard on the new Trash transition. Existing source-invalidation tests are unchanged. The complete lifecycle suite, both original failing context tests and the original active-Task delete guard passed together: 31/31. The final-head CI result remains recorded on PR #1227.

A subsequent Chromium run exposed a narrow-screen feedback issue: the 560px action-row rule prevented wrapping while status/error messages requested a full-width flex row. Depending on loaded font widths, the save confirmation could collapse to zero width. Mobile actions now wrap and feedback has a nonshrinking full-width row. The regression waits for fonts, requires the live status to be visible, and checks its geometry stays inside the viewport; the timeout is unchanged. Final-head Chromium results on the PR verify this correction.

## User-visible changes

### Account access

`/login`, `/signin`, `/signup`, `/verify-email`, `/forgot-password`, `/reset-password` and `/auth/callback` reach the account interface. Registration includes matching passwords, Google entry, inbox confirmation and resend cooldown. Recovery requires the identity provider's recovery event; expired/invalid links offer a fresh email flow. Password visibility controls sit inside their fields. Layouts adapt below 900px with usable mobile inputs and controls.

The shared return helper accepts supported same-origin workspace destinations and resource references, preserves selected tools/project/conversation context, and drops unknown parameters, fragments and external destinations. Forms remain visible with disabled submissions when public auth settings are unavailable. This is a diagnostic state, not a claim that a deployed identity service is configured.

`/terms` and `/privacy` have accessible routes. Operators can supply HTTPS `VITE_TERMS_URL` and `VITE_PRIVACY_URL` destinations. Without them, the pages explicitly explain that published policies have not been supplied; this PR does not invent legal agreement or privacy claims.

### Writing history and Trash

Documents now link to version history. The history panel lists the saved revisions, identifies the current version, previews retained TXT content, downloads the selected immutable version and restores an earlier revision as a new version. An opened TXT source or saved copy can be edited with the explicit **Save new version** action; **Save to workspace** retains the existing separate-copy workflow. Lost-save retries preserve their operation identity across reloads.

Moving a document to Trash is reversible while its content is retained. Trash displays removal and expiry information and exposes restore. It never revives old permanent-deletion tombstones or expired/revoked content. The UI follows backend capability markers, and does not quietly replace disabled Trash with permanent deletion. Free/local writing remains available; creating new uploaded/restored versions still requires the existing work entitlement. Restoring the visibility of a retained trashed document does not create new paid work.

New API contracts:

| Route | Purpose and binding |
| --- | --- |
| `GET /documents/{id}/versions` | Owner-scoped version metadata, newest first |
| `POST /documents/{id}/versions` | Reserve a revision with upload metadata, expected version and `Idempotency-Key` |
| `PUT /documents/{id}/versions/{version_id}/content` | Upload exact reserved bytes |
| `GET /documents/{id}/versions/{version_id}/content` | Read retained immutable bytes |
| `POST /documents/{id}/versions/{version_id}/restore` | Restore retained verified bytes with expected current version and request key |
| `GET /documents/trash` | Owner-scoped recoverable tombstone metadata |
| `POST /documents/{id}/trash` | Move to Trash with expected current version/revision and request key |
| `POST /documents/{id}/restore` | Restore visibility with the same concurrency bindings |

Source metadata includes `version`, `current_version`, `revision`, `expires_at`, `trashed_at` and `restorable`. Runtime-manifest editor support reports `document_versions` / `document_trash`. No raw storage credentials or object keys are exposed in the new metadata responses.

### Plugin entry paths

Supported provider cards now select and focus the relevant existing connection control without changing an unfinished action draft or starting authorization. GitHub availability is read independently and its setup link opens the existing Fly repository section, preserving a validated owned project. Empty searches and failed availability reads have recovery controls. Google Drive copy describes the service's actual approved sharing capability. Notion and Slack remain explicitly unavailable until real provider adapters are implemented.

## Deployment configuration and verification

These are release instructions, not actions performed by this PR.

1. Set the public browser `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` in the intended hosting environment and rebuild every deployed Vite app. Use the public publishable/anon key only. Public runtime configuration cannot be repaired by setting backend-only secrets after a Vite build. `VITE_REQUIRE_AUTH_CONFIG=true` makes the requirement explicit; production Vercel builds require auth unless Coworker is deliberately disabled.
2. In the existing Supabase project, enable the intended email/provider flows and configure the application origin plus the actual auth callback, confirmation, recovery and allowlisted return paths. Email delivery and a real sign-in/recovery round trip must be verified with the deployment's identity service. No live email or Google authorization was sent by the test fixtures.
3. Apply the reviewed migration using the existing backend migration process, then run `python -m services.coworker.migrate --check`. The expected head is `0075_document_lifecycle`. Migration does not enable the feature by itself. Set backend `SHUDDHO_DOCUMENT_LIFECYCLE_ENABLED=true` only in the intended qualified environment; the default remains false. The UI reads capability support from the backend.
4. Retained general uploads keep the existing one-hour window. This change does not promise long-term document or Trash storage. If the product requires longer retention, that needs an explicit storage/retention policy change and its own review.
5. Provide the service's reviewed HTTPS policy URLs and verify existing provider configuration. GitHub setup relies on the existing GitHub App backend; Notion/Slack require new integrations, not only environment variables.
6. Verify desktop/mobile signup, signin, confirmation/resend, recovery, selected-tool return, version save/preview/restore and Trash restore against the real deployed services before labeling the release activated.

Rollback keeps the additive schema and receipts, sets `SHUDDHO_DOCUMENT_LIFECYCLE_ENABLED=false`, and redeploys reviewed application code. The migration deliberately refuses destructive downgrade. Existing content identities, quota accounting and deletion evidence must be preserved.
