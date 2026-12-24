# CW-18 bind measured post-load staging health

- Rukh-05 Pass B.5: the pre-pilot capacity qualifier accepted a bare STAGING_HEALTHY label even if candidate identity or actual health measurements were missing or contradicted by the supplied snapshot. A digest authenticates bytes, not whether the health conclusion is supported.
- Base a241d3d1ce9e4872b2189b2c3410066aa0796ccd; branch work/rukh05-capacity-operator-identity.
- Reuse the existing health collector/evaluator and threshold validator. Require the post-load envelope to bind exact release, revision, rollout digest and canonical frozen runtime identity. Validate observation time/window, nonnegative counts and reconciled rates; measured task/provider minimum samples and provider latency; recompute STOP conditions including persistent unresolved actions. Preserve separate post-scale workflow.
- TDD: original labeled health, mismatched revision and candidate digest passed in RED; empty task/provider denominators and unknown provider latency also reproduced in RED. Synthetic fixtures exercise the existing CLI and final Day 10 recomputation.
- Implementation and repository tests only. Actual original post-load measurements, threshold review, source authentication, and approvals are still needed. No staging/production mutation, provider call, paid action, deployment or activation.
