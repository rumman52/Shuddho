# CW-20 / Rukh-05: final and post-admission reviewed-skill continuity

- Objective: extend the staging v3 typed registry guard from #1160 to the
  separate final Day 10 v2 API and post-admission access paths; bind the
  latter to the validated reviewed-skill snapshot in the Day 10 decision.
- Base: main `354de19321fb065a5c2e5cb0833e813906242056` (#1160 merged).
  Branch: `work/rukh05-final-skill-evidence`.
- Reproduction: four synthetic cases showed the Day 10 decision accepting
  partial registry shape, omitting its digest, a legacy decision without
  the digest passing preflight, and a well-typed but changed live registry
  producing a successful post-admission report.
- Change: reuse reviewed_skills_manifest_ok in both v2 paths. Add an exact
  canonical SHA-256 of the final registry readback to the Day 10 output.
  The admission verifier requires this digest before loading tokens,
  compares it with the live API readback before checking user access, and
  includes the verified digest in a successful private receipt. Existing
  legacy decisions can be read but cannot certify a new pilot observation
  absent the required digest; regenerate only from authentic current
  evidence. No new authorization or change to the runtime, role, API
  manifest schema, feature flags, cohort, or approval contract.
- Tests: four initial failures reproduced before implementation; final
  additional cases include a successful exact match with digest, and
  malformed live evidence refusing member probes. Existing fixtures now
  represent the complete API registry shape. Frozen Coworker dependencies:
  1,331 passed, zero skips across Day 10, pilot access, staging freeze,
  pilot evaluator, cohort/release contract, live evaluation and Day 2.
  Mandatory Day 10 and pilot admission JUnit gates passed. Git diff checked.
- Trust boundary: this binds two observed/claimed snapshots, not independent
  authentication of the underlying operator or registry, or prove continuity
  throughout the whole operated test. Day 9 custody/readbacks, native
  governance, real staging restore/deployment, actual recovery/load and
  independent owner authorizations remain unverified. No live access
  proceeds in tests; private pilot stays NO-GO. Exact PR head/CI at handoff.
