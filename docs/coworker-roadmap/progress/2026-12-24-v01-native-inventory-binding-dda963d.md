# V-01 — Match native policy inventory and captured rule details

- Objective: Rukh-05 Pass A.3–4 requires precise native policy configuration findings and independently verified effective governance. The supplementary non-mutating native audit previously discarded the supplied ruleset inventory when separate details were given and could accept mismatched, incomplete, duplicated or ambiguous snapshots as a configuration candidate.
- Base: `dda963db4db612588b9c4d1f4dea1d971024040f`; branch `work/rukh05-native-governance-receipts`. Uses different paths from #1170–1172.
- Implementation: reuse the existing bounded, no-follow, duplicate-rejecting Day 1 snapshot reader via a value-level helper preserving the object-only interface. Match unique positive inventory IDs to all supplied details; include exact raw snapshot digests and inventory status, and label details-only results explicitly. The live read-only inventory validates each returned detail ID against the requested listing. Preserve configuration-only result and nonzero exit codes; no native merge enforcement or approval claim.
- Regression: eight cases reproduced inconsistent inventory, substituted detail, ambiguous JSON or missing snapshot provenance. Eight pass; extra details-only and linked-input regressions. All pre-existing native and Day 1 tests retained.
- Verification: frozen Coworker/dev dependency sync; initial focused 90 passed before two extra tests; final 12-module suite 845 passed, zero skips/failures/errors. Every module verified against fresh JUnit output. Diff reviewed.
- Files: native diagnostic, shared Day 1 reader, native regression tests, V01 runbook and this unique note. No actual ruleset, credential, approval or branch policy mutation. Fake API inputs and local fixture files only; no actual live governance exercise.
- Remaining: real native release rules and positive/negative controls must be independently reviewed. Main CI is not release qualification; exact current-head review, protected required checks and no bypass remain mandatory.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Complete | Exact inventory/snapshot consistency and diagnostics |
| Repository-verified | Local pass; hosted CI/review pending | 845 tests; 12 module gates |
| Staging-verified | Not claimed | No operated verification |
| Production-qualified | NO-GO | Effective governance and other hosted evidence outstanding |
| Activated | No | No policy or authority changes |

Next: review exact-head CI and independently capture/read actual native settings; retain precise blocked status until required real control evidence exists. Continue other independent tasks.
