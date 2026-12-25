# CW-20: Require original native CI observations at final release and access verification

- Objective: Rukh-05 Pass A/B6 must not qualify a pilot from a hand-typed green job map and valid-looking URL without its exact native commit/run/attempt/job evidence.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-consume-native-ci-readback`.
- Complement the independent native collector PR #1224; consume its normalized original observation shape without importing an unmerged source module. Preserve existing CI URL alias handling for the same actual run/attempt, separate native governance checks and approval fingerprint.
- Recompute original canonical CI observation digest and evidence reference, verify exact protected-main/repository/source/workflow/run/attempt, all seven required successful jobs, unique IDs/names, optional attempt identity and job/gate chronology against the dated evidence. Missing, forged/inconsistent or stale projection is SOURCE_ONLY, never GO.
- Record the qualified original CI observation digest in the release decision scorecard. Post-admission verification requires both that digest and the existing native-governance digest, rejecting an old READY summary without them.
- Initial 21 new red regressions reproduced. Focused 23 passed including positive consistent alias/attempt cases; final broader exact-tree tests and CI recorded on the PR.
- Verify coexistence with outstanding #1219 source/test patch by a clean apply check (no actual merge); preserve every prior test, including explicit run attempt coverage, using consistent native synthetic fixtures.
- Mechanical validation cannot authenticate a GitHub observation or signer. No actual CI collector, approval, staging mutation, deployment, pilot enrolment or provider transaction invoked.

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Repository-verified | Local source/fixture tests; exact-head GitHub CI required |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: collect real current-head native CI evidence and independently authenticate its original records and native controls; obtain separately authorized operated staging and D/Founder/C evidence. Approval fingerprints remain bound to the exact qualification inputs.
