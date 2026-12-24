# CW-18 — independent admitted-completion source reconciliation

- Objective: Rukh-05 Pass B5 requires separate admitted-run completion SLI with original approved workflow deadline, denominator, exclusions, incident and missing-interval accounting. Retained ledger diagnostics cannot detect purged/missing admissions, and terminal completion is not independently reviewed useful completion. Provide an offline independent-inventory producer in the existing cohort observability exporter, without changing the final SLI count schema or adding a gate.
- Dependencies: existing aggregate SLI count contract and privacy review; #1191 retained registry diagnostics, #1195 ingress request counts, #1187 expected schedule reconciliation are distinct PRs. Main base `e09cb7ed6714506052f9af051eb395e72b9942f7`; branch `work/rukh05-admitted-sli-reconciliation`.
- Interface: existing exporter `--admission-observations --admission-definition --admission-policy --admission-counts`; raw bounded private inventory, definition bytes and approved frozen workflow deadline/accepted-state policy digests. Unique opaque admission and workflow keys; match durable deadline to reviewed duration, distinguish not-admitted and unknown, exclude only approved reasons, reject duplicate/mismatched/missing evidence and chronology. Terminal/independent reviewed outcomes checked; late or rejected/non-useful terminal outcomes bad; admitted missing past deadline with complete coverage bad; missing/right-censored/unknown/unreviewed outcomes unknown. No actual human-reviewed proof inferred. Output existing sanitized `admitted_run_completion` count object, source/definition/policy byte hashes, no opaque source keys and no overwrite. Normal exporter unchanged.
- Acceptance: 12 independent entries with exact on-deadline useful completion, missing past deadline, late, unreviewed, explicitly allowed useful needs-input, cancellation, right-censored, non-admitted/test exclusions, unknown admission, failed/non-useful terminal; exact totals and collection-gap handling. Reject duplicate/foreign/malformed keys, wrong deadline/chronology/state, unapproved exclusions, missing/early review, inconsistent policy or future cutoff. CLI source digest/non-overwrite and mode exclusivity. 21 missing-function/CLI tests failed initially, plus the separately pinned review-before-terminal case; 30 focused passed on implementation, final broad includes the separate mixed-mode case.
- Files: existing cohort observer/export CLI and tests, SLO guide and unique task note. Read-only local three-way previews on overlapping edited paths against #1187/#1191/#1192/#1195 reports were clean; no branch merge was performed, final integrated tests still needed after actual PR integration.
- Constraints: synthetic local input only, no provider calls/user data/hosted read-write/telemetry activation or approval. Independent original inventory/coverage, frozen deadline policy, actual reviewed outcome and candidate evidence must be authenticated; this is report-only, not operated SLI proof, no 99.9% claim.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing observer's independent source reducer |
| Repository-verified | Pending CI | Local tests below |
| Staging-verified | No | Matching operated original data pending |
| Production-qualified | No | Exact real candidate, recovery/load/SLIs and independent reviews outstanding |
| Activated | No | No deployment or flag change |

- Next: exact-head CI; independent source collection and final composition review under approved non-production conditions. No fabricated evidence or policy change.
- Final broad source verification: 1,306 passed, zero skips/failures/errors; all eight required module gates passed, including 23 new admission source cases. No operated results claimed.
