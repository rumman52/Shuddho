# Rukh-05: original admitted-run completion evidence

Pass B5 follow-up to the ingress integration. The independent original
admission/terminal reducer is now available on main. Reuse it in the same final
SLI reporting and decision path, rather than a competing report or PR.

For a combined report, the original admitted/terminal source and reviewed
workflow policy are supplied as `--sli-admitted-source` and
`--sli-admitted-policy`, alongside the original ingress and other reviewed
inputs. The source receipt binds both `admitted_observations_sha256` and
`admitted_policy_sha256`. The reader checks the complete derived admitted
counts, same window, observed-through boundary and all original terminal
review timestamps against the independent aggregate review. The exact
digests enter the final scorecard and are required by the pilot verifier.
No original run IDs, private reviews or workflow policy rows are exported.

An ingress-only or aggregate-only report can be read for historical review
but cannot qualify the final pilot. Synthetic tests exercise source and
policy byte drift, changed aggregate counts, delayed reviews after the
receipt, wrong workflow deadlines and missing originals. Real independent
collection, authorized monitoring and a matching staging candidate remain
required. No hosted measurements, user data or activation performed.

Verification: ingress-only acceptance and missing/malformed admission
digest cases reproduced red; 25 focused cases passed. Combined refreshed
branch broad qualification: 1,892 passed, zero skips/failures/errors;
all 14 mandatory test gates passed, including the original admitted reducer.
