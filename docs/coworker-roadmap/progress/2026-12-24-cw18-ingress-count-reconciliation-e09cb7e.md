# CW-18 — independently inventoried ingress request counts

- Objective: Rukh-05 Production Qualification Pass B5 and the reviewed SLO contract require request availability separate from admitted-run completion and scheduled timeliness, with complete denominator, window, exclusions, incident and missing-collection accounting. Existing summary accepted operator aggregate counts, not a producer reconciling individual attempts to responses.
- Dependencies: existing route classes/exclusion policy/aggregate SLI summary/strict private reader and immutable writer. #1187 independently reconciles scheduled occurrences; #1191 adds durable admitted completion diagnostics; these are separate paths. No changes to existing SLI schema or final gate.
- Base main `e09cb7ed6714506052f9af051eb395e72b9942f7`, branch `work/rukh05-ingress-count-reconciliation`, final exact PR head and CI in PR.
- Interface: `reconcile_request_observations` and existing CLI `--sli-request-observations --sli-definition --sli-request-counts`. Strict private input references exact release/revision/rollout and raw reviewed definition digest, window and capture cutoff, route coverage, unique independently inventoried ingress/client attempt keys and classified source receipts, optional matching response/outcome receipts. Reviewed deadline and exclusions enforced. Report-only original aggregate count objects; no raw keys or response/identity evidence exported. Missing response after deadline with complete collection is bad; right-censored or missing collection unknown; late/failed counts bad, known correct within deadline good, unknown eligibility/outcome not success/exclusion. Input/definition byte hashes and immutable output.
- Acceptance: multiple routes with exact deadline, missed response, late/failed outcome, approved negative exclusion, unknown eligibility, missing coverage and right-censored work; duplicate/unknown keys, wrong route/chronology, invalid exclusion/evidence, future cutoff/mismatched definition and non-contract status rejected. Result submits to existing separate aggregate summary; old CLI modes unaffected. Initial RED 18 failed due to missing function/mode; 18 focused passed after implementation; final broad run includes two additional boundary/CLI cases.
- Files: existing observability CLI, existing core observability regressions, SLO documentation, unique progress note.
- Boundaries: strictly local/synthetic, original independent ingress inventory and contract classification/authentic evidence still prerequisites. No new gate, schema, telemetry ingestion, customer data, real request, provider call, hosted change or authorization. Report does not claim complete coverage or observed 99.9%.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Report-only existing CLI source reconciliation |
| Repository-verified | Pending CI | Focused tests; broad counts below |
| Staging-verified | No | Real reviewed observation required |
| Production-qualified | No | Exact candidate, operated evidence and independent approvals missing |
| Activated | No | No flag or deployment changes |

- Residual: independent upstream inventory must detect attempts invisible to application logs; source digest alone does not authenticate data. Actual reviewed contract correctness, source/incident coverage and source ownership are separately required. Continue only genuine dependency-ready work.
- Final broad source verification: 1,348 passed, zero skips/failures/errors; all eight required module checks passed, including 20 new ingress cases.
