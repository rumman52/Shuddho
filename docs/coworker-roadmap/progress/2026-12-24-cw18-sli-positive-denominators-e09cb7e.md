# CW-18 — require measurable denominators for reviewed SLIs

- Objective: Rukh-05 Production Qualification B5/B6 requires distinct measured availability, admitted completion and scheduled timeliness. An empty/excluded-only interval can reconcile counts and have complete collection yet no measurable ratio. The existing final Day10 gate only checked completeness flags and therefore returned ready with zero eligible observations or inconsistent/missing ratios.
- Main base `e09cb7ed6714506052f9af051eb395e72b9942f7`, branch `work/rukh05-sli-positive-denominators`, exact PR head and CI in PR. Dependencies: #1184 original input recomputation merged; #1187 schedule, #1195 ingress, #1196 admitted source helpers separate open changes.
- Interface: preserve original source recomputation and existing SLI summary schema, route set, candidate and approval rules. Require nonnegative integer numerator/bad count, positive exact reconciled eligible denominator and the source summary's actual ratio for every reviewed route, pooled request observations and each work SLI. No new SLO target, threshold relaxation, automatic enrollment or claim of 99.9%. A short but measured observation remains supported under unchanged policy.
- Acceptance: four genuine zero-eligible reports with otherwise complete counts/flags, plus missing ratio, inconsistent ratio/denominator, boolean/negative count. All nine cases falsely returned ready on baseline, then 21 focused tests passed. Existing positive short-window fixture remains valid.
- Files: existing Day10 evaluator, existing Day10 regression module, SLO contract, unique task note. No existing test removed.
- Verification: exact 12 open PR heads #1185–#1196 applied in ascending order to an isolated local detached preview of main; all patches clean, staged tree ef70b87b546a61f36193dd87c68450a9a179a345. Combined qualification/evaluation/observability/staging-source suite passed 2,093 tests, zero skips, all eight required module checks. The proposed new fix applies cleanly to the same preview; additional combined and standalone checks below. Preview is NOT main, a new aggregate PR, or live qualification.
- Boundaries: actual staging remains unqualified: current schema 0070, no Render background worker, staging API old source, main-ci audit explicitly not release-qualified. No hosted mutation, deployment, provider expense or real source custody. Independent live observations and approvals remain essential.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing final gate rejects unmeasurable/inconsistent observations |
| Repository-verified | Pending exact CI | Local focused/broad and composite source verification |
| Staging-verified | No | Candidate-matched independent operated SLI missing |
| Production-qualified | No | Full V-01/native and operated evidence not given |
| Activated | No | No changes to runtime or membership |

- Next: review exact-head CI independently; integrate source patches only through authorized review, then obtain real live evidence.
- Standalone broad verification: 1,193 passed, zero skips/failures/errors; all seven required-module gates passed.
- Combined local preview of the same 12 exact PR changes plus this implementation/tests/docs (without this progress note): tree 7aaa5ad830607f5c298d5662c7f4d67713b22323, 2,102 passed, zero skips/failures/errors; eight mandatory module gates passed. Still not merged or an operated release.
