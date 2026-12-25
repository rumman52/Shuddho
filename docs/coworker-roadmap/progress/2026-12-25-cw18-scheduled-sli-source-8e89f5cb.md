# CW-18 / CW-20: bind original scheduled-timeliness observations

- Objective: Rukh-05 Pass B5 requires distinct scheduled timeliness evidence with a reviewed denominator, exclusions, incidents and collection window. The existing aggregate reconciles a schedule inventory but Day 10 and admission accepted it without a separately retained, reviewed source snapshot.
- Base: `8e89f5cb768f7489c03ebf0e79aad4fc3d573c1b`.
- Work branch: `work/rukh05-scheduled-sli-source-binding`.
- Existing interfaces: `summarize_sli_evidence`, `bind_sli_provenance`, existing schedule inventory reducer, Day 10 recomputation and pilot admission verification. No parallel ledger or gate.
- Source contract: use `--sli-scheduled-source` on both the existing SLI export and Day 10 CLI. The independent private JSON snapshot has schema_version 1, release_id, revision, rollout_manifest_sha256, definition_sha256, window_start, window_end, inventory (the original scheduled_inventory object), and coverage (missing_collection_intervals and incidents). The separately authenticated source receipt must include scheduled_observations_sha256 of the exact snapshot bytes. The actual expected occurrences, observed events, reviewed deadlines, exclusions and coverage must match the aggregate; re-use its existing reducer and cutoff checks. Only its digest appears in the provenance/scorecard. Historic reports without this source remain report-only, insufficient for new pilot readiness.
- Failure reproduction: the existing final decision and pilot admission both accepted missing schedule-source evidence; the original snapshot CLI option did not exist. Added regressions for exact bytes, absent input, wrong identity, contradictory inventory/coverage, and final scorecard requirements.
- Boundaries: no hosted operations, real provider calls, telemetry activation, access modification, merge or deploy. Retain all separate request and admitted-completion proof and chronological validation. Independent operator authentication of original schedule snapshots remains mandatory.
- Next: exact-head CI after publication. Actual staging and operated evidence, independent signoffs and production qualification remain outstanding; NO-GO.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Separate scheduled snapshot and exact release/coverage binding |
| Repository-verified | Pending | Local focused/broad and exact-head CI |
| Staging-verified | No | Actual authenticated operated inputs outstanding |
| Production-qualified | No | Qualification and approvals outstanding |
| Activated | No | Not authorized or attempted |

- Local evidence: two false-ready regressions reproduced and missing original-source CLI reproduced; 116 focused tests passed on initial base. Refreshed after #1214 merge, preserving both chronology and scheduled-source regressions. Frozen dev+Coworker dependencies; 2,581 Python tests passed on final base, all 19 mandatory module checks passed with zero skips/failures/errors. AST inventory found no removed functions/classes/tests. Review: source receipt and raw bytes must both match; source identity, cutoff, inventory, and coverage cannot be replaced by an aggregate; legacy readers retained. Exact-head hosted CI still required.
