# CW-20: Native exact-current-main CI receipt

- Objective: Rukh-05 Pass A/B6 and the canonical staging CI gate require real exact candidate CI evidence, not an unbound hand-written status row.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-native-main-ci-receipt`.
- Read only GitHub's pinned repository. Bind the protected main branch, active CI workflow, exact successful push run/source SHA, attempt-specific complete native job listing, and all seven mandatory checks. Refuse mismatched repository/id, PR events, stale head, changed attempt/branch, missing/duplicate/skipped required jobs, truncated job inventory and invalid run/job/merge-gate chronology.
- Capture non-secret projected native observations and canonical SHA-256. The exact candidate and reviewed rollout digest bind a new immutable canonical staging CI row; an optional separate Day 10 CI receipt still explicitly lacks independently authenticated native governance proof.
- GitHub API requests use pinned HTTPS origin, separate read-only token, no redirects or proxy environment, bounded strict JSON, no mutations or reruns. Operator must independently verify the actual receipt, effective native governance controls, and release approvals; the CI job success alone is not release authorization.
- Fifteen initial red fixture regressions reproduced; final focused module 66 tests passed with required mandatory gate. Broader exact-tree tests and exact GitHub CI recorded on PR.
- Tests exclusively use synthetic native responses via an in-memory HTTP transport. No live collector execution, credential disclosure, merge, deploy, provider transaction or activation.

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Repository-verified | Local fixture tests; exact-head CI required |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: Independent operator reads the exact reviewed protected-main CI attempt, preserves its native observation hash and authenticates the separate governance/operated staging evidence. Do not retrofit a manual historical CI summary into the current release.
