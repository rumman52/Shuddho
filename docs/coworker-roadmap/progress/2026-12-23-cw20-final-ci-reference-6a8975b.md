# CW-20 / Rukh-05: final CI reference and dated evidence

- Objective: keep Day 10 final CI evidence tied to the canonical Shuddho
  Actions run and dated, independently retained receipt; do not mistake a
  generic GitHub link for completed exact-candidate CI.
- Base: main `6a8975b0608799cfa8dc7e6acc935ad27e7b5899` (#1158 merged).
  Branch: `work/rukh05-release-evidence-next`.
- Root cause: existing final_head_ci checks accepted any string beginning
  with the GitHub website prefix and used bound() plus status instead of
  proof_ok(). In a synthetic approved fixture, five unrelated/non-run
  references could produce READY; when approval was absent, two missing
  CI receipt fields produced STAGING_ONLY rather than SOURCE_ONLY.
- Reuse proof_ok() to require the actual release-bound evidence_ref and
  valid nonfuture verified_at, along with current required check names.
  Require an HTTPS GitHub Actions run URL for rumman52/Shuddho with a
  positive numeric run ID; repository name is case insensitive, and a
  specific positive run attempt is allowed. Preserve existing exact SHA,
  rollout, checks, independent approval and canonical gate semantics.
  Old evidence remains readable; unqualified evidence is not accepted.
- Tests: seven new negative cases reproduced failures before implementation;
  all eight new cases (including explicit valid attempt) pass. Frozen
  Coworker dependencies: 1,401 passed, zero skips across Day 10,
  independent pilot evaluator, pilot admission, live evaluation evidence,
  cohort/release contracts, staging freeze and governance/mandatory gates.
  Mandatory Day 10 JUnit check passed. Git diff checked.
- Trust boundary: URL reference shape and typed claims are necessary, not
  proof of actual GitHub outcome or independent review. C/D still verify
  correct exact-head Actions run, provenance, completion, native branch
  policy and genuine signoffs; no external calls or runtime mutation added.
- Source-only: protected staging data restore, schema upgrade, matched
  deployment, live planner and quality, independently controlled holdout,
  operated recovery/load and owner decisions remain unverified. Pilot NO-GO.
  No privilege, flag, provider credential, cohort size, deployment or
  approval modified. Repository verification follows the exact PR head.
