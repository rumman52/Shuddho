# Rukh frontend-to-backend integration | PR #1228

## Current CI policy update — 26 December 2026 (Asia/Dhaka)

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

The user's separate native-rule decision has been applied: ruleset `27324410` now requires `test-and-build`, `coworker` and `ci-merge-gate`, pinned to GitHub Actions. The administrator UI and API readback verified the saved update; other exposed rules and conditions are unchanged. Current-main CI is separate from a protected backup receipt.

The hosted database remains untouched at `0070`. Read-only GitHub environment inspection found `PA10_STAGING_DATABASE_URL` and the paired staging S3 secrets, but `pa10-staging` lacks `PA10_STAGING_BACKUP_PASSPHRASE` and `V01_RULESET_APP_PRIVATE_KEY`. The audit key exists only in `v01-governance`; GitHub cannot reveal its saved value for copying. Prepare secure owner entry before running the existing protected backup workflow. No API suspension, original archive, hosted migration, disposable Auth identity, or application login/private-storage acceptance is claimed. Keep the user's Free-only and AI-off choices in force throughout the rollout.

### Writing undo continuation — 26 December 2026 (Asia/Dhaka)

The protected preview at source `0d9eda3c` was exercised in the signed-in hosting browser with an anonymous application session. The Bangla input `আমি  বাংলা লিখি ।` produced two local suggestions; applying both yielded `আমি বাংলা লিখি।`. Deep AI Review returned the disabled-provider warning, and deep health confirmed provider disabled, enabled/configured false, on-check never and no recorded model attempt. The frontend manifest matched `0d9eda3c`; the API still reported `0e0b662f`, and read-only Supabase verification remained at `0070`.

The same hosted journey reproduced missing suggestion undo. Writing now maintains bounded in-memory text/selection history for typing, individual corrections, bulk corrections and rewrites. A bulk apply is one edit; subsequent typing is undone first. Undo/Redo controls, keyboard shortcuts and cancelable native history events share the same history. IME composition is grouped, a fresh edit clears redo, and account/document replacement clears history. Undo invalidates old analysis request IDs before restoring text, so a late response for identical text cannot revive stale suggestions.

Four initial component regressions failed against the previous source. The completed focused App/undo/suggestion-transaction modules passed 32 tests without skips, including nine undo cases; TypeScript checking passed. Adjacent responsive/layout checks passed seven tests, and the standalone Writing suite passed 76 tests without skips. Independent review identified and then verified fixes for pre-edit cursor restoration and React 18 native beforeinput handling. These are source/fixture results; the final source-bound preview and hosted undo acceptance must be recorded on this PR after publication.

The user has authorized two disposable staging identities with test-only Free/Paid entitlements. They remain uncreated while the original baseline is preserved. Live GitHub settings showed the database and paired S3 secret names in `pa10-staging`, with the matching App client ID variable, but no `PA10_STAGING_BACKUP_PASSPHRASE` or `V01_RULESET_APP_PRIVATE_KEY`. No writer freeze, hosted backup, schema migration, subscription change or real account-isolation acceptance was performed in this continuation. Render sign-in already works, and its existing Free service remains AI-disabled.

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
