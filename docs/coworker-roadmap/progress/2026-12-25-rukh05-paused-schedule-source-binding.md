# Rukh-05: revalidate original scheduled pause evidence

Pass B5 uses Package 03's existing read-only Day 7/8 scheduled-opportunity
gate. Day 10 formerly accepted a summary of zero executions and an
observed due time without reconciling the original receipts.

Supply the three original private daily/paused receipts via
`--pause-day7`, `--pause-day8`, and `--pause-original`. Bind their
exact byte digests in the existing paused-schedule receipt's
`source_artifact_sha256` map (keys day7, day8, pause). The Day 10 reader
runs the existing two-day gate, checks the candidate revision, rollout,
schema and provider/model, then matches the original schedule identity
and pause/due/observation instants. The existing gate enforces a pause
before the due time and observation after the entire catch-up window,
with no new occurrence, run or notification. Only the sanitized summary
and digests proceed to Day 10; original owner and document identifiers
are not copied into the output.

Separate `temporal_trace_sha256` and `transport_trace_sha256` claims
remain mandatory and distinct. The API history cannot prove natural
timer origin or actual absence of downstream delivery; the operator must
independently authenticate those traces and the source records. No
schedule, live run, source record or delivery was operated in these tests.

Verification: frozen Coworker dependencies synced; six false-ready cases
reproduced red; 17 focused checks passed. Broad qualification including the
existing two-day gate: 2,183 tests passed, zero skips/failures/errors;
all 15 mandatory-module gates passed.
