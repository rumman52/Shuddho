# Rukh-05: original ingress reconciliation in final SLI evidence

Pass B5: request availability must be measured against the independently
reviewed ingress/client observation boundary. The existing request reducer
now connects to the candidate-bound SLI report and final release reader.

Use the existing ingress reducer to obtain route counts. For the combined
report, provide the original private ingress snapshot as
`--sli-ingress-source` alongside the aggregate, candidate manifest, definition,
rollout and reviewed source receipt. The receipt must include its exact
`request_observations_sha256`. The report compiler repeats the reduction,
checks window alignment, compares every route count and requires review
after the observation cutoff. Only the digest is retained, not the private
request IDs or raw rows.

Day 10 requires the same original input and repeats the check; the scorecard
retains `sli_request_observations_sha256` and pilot admission requires it.
Legacy aggregate-only reports remain readable but do not establish release
qualification. This change does not turn a short observation window into
a 30-day availability claim or prove the source independently authenticated
its inventory. The admitted-run completion reduction remains a separate
source contract. No hosted monitoring, provider call or activation performed.

Verification: frozen Coworker dependencies synced; aggregate-only final
acceptance and missing/malformed ingress admission digest reproduced red;
19 focused cases passed. Broad verification: 1,845 passed, zero skips,
failures or errors; all 13 mandatory module gates passed.
