# UI-01 — Complete the audited frontend journeys

- Objective and user-visible behavior: Complete the authentication, navigation, document history/recovery, and plugin entry gaps identified in the 26 December frontend audit. Keep this user-authorized work in one pull request.
- Dependency tasks and current evidence: Main already contains Supabase authentication, shared workspace routing, document/version storage, source ownership checks, and provider connection foundations. The public sign-in entry currently reports unavailable authentication configuration.
- Base branch/SHA: main / 84df1925aa431c5fa259ccb08b080aa5cb6d6d27.
- Work branch/PR: work/rukh-ui-completion-20261226; one draft PR to be updated throughout implementation.
- Existing interfaces to reuse: CoworkerGate, shared @rukh/auth, CoworkerClient, Document/DocumentVersion, existing private storage and provider connection services.
- Exact files to create/modify: Authentication gate/entry/styles/tests; route helpers and tests; Writing Assistant library and document API/client tests; additive schema migration only where existing document state is insufficient; plugin catalog/connection UI and tests; deployment validation/documentation.
- New interface signatures / schema and compatibility: To be recorded after inspecting current contracts. Preserve existing routes, source/version identity, existing deletion semantics, and old readers.
- Acceptance scenarios and assertions: Email and Google entry, signup confirmation/resend, password reset/recovery/expired links, safe intended-route returns, desktop/mobile layout, persistent document versions, recoverable Trash, correct connector availability, accessible policy links, meaningful regression tests.
- Reproduction / initial failure: Public Sign in displays a configuration error. Auth URLs resolve to the directory. Signup/recovery have notices but incomplete dedicated states. History and Trash show unavailable placeholders.
- Expected failure outcomes: Configuration/provider errors remain actionable and honest; unknown/missing data does not create success state; users cannot access another account's documents or history.
- Tests and required CI commands: Targeted frontend tests, type checks/builds, document lifecycle backend/API/migration tests, applicable browser qualification, and exact PR-head CI.
- Secrets / owner / grant / approval / egress boundaries: Reuse existing identity and authorization checks. No service-role credentials in browser bundles. No fabricated provider connection or legal-policy claims.
- Budget / timeout / cancellation / revocation behavior: Preserve current cancellation/ownership guards and bounded network behavior.
- Default-off gate and rollback: Preserve existing backend capability gates; additive migration where necessary. No production activation as a side effect of this PR.
- External prerequisites: Existing Vercel/Supabase settings and provider credentials; current Figma frames; published policy destinations where not already present.
- Out of scope: Rebuilding deliberately retired Web Editor screens, unrelated core-agent/qualification PRs, merging the PR, paid provisioning, production rollout, external messages or transactions.

## Completion evidence

| Level | Status | Exact revision / evidence |
| --- | --- | --- |
| Implemented | In progress | Initial task contract only |
| Repository-verified | Pending | |
| Staging-verified | Pending | Hosted connections unavailable in this session |
| Production-qualified | Pending | |
| Activated | No | |

- Test pass/fail/skip counts: To be recorded.
- Exact-head CI links: To be recorded on the PR.
- Review findings and resolution: Pending.
- Residual risks: Provider/deployment activation requires actual configuration and live verification.
- Next exact action: Implement the agreed frontend contracts and their backend support, then verify on this same PR.
