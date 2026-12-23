# CW-20 enforce original candidate time ceiling

- Objective: Part 05 Pass B.4 matched evaluation time budget. Existing candidate ledger validated declared time_limit_seconds and ordered timestamps but could credit a successful draft after the actual ceiling; blind packet could accept missing/late start or failure-status draft.
- Base 88048d286c3da45925bf7f5bc7b29a910fd59440; work branch work/rukh05-day9-frozen-time-ceiling.
- Reuse original Day9 candidate ledger, existing timestamp checks, and blind packet builder; compare exact UTC timedelta against frozen limit. Inclusive boundary, one microsecond late fails; blind draft only for successful bounded attempt. Authentic timeout/failure preserved in denominator even if shutdown finishes late.
- Files: existing Day9 evaluator/test, Day9 operator contract, this note. Day10 final reader remains a distinct follow-on after pending composition; no changes to other gate files.
- TDD: five initially failing cases, two already passing for exact boundary/timezone and retained timeout. Final broad results in PR. Local synthetic development-derived drafts only; no actual heldout material or provider call. Do not edit existing original evidence.
- No comparison victory inferred; authentic independent D timestamps and competitor's per-case compliance remain separate. No activation or hosted mutation.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Original candidate and blind-packet time ceilings. |
| Repository-verified | Pending | Final local test count and hosted CI recorded on PR. |
| Staging-verified | No | No live provider or D run. |
| Production-qualified | No | Independent evidence and other gates outstanding. |
| Activated | No | No deployment or pilot change. |

- Next: independently authenticate original timing and complete the remaining comparator/final-readback validation; preserve negative and timeout receipts.
