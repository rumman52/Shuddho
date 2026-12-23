# CW-17 / Rukh-05: exact reviewed-skill v3 readback

- Objective: make the current PA-10 v3 staging freeze verify the complete
  authenticated registry summary before accepting matching runtime/fleet
  digests. Distinct from the Day 10 CI reference change.
- Base: main `a2bfc437bc125cc579d1bffc401e05d93d03b572` (#1159 merged).
  Branch: `work/rukh05-runtime-skill-readback`.
- Reproduction: seven synthetic manifests with matching recomputed API and
  worker identity digests accepted absent/unknown/partial registry records,
  unselected state with residual generation, invalid generation type or
  publication digest, or unsupported workflow. A matching hash is not
  proof that the fields satisfy the audited manifest schema.
- Change: require exactly the current reviewed research record, with all
  explicit null publication fields when unselected; selected requires
  canonical publication version, two lowercase SHA-256s, source SHA,
  supported registry workflow version and positive integer generation.
  Preserve valid historical selected-but-inactive state, as PA-10 already
  requires reviewed_research disabled. Use existing registry constants.
  No changes to runtime, storage, schema version, capability policies,
  worker authority, external provider or activation behavior. Extend an
  abbreviated Day 2 fixture to the actual full API readback, preserving
  the integration assertions.
- Verification: seven red negatives, eight focused passes (valid inactive
  selected positive); frozen Coworker dependencies, 1,461 tests passed,
  zero skips across staging freeze/Day 2/build identity/registry,
  Day 10/verification, PA-10 managed/scheduled evidence and archive
  attestation. Mandatory freeze and Day 2 JUnit checks passed. Git diff
  checked; exact final PR head and CI at handoff.
- Trust boundary: typed references and matching digests are necessary, not
  independent verification of actual review or authenticated live runtime.
  Protected staging backup/restore and deployed API/worker/schema matching,
  independent quality and operated load/recovery, native governance and
  owner authorization remain unverified. Private pilot remains NO-GO.
