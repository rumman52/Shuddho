# Rukh frontend-to-backend integration | PR #1228

## Authentication and deployment audit, 26 December 2026, Asia/Dhaka

### Baseline and decision

The checkout started clean. The default branch `main` was `7e73a1fa7967156a67c3a6c19137128a49a95eda`, the merge of #1227. The existing open #1228 already contained it at `1941179d540b35c1931b6304c9ae3e52b57a3300`. This update continues that branch. Earlier preview and CI reports in this note describe other revisions. GitHub Actions on the resulting commit are the source for its current checks.

The login implementation exists. The public frontend runs a commit before that merge. A separate build configuration failure disables account access. Both deployed APIs also lack the expected account endpoint. Correcting the UI alone cannot restore authenticated work.

| Read-only observation | Result |
| --- | --- |
| Production frontend | `bbde4863695175416febcb6988dc4ce499d40686`. The v1 manifest enables Coworker, disables Microsoft actions and omits the auth flag. At `/login` Chromium showed the directory and zero email fields. Coworker displayed the configuration warning. On that source the default route maps to home. Both arguments to the Supabase factory in the served Coworker bundle compiled to undefined. |
| Production API | `1f6dae72e1de6f38ec4d9cf60180d856dbecb403`. Health and version returned 200. Direct and proxied anonymous `/api/v1/me` returned 404. The service environment inventory lacked the Coworker mount, database and issuer/audience names. Its source mounts the router only when explicitly enabled. |
| Protected preview | `646e23b8c587ac963aae3c8bec8933612117b47f`. The observed preview had a configured public pair, Coworker enabled and Microsoft actions disabled. The login URL returned 200. Its proxy identified the staging API and the profile returned 404. Configuration shape alone cannot prove provider validity. |
| Staging API | `0e0b662fad0a02817a79a4514abba8f94e0ad022`. Health and version returned 200. The anonymous profile returned 404. Mount, issuer, audience and colocated-worker setting names existed. Effective values and a working worker were unverified. Both Render services were manually deployed. No separate worker was visible. |
| Browser origins | Direct authorization preflights from the branded origin and the observed protected preview to their respective APIs returned 400 without an allow-origin response. The old builds omit these origins by default. The candidate includes the branded origin and retains scoped CORS. The working same-origin rewrites do not explain the missing route. |
| Hosted identity | Only the staging Supabase project was visible. Its public Auth settings enabled email and registration, required confirmation and disabled Google. The public signing key used ES256. Google credentials, callback allowlists, Site URL, password policy and mail delivery remain unverified. |
| Hosted schema | The staging revision was `0070` with accounts, workspaces and documents, without the newer entitlement and lifecycle schema. Zero worker registrations were recorded. Browser roles could read zero of 84 tables. The candidate application role had no schema CREATE, elevated role flags or TRUNCATE, TRIGGER or REFERENCES grants. Runtime connection identity and production schema remain unverified. |

The production Vercel project was outside the connected team's visible projects. Production, Preview and Development dashboard variables cannot be inferred from the current build. The historical missing-secret report needs a fresh protected-environment check. A disabled or omitted router is consistent with the 404s. A specific staging setting value or deployment failure cause cannot be inferred from a setting name.

### Architecture and corrective work

All three entry points use the shared router and Supabase client. Public Writing remains local when signed out. The directory now reacts to login/logout without storing tokens. Authentication uses explicit destinations, history navigation, focus after restoration, and a default of Coworker. A validated Writing, Fly, project or conversation destination survives the round trip. The form follows the desktop and mobile Figma frames 3:145 and 4:1674 with a usable Back action, explicit policy links, keyboard controls and improved dark-theme contrast.

FastAPI authenticates the bearer token with issuer-bound JWKS, bounded refresh, RS256/ES256, audience, expiry and required identity claims. It rejects anonymous identities and maps issuer plus subject to an owner. Protected requests use current same-owner tokens and disallow redirects. With access enforcement on, stale or unknown decisions block new work with 503 and Free cannot start paid work or premium Chat (403). Legacy flag-off behavior still exists. Verify enforcement, the trusted provisioning source and actual capabilities before admitting accounts. No backend policy, feature flag, migration, approval or billing change was made here.

| Severity and scope | How the issue was checked | Correction and evidence |
| --- | --- | --- |
| High, deployment availability | Read the served manifest and login, compare API revisions and request a signed-out profile. The previous diagnostic rejected the newer manifest shape and liveness alone missed absent account routes. | The diagnostic recognizes both strict v1 shapes. `--require-auth` checks the anonymous denial and the paired frontend flag where requested. Fixture checks pass. Live qualification still fails. |
| High potential impact, build isolation | Synthetic privileged settings and a staging endpoint could pass a production build check. No actual secret exposure was established. | The shared validator and build guard reject malformed or mixed settings and known privileged inputs. Negative tests check diagnostics for disclosure. |
| Medium, session and URL handling | Synthetic unexpected fragment and query credentials persisted on a public route. Old implicit session detection was not scoped to reset links. | New Google, confirmation and recovery flows use PKCE. Explicit callbacks consume a code once. Unrelated pages remove account tokens before mounting. Legacy reset links are limited to their intended screen. Browser tests cover missing verifiers, cancellation, replay and expired links. |
| Medium, privacy and reliability | Synthetic identity errors, duplicate registration and failed account transport exposed inconsistent handling. | Fixed-copy errors, neutral registration responses, single submission, cooldowns, password cleanup and distinct 401, 403, 503 and abort behavior are tested. Server rate limiting and enumeration resistance still need hosted verification. |
| Medium, navigation and accessibility | Form history and initial keyboard focus failed under browser tests. The old split layout diverged from the approved frames. | Back, forward, reload, focus order, password visibility, responsive fit, tab logout and account replacement pass in Chromium. |

Review covered same-origin destination filtering, escaping and fixed provider errors, scoped bearer headers, cross-owner denials, subscription cleanup, callback and storage boundaries. Supabase persists the browser session by design. Script injection and upstream logging remain risks to control. There is no evidence here of a production compromise. No production account writes, credential trials or intrusive testing were performed.

### Local evidence and qualification boundary

- Dependency lock, Python compilation, 414 focused backend and regression cases, 39 migration and drift tests, and 126 PostgreSQL tests passed. Some backend suites overlap.
- The source graph contained 76 revisions, one root and one head. Both 0071 branches join at `0072_merge_0071_heads`, followed by `0073_worker_runtime_identity`, `0074_chat_access_and_capacity` and `0075_document_lifecycle`. A disposable PostgreSQL 18 database at 0070 failed the current readiness check as expected. Upgrading twice preserved a synthetic owner, workspace, document checksum and lifecycle backfill. This was a local rehearsal with synthetic data.
- `npm test` passed, including 540 web-editor tests. The workspace build and all three Vite TypeScript and production builds passed under synthetic public settings. Anonymous development and preview smoke tests passed on all three apps, including bilingual Writing and proxy checks. The local proxy test exercised FastAPI, synthetic JWTs, Temporal, duplicate requests, SSE, DOCX, history and cross-owner denial.
- Playwright passed 20 account cases plus 12 navigation and Writing cases with synthetic HTTP boundaries. The six widths were 375, 390, 768, 1024, 1366 and 1440. A 375 by 440 viewport tested keyboard space. Direct entries, reloads and policy pages were checked in all three built apps in both themes. Sampled login text contrast was at least 4.91 to 1. Native keyboards, actual screen readers and real hosted email and OAuth remain unverified.
- The default live diagnostic passed liveness. Both direct account probes failed on 404. Frontend qualification failed on the source mismatch. No signed-in hosted API, production entitlement, active worker or real provider operation is certified.

### Rollout decision

Hold activation. Follow [the integration runbook](../../RUKH_INTEGRATION.md) on one reviewed and authorized source revision. Recheck the current protected source, staging secrets, writer freeze, backup scope, isolated restore and rollback operator. Verify database and object archives, restored schema, grants and document integrity before requesting the hosted migration. Then qualify the matched API, worker and protected preview, real mail, approved Google configuration, two isolated owners and Free/Paid/Unknown access. On failure close admission, retain enforcement, drain incompatible workers, reconcile receipts and restore compatible builds. Preserve data and history. Production needs its own verified identity project, deployment access and explicit release approval. No deployment or hosted migration was performed.

## Current CI restoration — 26 December 2026 (Asia/Dhaka)

The owner clarified that the previous build entry should be restored with
nothing extra. The original entry is `test-and-build`, published by GitHub
Actions (`15368`). The live ruleset `27324410` now contains exactly that one
required check, with its original strict/up-to-date setting and no creation
exception. Administrator UI save and API readback confirmed the change.

The checked-in template and policy tools follow that same single-check setup.
No CI workflow or job is added. The existing staging source guard still checks
the current `main` revision without waiting for Actions run/job results.
Historical three-check release receipts keep their prior interpretation.
This restoration supersedes the zero-check policy recorded below. The focused
policy/operator/diagnostic checks passed 348 tests, and the six historical
receipt-consumer cases passed unchanged. Independent review found no blocking
issue. The published revision is recorded on the existing PR.

## Previous CI policy update — 26 December 2026 (Asia/Dhaka)

The owner explicitly requested no CI requirements. This supersedes the
CI-related prerequisites in the earlier checkpoints below.

- Saved GitHub ruleset `27324410` with **zero required status checks**. The
  administrator UI reported `Ruleset updated`; API readback confirmed that the
  remaining rules are deletion protection, non-fast-forward protection and the
  existing pull-request/review-thread rule. The active default-branch scope and
  empty bypass list were retained.
- Updated the checked-in policy and its audit/reconciliation tools to expect
  no required CI checks, so a future reconciliation cannot restore the old
  three-check requirement. `main-ci` and `release` callers use the same current
  native policy; historical release receipt interpretation remains separate.
- Removed successful-CI lookup from staging source validation. The current
  `main` SHA is still checked; pending, failed, cancelled, missing or unavailable
  CI does not block that validation. Source workflows no longer need Actions
  read permission for this step.
- CI still reports real test/build failures and skipped checks. Its legacy
  `ci-merge-gate` aggregate is diagnostic. No CI result is a merge prerequisite
  or permission to claim hosted acceptance, completed backup or production
  qualification.
- Staging workflow environment approval, current-source validation, writer
  freeze, archive verification and runtime access controls remain enforced.
  The Free hosting and AI-off scope continues.

The source/secret-boundary/CLI/paid-authorization/provisioning/preflight focused
checks passed **100 tests and 45 subtests**. The native policy, apply/reconcile,
drift, diagnostic and credential-redirect modules passed **345 tests**; the
CI workflow/review/compatibility helper modules passed **68 tests**, and the
actual historical native-release receipt consumer passed **6 focused cases**.
These checks had no skips. Independent review found no remaining blocking issue.
The broader Day 10 capacity/receipt composition cases could not run in the
minimal test environment because Alembic was unavailable; their application
fixtures are outside this CI-policy change. These results validate the changed
prerequisites, not the full application or a hosted rollout. The published
commit is recorded on the PR.

## Current task and scope

- Connect the existing web-editor shell, standalone Coworker and Writing entry points, auth, FastAPI, PostgreSQL, private files and Temporal. Preserve plan boundaries, free local Bangla checks and explicit release controls.
- Work branch `work/rukh-integration-20261225-skydive` against `main` at `ff87af83f84e733ddf623b62d408c525b44e5b10`. The combined tree at `3325b4dc` preserved all four Sky Dive paths and integrated the 87 disjoint paths from #1227 at `e2ff9559` with both histories. No separate merge is required. The original #1227 branch was left intact.
- See the [runbook and API inventory](../../RUKH_INTEGRATION.md) for exact setup, ownership, deployment, tests, gates, rollback and operator dependencies. The [UI task note](2026-12-26-frontend-completion-ui01.md) records inherited changes. Use the PR description for final SHA and Actions evidence.

## Reproduction and resolution

| Failure observed | Fix and regression |
| --- | --- |
| SSE callbacks waited for EOF because the JSON timeout helper consumed a cloned response. | Keep a shared deadline but pass the stream directly to the consumer. A split Bangla delta arrives while the socket stays open. A slow history poll cannot erase it before finalization. Abort terminates the reader with one dispatch. Server generation can continue. |
| An API 404, SPA fallback or unrelated JSON could produce the wrong account behavior. The retry button refreshed the task list instead of the profile. | Validate the profile before legacy access, report unavailable service, and retry /me. See client and workspaceAccess tests. |
| A failing skills response hid successful task reads. | Load tasks, documents and available formats independently. Block new draft uploads and creation until a supported catalog is ready. Keep retained tasks visible and retry data reads. |
| The local default pointed to port 4000 even though the root dev command starts FastAPI on 8000. The ordinary Vercel proxy points at production. | Use the Vite /backend proxy, preserve explicit gateway configuration, supply a dedicated staging Vercel config and enforce isolated preview settings. |
| No executable input adapter connected a trusted provisioning job to the private projection. | A single bounded stdin receipt binds an existing authenticated account, source, version, sequence and timestamps through publish_entitlement. No public writer, automatic registration grant, network billing lookup or default paid plan. |
| Six simultaneous Trash retries returned inconsistent timestamps on a PostgreSQL session at UTC+06:00. | Serialize document dates as UTC. The original PostgreSQL run had one failure and 96 passes. The rerun including lifecycle regressions passed all 126 tests. |
| The staging guard accepted platform or revision values from a Vite environment file, while the rollout manifest read only the build process. A passing guard could therefore produce an `unknown` or different source revision. | Resolve deployment identity from the same process-only helper in both scripts. Require a process-backed preview and full revision; preserve normal Vite precedence for public browser settings. Regression tests reproduce file-only identity and conflicting file/process values. |

## Evidence and remaining work

| Level | Result |
| --- | --- |
| Implemented | Code, tests, config, runbook and local smoke harness in the same PR. No additional schema after 0075. |
| Local verification | Clean locked install. The JavaScript workspace tests and standalone assertion scripts passed. See the PR for final totals. The database and lifecycle run passed 126 tests. All 38 Temporal tests passed with the test server. |
| Integration | The real FastAPI app on migrated disposable PostgreSQL returned JSON via Vite for health, deep health and version, 401 for signed-out /me, and a Bangla suggestion with LLM disabled. The separate proxy harness used signed fixture identities, a test model and a Temporal test worker. It verified duplicate append, SSE, history, project linking, file transfer, private artifact access and Bangla DOCX parsing. |
| Repository verification | See current PR checks. Local Chromium launcher lacked the executable. Browser qualification requires the hosted CI run for the final commit. |
| Staging and production | Hosted acceptance is incomplete. The user approved the protected `ali` preview and two disposable Supabase staging identities with test-only Free/Paid entitlements. The preview is deployed; matching API/schema/worker configuration and signed-in journeys remain outstanding. No production change, real provider transaction, customer grant or purchase was made. |

Next, verify the intended hosted revisions, schema and workers before running signed-in Free, Paid, Unknown, downgrade and account isolation journeys with an approved isolated cohort. Keep all unqualified capabilities closed. Preserve local checks and retained readback. Never mark fixture results as provider, storage, billing or deployment evidence.

### Resume review — 26 December 2026 (Asia/Dhaka)

The continued review used a source tree verified against the existing integration head and retained the same PR. All five new staging identity regressions failed before the fix. After the fix, all 12 authentication/build-configuration tests and all 516 web-editor tests passed with no skips. The TypeScript and Vite production build passed. Independent source review found no defect in the identity patch. Current final-head CI evidence belongs in the PR description after validation.

Read-only review found no additional demonstrated defect in the entitlement receipt writer, streaming recovery, or account-switch boundary. This is a source-review result, not live acceptance. Supabase, Render and Vercel connections were unavailable in this session, and opening the existing PR preview reached Vercel sign-in. No hosted deployment, schema change, plan grant or provider request was performed. Keep the PR in draft pending authorized preview access, isolated test identities, trusted plan publication, approved provider settings, private storage and worker qualification.

### Historical backup producer compatibility — 26 December 2026 (Asia/Dhaka)

Staging preparation identified a source compatibility regression: main at `89aa45773a2c1205bb62a598451ba394800cb611` can produce an original `0070` backup with recorded code head `0074_chat_access_and_capacity`, but advancing this PR's graph to `0075_document_lifecycle` made the unchanged archive validator reject that previously current producer. An offline reproduction verified all 76 main migration-file blobs and used the existing synthetic baseline fixture; the same receipt passed against main's graph and failed against the PR's graph. No hosted backup or receipt was created by this reproduction.

The validator now explicitly retains the reviewed `0074` historical producer alongside `0073` and the current head. Only early `0073` receipts may omit `pending_migrations`; `0074` must retain its complete, correctly ordered list ending at `0074`. Archive bytes, original `0070` baseline, resource fingerprints, source ancestry, access controls and `release_qualified=false` checks remain unchanged. No workflow, main-only gate, migration authority or runtime release schema was changed.

Before the source fix, focused regressions failed for both original-baseline and full-archive acceptance of `0074`. The new source-newer negative also exposed that rejection occurred at the unreviewed-head gate before ancestry validation. After the fix, the five focused baseline/archive/backup/graph modules passed **157 tests**, with **7 native PostgreSQL tests skipped** because `SHUDDHO_TEST_PG_BIN` was not configured. The added controls reject missing/null/incomplete/reordered/future pending evidence, unreviewed heads, inconsistent source/current/release claims, and corrupted or nonempty original archives. Current final-head CI and any real protected backup run remain separate evidence; see the PR for the published revision.

### Free staging continuation — 26 December 2026 (Asia/Dhaka)

The user confirmed Supabase `shuddho-staging` as the staging database and rejected paid Render resources. Keep the existing Render API on its Free plan; no upgrade, dedicated paid worker or paid provisioning is authorized. Render and GitHub browser authentication now work. The repository's existing protected GitHub Actions `BACKUP_ONLY` route can verify and retain the original Supabase archive without a paid Render shell or a schema change. It must run on actual `main` with its successful CI, protected environment/ruleset gates, and staging writers stopped for the entire run. No completed hosted backup is claimed here.

The protected `ali` preview at `https://ali-ip99j4wkf-rumman52s-projects.vercel.app` reached READY for source `96469874483ce43df1a5ab37296b3a72fffc1f20`, with all 295 manifest entries verified before build. Its source manifest SHA-256 is `831dec6699154d7488b080865458ac677264c08ae3eb08d3badb575f59944ba9`. The deployment-only Vercel overlay explicitly declares project name `ali` and is checked by strict canonical equality; no production alias or protection setting changed. Root and rollout manifest returned 200. The staging proxy returned the old Render revision `0e0b662fad0a02817a79a4514abba8f94e0ad022` from `/backend/version` and 404 JSON from `/backend/api/v1/me`, proving the remaining backend mismatch. A later source commit requires a newly identified preview before final-head alignment can be claimed.

Supabase remains at `0070`: all 83 application tables and the private staging bucket were empty at the verified snapshot; preserve the existing Auth user. A local PostgreSQL 16.2 rehearsal of the canonical `0070` to `0075` upgrade passed both `0071` branches, new-table runtime grants, unexpected/repeated revision rejection and a no-op online upgrade. Local rehearsal is not a hosted recovery archive. The current API only understands `0070`; keep it schema-compatible until a coordinated replacement is ready. The bounded Free-service supervisor is an attended demonstration path, not evidence of persistent workers or mixed Free/Paid provider capacity. Keep admission and reserved-capacity checks intact.

### Competition browser and AI-off fixes — 26 December 2026 (Asia/Dhaka)

The user explicitly chose to keep AI calls disabled. The existing Free staging API now serves that choice on its unchanged compatible `0070` build: provider `disabled`, LLM enabled false, and on-check `never`. Two synthetic anonymous Bangla requests returned 200 with local suggestions and no model attempt, including an explicit request for AI review. No worker or paid resource was added.

Normal Vercel owner email sign-in succeeded for the protected `ali` preview at source `788a0bd6`. The live Writing screen then reproduced a 401 from its same-origin `/backend/api/check` request: the client explicitly omitted the hosting session cookie. A regression reproduced that failure before the fix. Writing and all three authenticated workspace fetch/stream paths now retain cookies only for the relative proxy or exact browser origin. External API origins still omit cookies; bearer-token ownership, redirect rejection, no-store responses and request deadlines remain intact. The focused network/authentication modules passed 90 tests; the complete web-editor suite passed 518 tests with no skips, and TypeScript checking passed. A refreshed source-bound preview and live retest remain necessary after publication.

A separate local probe reproduced legacy `report_email` accepting new queued work with both the provider disabled and Work services off. The explicit disabled-provider check now closes new Task admission, queued claims, dispatch, phase execution and provider reservation, while retaining owned idempotent replay, completed results and settlement. The model transport also checks the disabled setting before any request, including when a key remains configured. Document access still follows the existing Paid/Free/UNKNOWN rules; the fix does not grant a plan or relax ownership. The new focused regressions failed before the change. The Work-access module passed 46 tests with no skips. Independent review approved the frontend and Task changes after an additional direct-search reservation gap was reproduced and closed before any search attempt or request.

An earlier user-authorized native-rule update made ruleset `27324410` require `test-and-build`, `coworker` and `ci-merge-gate`, pinned to GitHub Actions; the administrator UI and API readback verified that saved update. The user later requested removal of required CI, and a fresh readback after the change at 05:13 on 26 December 2026 (Asia/Dhaka) shows no `required_status_checks` rule. Preserve that current preference. The published CI-policy update `ad2ccbe3` aligns this PR's policy and staging source workflows with that instruction. Actual main `58db48a6` still contains the previous protected backup workflow and audit contract, so making the updated workflow available on its supported main source remains separate from entering the two missing environment secrets. This Writing follow-up preserves the CI-policy update and makes no native-rule change. Current-main CI remains separate from a protected backup receipt.

The hosted database remains untouched at `0070`. Read-only GitHub environment inspection found `PA10_STAGING_DATABASE_URL` and the paired staging S3 secrets, but `pa10-staging` lacks `PA10_STAGING_BACKUP_PASSPHRASE` and `V01_RULESET_APP_PRIVATE_KEY`. The audit key exists only in `v01-governance`; GitHub cannot reveal its saved value for copying. Prepare secure owner entry before running the existing protected backup workflow. No API suspension, original archive, hosted migration, disposable Auth identity, or application login/private-storage acceptance is claimed. Keep the user's Free-only and AI-off choices in force throughout the rollout.

### Anonymous Writing reload recovery — 26 December 2026 (Asia/Dhaka)

The protected preview for `0d9eda3c4232a37a2ec96a17ea180c377cc1ddb1` reproduced local draft loss after a browser reload, although navigation within the page retained the text. This frontend-only follow-up checkpoints anonymous text in this tab's `sessionStorage`, bounded to 1 MiB of decoded text and containing only version/text fields. Confirmed anonymous recovery exposes the existing Continue editing action. Account transitions clear local recovery; hosted identities, document metadata and tokens never enter the anonymous record. Unavailable or full storage leaves editing usable with an unsaved/error status. Restoration waits for the complete auth result before either anonymous or owner hydration, preserving existing authenticated artifact deep-link ordering.

Successful local checks now use a plain completion message while raw backend warning codes remain in Developer diagnostics. Requested AI failures and access denials retain their friendly failure messages. AI calls stay disabled; this change adds no provider, backend, schema, plan or hosted-resource change.

The reload/status regressions and two independent-review storage edge cases were reproduced before correction. On the final frontend source, all **85 editor tests**, **14 focused recovery/artifact controls** and **72 focused status/API/runtime tests** passed with no skips; both editor and web-editor TypeScript checks passed. The complete web-editor suite passed **520 tests** before the final confirmed-auth gate correction. A second broad run was interrupted without an aggregate result and is not claimed as final-source full-suite evidence. Independent review approved the final gate, account isolation, storage failure handling and JSON-escaping bound. Prior backend evidence remains **233 passing tests** (46 Work-access plus 187 broader regressions) on the unchanged backend source. Publication, a fresh source-bound preview and actual browser reload verification remain the next acceptance steps.

### Writing undo continuation — 26 December 2026 (Asia/Dhaka)

The protected preview at source `0d9eda3c` was exercised in the signed-in hosting browser with an anonymous application session. The Bangla input `আমি  বাংলা লিখি ।` produced two local suggestions; applying both yielded `আমি বাংলা লিখি।`. Deep AI Review returned the disabled-provider warning, and deep health confirmed provider disabled, enabled/configured false, on-check never and no recorded model attempt. The frontend manifest matched `0d9eda3c`; the API still reported `0e0b662f`, and read-only Supabase verification remained at `0070`.

The same hosted journey reproduced missing suggestion undo. Writing now maintains bounded in-memory text/selection history for typing, individual corrections, bulk corrections and rewrites. A bulk apply is one edit; subsequent typing is undone first. Undo/Redo controls, keyboard shortcuts and cancelable native history events share the same history. IME composition is grouped, a fresh edit clears redo, and account/document replacement clears history. Undo invalidates old analysis request IDs before restoring text, so a late response for identical text cannot revive stale suggestions.

Four initial component regressions failed against the previous source. The completed focused App/undo/suggestion-transaction modules passed 32 tests without skips, including nine undo cases; TypeScript checking passed. Adjacent responsive/layout checks passed seven tests, and the standalone Writing suite passed 76 tests without skips. Independent review identified and then verified fixes for pre-edit cursor restoration and React 18 native beforeinput handling. These are source/fixture results; the final source-bound preview and hosted undo acceptance must be recorded on this PR after publication.

The user has authorized two disposable staging identities with test-only Free/Paid entitlements. They remain uncreated while the original baseline is preserved. Live GitHub settings showed the database and paired S3 secret names in `pa10-staging`, with the matching App client ID variable, but no `PA10_STAGING_BACKUP_PASSPHRASE` or `V01_RULESET_APP_PRIVATE_KEY`. No writer freeze, hosted backup, schema migration, subscription change or real account-isolation acceptance was performed in this continuation. Render sign-in already works, and its existing Free service remains AI-disabled.

### Concurrent source reconciliation — 26 December 2026 (Asia/Dhaka)

The publication lease correctly stopped when another conversation advanced this same PR to `11b37010d43da2f41b6a1f092c85849a2101bc3c`. Its optional-CI policy changes and Writing undo/redo implementation were preserved and reconciled with anonymous draft recovery and plain local-check status. No incoming policy or history work was overwritten.

The combined source passed **85 editor tests**, **81 focused status/API/runtime/undo tests** (including all nine undo cases), and both editor and web-editor TypeScript checks, with no test skips. Two additional isolated fixture probes passed: undo/redo update the tab checkpoint and the final undo survives reload; account replacement/sign-out cannot restore another owner's text through undo history. The combined focus first exposed eight test-fixture failures because an existing API test left the global `window` property non-writable. Restoring its exact original descriptor, or removing the originally absent property, fixed all eight without changing any assertion or application behavior. Independent review approved the combined recovery/history boundary and this fixture cleanup. No broader web-suite rerun, hosted change or provider call was performed for this reconciliation; publish the reconciled source and verify the actual preview reload/undo flow next.

### Recovered-draft browser smoke — 26 December 2026 (Asia/Dhaka)

The protected `ali` preview for `914d814c12373dc1a299eb36ae184e133b52dc19` passed the real browser sequence: two local suggestions, apply, undo to the original Bangla text, redo to the corrected text, Documents/Continue editing, and reload with visible Continue editing and exact recovered text. It displayed Saved in this tab. Hosted frontend job `160347106828` in run `51864449843` passed **529 web-editor tests**, **85 editor tests**, four other workspace tests and all three app builds. These qualify the unchanged frontend source, not application login, hosted database migration or AI activation.

The advisory browser-qualification job `160347107034` exposed an outdated smoke assumption: after reload, the worker clicked New document despite the recovered draft. The existing discard confirmation was dismissed, leaving the editor hidden. The harness now creates/fills only the first Writing draft in each context; reloads and later Writing routes must reopen Continue editing, show the editor and recover the exact bilingual text without filling over it. It waits for Saved in this tab before proceeding. Existing network, method, asset, browser-error, proxy and manifest checks remain intact.

Four focused source-executing smoke regressions failed before correction and now pass; together with the two existing Vite boundary checks, **6 tests pass with no skips**. The new smoke test is registered in the existing root `npm test` list. All three local anonymous fixture builds passed with explicitly unknown local revision; no hosted release identity is claimed. The owned-browser smoke was attempted but stopped before any case because `/usr/bin/chromium` is a launcher whose actual binary is absent; one bounded search found no installed Playwright/browser alternative. No installation or broader diagnostic work followed. Independent review approved the harness and its assertions. Frontend production source and behavior are unchanged; the follow-up needs publication and the normal browser smoke rerun, with CI remaining advisory.

## Historical Sky Dive checkpoints

### Intake: Rukh frontend-to-backend integration

Scope: one dedicated integration branch and draft PR against main. Preserve owner isolation, approval and idempotency; no production deployment, real-world actions, purchases or customer-data deletion.

Baseline observed 2026-12-25 UTC: main showed ff87af8. PR #1227 remained open at d18146bcd1744290f2592f21409d964805e5590c; it is not assumed merged.

Evidence: source review only. AGENTS.md and the engineering skill were read. No tests or staging journeys have been run in this session.

Candidate to reproduce: ConversationWorkspace polls history, activity and the list with Promise.all. An ancillary rejection may prevent applying successful history. Verify in a synthetic browser test before patching; preserve stale-response guards and surface failures.

Next: reproduce the candidate, trace the remaining journeys and access rules, reconcile overlap, run exact-head CI and record staging evidence. This intake is not a release-readiness claim.
### Conversation slice update
Draft PR #1228, branch work/rukh-integration-20261225-skydive. This is partial implementation, not the complete integration brief. No production activation or scoped staging journey was performed.

Synthetic fixture failures reproduced partial poll and post-send reload loss in CI #5849 and #5851. ConversationWorkspace now applies fulfilled results independently while preserving selection, revision and abort guards and surfacing failures.

CI #5853 and #5855 reproduced accepted steering and cancellation being reported as failures after refresh errors. The notices now remain while refresh errors are shown. CI #5856 frontend tests and builds passed for head 7c0308b, in fixtures only.

CI #5857 failed the in-flight stop-label assertion before testing abort. Head 77a43f7 changes the label to Stop receiving; CI #5858 was pending when checked: https://github.com/rumman52/Shuddho/actions/runs/51842417970. The control stops browser receipt, not generation.

PR #1227 remained open at e2ff955 when checked. Its changed-file filter had no matches for ConversationWorkspace or conversationUsability; adjacent behavior and later changes still require reconciliation.

Remaining: trace the other brief journeys and migration graph, reconcile adjacent PR overlap, and verify a scoped preview and API with approved test identities, isolated data and provider budget. No live staging probe or journey was run. Do not merge or deploy this draft as complete.


### Slow ancillary refresh update
CI #5860 reproduced delayed polling history while synthetic activity was unresolved; #5861's frontend job passed test 247 after commit 6062901, but other jobs were cancelled. CI #5862 reproduced the analogous post-send reload delay. Commit 5859c11 applies guarded prompt history on reload while retaining eventual error signaling.

On code head 5859c11, CI #5863 frontend tests and builds passed, including synthetic tests 247 and 248. Other jobs were still running when checked; coworker and PostgreSQL staging jobs were skipped. This is not live or staging evidence.

Repository preview configuration routes /backend to production, so an automated preview alone is not an isolated staging target.

## 28 December: restored workspace and mandatory CI reconciliation

Historical CI-policy entries above describe superseded operating decisions. The owner merged #1232 and independently restored all three strict, pinned native checks. The active protected-main CI passed on 22bd843e. This follow-up restores the source and staging gate to that policy, preserves the integration work and historical record, and makes no native policy, hosted, provider or deployment changes.
