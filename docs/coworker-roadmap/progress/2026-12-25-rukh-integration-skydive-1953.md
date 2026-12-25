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
