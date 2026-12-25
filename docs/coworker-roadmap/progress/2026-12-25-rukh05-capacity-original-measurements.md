# Rukh-05: bind original capacity measurements through release handoff

Pass B5/B6: the final pre-pilot capacity result previously reconciled reports
and reviewed receipt hashes, but not the original measurement rows. Use the
existing capacity reducer rather than a parallel metric pipeline.

For a new pilot review, supply both `--simulated-measurements` and
`--live-measurements` to the capacity CLI alongside its existing pilot inputs.
The independent binding's artifact digest inventory must include
`simulated_measurements` and `live_measurements`. Each original file must
reproduce the complete corresponding report; both exact byte digests are
included in the reviewed result. No raw rows are copied into output reports.

Day 10 requires the two original files via
`--capacity-simulated-measurements` and `--capacity-live-measurements` along
with the existing report and binding inputs. It repeats the reduction and
binding validation and retains the original measurement digests in its
scorecard. The admission verifier rejects a READY scorecard without these
digests and the capacity result digest.

Legacy aggregate-only review remains readable but cannot qualify the final
pilot decision; regenerate the review from authentic private originals.
Source changes, differing aggregates and missing files fail closed.
A privately authenticated measurement source, matching candidate, budget,
review and operated staging are still required. No hosted changes or load
were performed.

Verification: frozen Coworker dependencies synced, legacy acceptance and
missing-admission-digest regressions reproduced; 21 focused cases passed.
Broad qualification: 1,825 passed, zero skips/failures/errors, with all
13 mandatory module gates enforced.
