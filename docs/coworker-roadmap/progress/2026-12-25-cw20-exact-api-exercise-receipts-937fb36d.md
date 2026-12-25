# CW-20: Exact-release staging API identity/storage exercise receipts

- Objective: Close Rukh-05 B2/B5's canonical staging identity/storage receipt producer gap. Existing summaries did not bind the authenticated accounts and complete runtime to the exact reviewed release.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-exact-api-exercise-receipts`.
- Reuse the existing synthetic staging owner-isolation, artifact authorization, optional personal-agent exercises, managed identity verification, strict release JSON and v3 runtime verifier. Do not replace the separately required complete Day 10 owner-isolation artifact.
- Additive exact-release CLI: reviewed rollout, complete candidate revision and approved staging v3 digest. Require separately authorized synthetic/model-exercise guards and approved staging origin; check both JWT claims before either bearer is sent. Bind returned account IDs and separate workspaces, confirm exact cancelled control task, verify the same complete runtime and healthy matching fleet before/after. Attempt owner cleanup even when a denial check fails; no failure can become a pass.
- The new mode preflights an unused private output path and writes only freshly collected passing rows with timestamps/release references, never relabels historical input; optional flags retain existing scope.
- Initial four red regressions showed missing release/owner binding path. Final focused 79 tests passed with mandatory gate. Broader exact-tree tests and GitHub exact-head CI are recorded on the PR.
- No live requests were performed, no model credits consumed, no credential or hosted configuration changed. The actual exercise may start a synthetic task and model call, so operator approval is explicitly required before execution. All legacy functionality remains available.

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Repository-verified | Source tests; exact-head CI required |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: Independently verify approved staging API/worker/schema, two synthetic identity tokens and authorized model budget, then run the candidate-specific exercise and retain fresh evidence. A legacy receipt or local fixture cannot be presented as operated staging evidence.
