# Rukh-05: bind separate pilot authorizations to qualification evidence

Pass B6: a release and rollout may remain identical while the final golden,
capacity, SLI or quality evidence is replaced. Time ordering and a frozen
scope alone cannot establish that both owners approved the same final
evidence.

The existing Day 10 decision adds a canonical
`qualification_evidence_sha256` of the exact release, revision, rollout
digest and all qualification input payloads except the approval envelope.
The fingerprint is emitted in the scorecard even without approval so
independent reviewers can inspect the evidence and record their separate
decisions against the same digest. The outer authorization and both Founder
and Owner C decisions must bind that fingerprint, in addition to existing
identity, scope, budget, cutoff and expiry conditions. Changes to evidence
require fresh independent approvals; old READY scorecards without this
fingerprint cannot pass the admission verifier.

The digest is a consistency check, not signer authentication. Reviewers
must authenticate the underlying original records outside the checkout.
No real approval, private records, deployment or activation was created.

Verification: frozen Coworker dependencies synced; ten red regressions
reproduced before code, 19 focused cases passed after. Full qualification
run: 1,901 tests passed with zero skips, failures or errors; all 14
mandatory-module gates passed, including the original admitted reducer.
