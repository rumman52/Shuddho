# CW-18 / CW-20 Day 10 reviewed SLI composition

- Scope: Rukh-05 Pass B.5–6. The existing SLI exporter binds reviewed definition, source receipts and frozen runtime; Day 10 previously could return READY without any SLI output. The existing pilot-access verifier also accepted a READY scorecard without an SLI artifact.
- Base: b96f7964e4e5177d66f6a30cc80ee01af41cf3ad. Branch: work/rukh05-final-sli-recomputation.
- Reuse existing SLI summary and provenance; recompute original raw-byte-bound inputs and compare report canonical digest. Match sanitized runtime identity to preserved Day 9 identity; require reconciliation and collection completeness independently for all three measurements. Report-only, no 30-day success prerequisite, no zero-denominator success. Include digest in Day 10 scorecard, require it at existing access verifier, and order owner signoff after the receipt review.
- Red reproduction: missing SLI and wrong candidate accepted by existing final gate, plus three invalid legacy SLI digest values accepted by existing access verifier. Tested with synthetic evidence only.
- Implementation: source and local regressions. Repository CI will run on draft PR; actual reviewed monitoring, source observations, independent evidence and approvals remain outstanding. Staging-verified: no. Production-qualified: no. Activated: no.
- Next: authorized owners capture real source observations and authenticate receipts on exact release; preserve reports and failures. No telemetry activation, paid work, provider transactions, merge or deployment.
