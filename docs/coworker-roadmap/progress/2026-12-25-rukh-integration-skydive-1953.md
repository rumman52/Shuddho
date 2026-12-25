# CW-XX task contract

<!-- Copy once into docs/coworker-roadmap/progress/ following its README. -->

- Objective and user-visible behavior:
- Dependency tasks and current evidence:
- Base branch/SHA:
- Work branch/PR:
- Existing interfaces to reuse:
- Exact files to create/modify:
- New interface signatures / schema and compatibility:
- Acceptance scenarios and assertions:
- Reproduction / initial failure:
- Expected failure outcomes:
- Tests and required CI commands:
- Secrets / owner / grant / approval / egress boundaries:
- Budget / timeout / cancellation / revocation behavior:
- Default-off gate and rollback:
- External prerequisites:
- Out of scope:

## Completion evidence

| Level | Status | Exact revision / evidence |
| --- | --- | --- |
| Implemented | Pending | |
| Repository-verified | Pending | |
| Staging-verified | Pending / not applicable | |
| Production-qualified | Pending / not applicable | |
| Activated | No | |

- Test pass/fail/skip counts:
- Exact-head CI links:
- Review findings and resolution:
- Residual risks:
- Next exact action:
## Intake: Rukh frontend-to-backend integration

Scope: one dedicated integration branch and draft PR against main. Preserve owner isolation, approval and idempotency; no production deployment, real-world actions, purchases or customer-data deletion.

Baseline observed 2026-12-25 UTC: main showed ff87af8. PR #1227 remained open at d18146bcd1744290f2592f21409d964805e5590c; it is not assumed merged.

Evidence: source review only. AGENTS.md and the engineering skill were read. No tests or staging journeys have been run in this session.

Candidate to reproduce: ConversationWorkspace polls history, activity and the list with Promise.all. An ancillary rejection may prevent applying successful history. Verify in a synthetic browser test before patching; preserve stale-response guards and surface failures.

Next: reproduce the candidate, trace the remaining journeys and access rules, reconcile overlap, run exact-head CI and record staging evidence. This intake is not a release-readiness claim.
## Conversation slice update
Draft PR #1228, branch work/rukh-integration-20261225-skydive. This is partial implementation, not the complete integration brief. No production activation or scoped staging journey was performed.

Synthetic fixture failures reproduced partial poll and post-send reload loss in CI #5849 and #5851. ConversationWorkspace now applies fulfilled results independently while preserving selection, revision and abort guards and surfacing failures.

CI #5853 and #5855 reproduced accepted steering and cancellation being reported as failures after refresh errors. The notices now remain while refresh errors are shown. CI #5856 frontend tests and builds passed for head 7c0308b, in fixtures only.

CI #5857 failed the in-flight stop-label assertion before testing abort. Head 77a43f7 changes the label to Stop receiving; CI #5858 was pending when checked: https://github.com/rumman52/Shuddho/actions/runs/51842417970. The control stops browser receipt, not generation.

PR #1227 remained open at e2ff955 when checked. Its changed-file filter had no matches for ConversationWorkspace or conversationUsability; adjacent behavior and later changes still require reconciliation.

Remaining: trace the other brief journeys and migration graph, reconcile adjacent PR overlap, and verify a scoped preview and API with approved test identities, isolated data and provider budget. No live staging probe or journey was run. Do not merge or deploy this draft as complete.


## Slow ancillary refresh update
CI #5860 reproduced delayed polling history while synthetic activity was unresolved; #5861's frontend job passed test 247 after commit 6062901, but other jobs were cancelled. CI #5862 reproduced the analogous post-send reload delay. Commit 5859c11 applies guarded prompt history on reload while retaining eventual error signaling.

On code head 5859c11, CI #5863 frontend tests and builds passed, including synthetic tests 247 and 248. Other jobs were still running when checked; coworker and PostgreSQL staging jobs were skipped. This is not live or staging evidence.

Repository preview configuration routes /backend to production, so an automated preview alone is not an isolated staging target.
