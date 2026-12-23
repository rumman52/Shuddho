# CW-18 exact runtime identity evidence

- Objective: Part 05 Pass B.2/B.5 freeze the complete API/worker runtime identity when measuring request availability, admitted completion and scheduling timeliness.
- Base: 0e49b1f69d55174606c7b9d21a08f15e540eafe5. #1172 binds reviewed SLI definitions and source receipts but only revision/rollout; same source can be rebuilt with different image/model/schema.
- Work branch: work/rukh05-sli-runtime-identity. Existing report-only CLI and canonical Day 9 runtime validator reused, no second gate/collector.
- New input: optional sanitized `--sli-candidate-manifest`; both reviewed receipts version 2 must bind exact byte digest. Legacy v1 remains report-only and explicitly unverified for full runtime. Valid candidate matches rollout 43 boolean flags and identity revision, schema, image/model/readback/registry digests.
- Files: existing observability script, tests, SLO contract, this note.
- TDD: 7 initially failing assertions for missing candidate mode/identity status and drift rejection. Additional regression tests prevent omission of version-2 envelope.
- Scope: offline synthetic aggregate inputs and sanitized runtime identity only. No heldout inputs, provider calls, telemetry activation, credentials or hosted mutations; no claims of runtime attestation. Owners C/D still authenticate the actual evidence.
- Default off/rollback: no switches changed. Preserve prior artifacts; incomplete SLI remains report-only. No observed 99.9% claim from fixture counts.

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Runtime snapshot matching in existing SLI exporter. |
| Repository-verified | Pending | Exact test results and CI on PR. |
| Staging-verified | No | Actual candidate/source observation absent. |
| Production-qualified | No | Other Part 05 gates and approvals remain outstanding. |
| Activated | No | No telemetry or pilot admission. |

- Next action: independent owner records real approved runtime and SLI source; then compose original evidence into Day 10 without weakening required safety, recovery, or pilot authorization.
