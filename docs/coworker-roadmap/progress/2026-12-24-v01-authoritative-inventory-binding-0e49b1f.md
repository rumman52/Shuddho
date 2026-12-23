# V-01 bind authoritative audit to exact native readbacks

- Objective: Rukh-05 Pass A.3–4 read-only governance audit must report the actual protected-target ruleset, not a mismatched detail or ambiguous inventory.
- Base: 0e49b1f69d55174606c7b9d21a08f15e540eafe5. #1173 fixed the separate native diagnostic. Existing authoritative `main_protection_audit.inspect_repository` used by release audit and protected main CI still accepted a detail with unrelated positive ID and duplicate/inconsistent inventory rows.
- Work branch: work/rukh05-strict-governance-inventory. Existing read-only audit and status output; no new gate. Require unique positive list IDs, recognized target/enforcement, and exact active branch detail ID/target/enforcement/optional source metadata.
- No change to existing main-ci or release requirements, auth scopes, credential parser, or branch protection. Known inactive or unrelated tag/push rules are ignored after inventory validation.
- Files: audit, existing tests, V01 operator contract, this note.
- TDD: 18 initial failing assertions (both policy modes, nine variants); 2 valid inventory checks already passed. All synthetic mocked reads. No real merge attempt, rule, credential, provider or deployment change.
- Existing CI: run current Python test job and selected governance/source-gate regressions. Actual independent positive/negative control evidence and strict policy still require the authorized administrator.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Exact inventory identity in authoritative read-only audit. |
| Repository-verified | Pending | Local targeted 335 passed, final broader results on PR; hosted CI pending. |
| Staging-verified | No | Protected staging checks outstanding. |
| Production-qualified | No | Native enforcement and actual evaluation outstanding. |
| Activated | No | No rule or activation changes. |

- Next: independent administrator-authenticated current native rule/CI/review observations; do not attempt prohibited merges or loosen policy.
