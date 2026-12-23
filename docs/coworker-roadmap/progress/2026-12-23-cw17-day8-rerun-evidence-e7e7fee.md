# CW-17 / Rukh-05: retain private Day 8 rerun evidence

- Objective: preserve original per-attempt measures and failure/receipt lineage
  in the private paired development report, not just the aggregate rerun count.
  Pass B.1 of the production qualification brief and #734.
- Base: `e7e7feea1b00e1f6e53bf8ebeed1e4c9c917e2ae` (main); branch
  `work/rukh05-rerun-evidence`. Independent of open #1162's Day 9/10 files.
- Existing interface: `compare_day8_development` in
  `scripts/core_agent_observability.py`. Keep the same report envelope and the
  existing immutable input/receipt hashes, fixed 40 first-run quality outcomes,
  all-attempt costs, quality, latency, safety and approval gates.
- Acceptance: add a private `rerun_evidence` projection to each matched arm,
  ordered by its verified attempt ordinal. Include linkage, usage/receipt and
  output digests, token/time/cost, retry/failure and review fields. Preserve
  failed and incomplete attempts; absent ledger is null rather than an empty
  observed ledger, malformed optional review values are null, arbitrary response
  text is excluded. Do not export per-task records to OpenMetrics or PostHog.
- Initial defect: comparator validated rerun inputs and counted their cost and
  events, but its per-task projection dropped the individual records. Three
  synthetic regressions failed at the omitted key before implementation; all
  three passed after the additive fix. Existing measured summaries unchanged.
- Verification: `uv sync --frozen --group dev --extra coworker`; focused red
  3 failed; green 3 passed. Ran the full existing mandatory Day 8 economics and
  privacy test set plus Day 9/10, freeze, capacity and mandatory gate validators:
  1,596 passed, zero skips/failures/errors. All ten Day 8 JUnit module gates
  passed. `git diff --check` clean; exact PR head/CI recorded at handoff.
- Boundaries: private source projection is not new authentic evidence or human
  approval. D/C must still retain original receipts and independently verify
  actual measured attempts in the approved private store. No provider request,
  telemetry, hosted access mutation, deployment, schema change or activation.
  Rollback: revert the additive projection/tests/docs together; original ledger
  files and existing output fields remain unchanged.
- Status: source implemented/local tests verified. PR CI and independent review
  separate. Pilot remains NO-GO pending authentic staging backup/restore,
  matched release, independent evaluation, recovery/load and approval.
