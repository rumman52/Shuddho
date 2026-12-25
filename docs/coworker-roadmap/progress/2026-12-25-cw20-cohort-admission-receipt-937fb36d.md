# CW-20: Release-bound staging cohort admission collector

- Objective: Rukh-05 B2/B5/B6 requires fresh operated cohort evidence for the exact reviewed release, not the legacy passed summary.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-cohort-admission-receipt`.
- Reuse the existing staging cohort exercise, protected staging destination contract, v3 runtime identity verifier, strict JSON reader, release receipt and private immutable evidence writer.
- Additive CLI mode: `--rollout` and `--runtime-manifest-sha256` are jointly required. Legacy invocation remains unchanged and cannot substitute for exact-release qualification.
- Acceptance: synthetic invited identity must match the expected account; a fresh synthetic nonmember receives typed 403 and no DB account before/after. Read the exact reviewed v3 staging identity before/after; the candidate SHA, capability inventory, providers, configured cohort and worker fleet must match. Reject drift, invalid reviewed input, off-project destinations, missing explicit guards or occupied output. Preserve base evidence and write fresh private evidence only after success.
- Initial regression: the collector had no release-bound qualification entrypoint; the new synthetic contract failed before implementation. Negative tests cover mismatched invited account, malformed denial, runtime change, wrong environment/issuer/audience/API/DB, missing guards and output collision.
- No new service, ledger, flag activation, deploy, paid/model call, real synthetic exercise or external transaction is included. Exact runtime/rollout digests are operator-reviewed inputs, not authenticated human approval. Operator must separately verify backend-to-database binding and authorize synthetic identities.
- Verification: final affected six-module suite and six mandatory module checks: 353 passed, zero skips/failures/errors; focused collector 16 passed. Exact hosted staging evidence remains pending.

| Level | Status |
| --- | --- |
| Implemented | Yes, additive source collector |
| Repository-verified | Affected local suite passes; exact-head CI pending |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: Obtain approved matching staging API/worker/schema identity and two synthetic accounts, run this collector only after separate staging authorization, and independently verify its receipt with the rest of Day 10.
