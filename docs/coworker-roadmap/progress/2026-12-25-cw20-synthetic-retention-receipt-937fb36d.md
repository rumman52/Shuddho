# CW-20: Scoped synthetic deletion and release-bound retention evidence

- Objective: Close the Rukh-05 B5/B6 retention/deletion gate producer and a concrete administrative safety gap. The legacy verifier accepted caller-supplied owner/object state and a broad orphan inventory, and treated local file-not-found as the only absence signal.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-synthetic-retention-receipt`.
- Require explicit synthetic staging authorization and approved identity, DB runtime-role/verified TLS, private staging object endpoint/bucket/region. Preflight immutable private state/evidence destinations; independently reviewed prepared-state digest required before verification.
- Validate exact generated synthetic subject-derived account ID, canonical resource and object paths, original release/source/rollout and age. Re-read synthetic metadata and exact three-object inventory/bytes before any erasure. Reject added objects or provider authority, prove actual orphan age before erasing the task, and keep the referenced source protected.
- Reuse normal retention service. Optional scoped erasure parameters compare exact reviewed objects under the existing transaction; reject external connections/installations and mismatched candidate sets, never delete a broader inventory. Legacy service paths remain available.
- Confirm authoritative typed object absence plus inventory, exact task/account database removal, and fresh release-bound receipt only after success. Historical state without a release scope cannot be relabeled.
- Initial four red regressions reproduced. Final targeted 11 tests pass, including a complete isolated SQLite/temporary-object-store synthetic preparation and erasure, wrong digest, unexpected/young orphan, wrong scope, provider 403 versus 404, and untouched task/account on refusal. Final full retention and broader tests/CI are listed in the PR.
- No hosted data, credentials, model spending or external providers were touched. The real exercise is administrative/destructive to its dedicated synthetic fixture and must be separately authorized by the staging operator; independent runtime/DB evidence and release approvals remain necessary.

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Repository-verified | Local source fixtures; exact-head CI required |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: separately approve the isolated synthetic staging exercise, prepare a new private state against the frozen rollout, wait for real minimum age, independently review its digest and run verification. Never delete actual users or promote this local fixture to operated evidence.
