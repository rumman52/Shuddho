# CW-19 / Rukh-05: preserve exact capacity qualification evidence

- Objective: enforce Pass B.5/B.6 evidence preservation for the existing
  capacity qualification CLI; no new capacity gate or runtime feature.
- Base: main `9c3b96a82108d810ec77fb13b42a38d25f2c77a1` (#1163 merged).
  Branch: `work/rukh05-capacity-evidence`.
- Reproduction: ten controlled synthetic cases failed on the old CLI: existing
  output, input alias, hardlink, and symlink were overwritten; later input
  snapshots were hashed instead of the validated bytes; five non-rollout
  inputs accepted duplicated JSON fields. No real private inputs used.
- Fix: use the existing strict bounded evidence reader and rollout-with-SHA
  helper to parse/hash one stable snapshot per input. Preserve dict-only
  reader interfaces. Pass the six corresponding digests to the existing report.
  Publish through the shared private atomic write-once helper, refusing any
  occupied destination. Negative qualification reports still persist separately.
  No load thresholds, rollout controls, or approval requirements change.
- Acceptance: original files survive refused output alias; later input updates
  cannot change the hashes of the evaluated evidence; ambiguous inputs fail;
  output is mode 0600; negative reports are retained. No live load or provider
  request, external transaction, telemetry, migration, deployment or activation.
- Verification: `uv sync --frozen --group dev --extra coworker`; RED 10 failed,
  GREEN 10 passed, one additional negative-report regression. Broad cohort,
  capacity, scale, rollback/recovery, provider, economics, Day 9/10 and freeze
  suite: 1,127 passed, zero skips/failures/errors. Seven affected mandatory
  module JUnit gates passed. `git diff --check` clean. Exact head/CI at handoff.
- Rollback: revert this source/tests/docs change together, retain original
  receipts and any report already written. A matching digest is evidence
  consistency, not independent authentication. Use protected paths and original
  operated evidence; no private data in GitHub. Stage and pilot remain NO-GO
  pending genuine backup/restore, matched rollout, independent evaluations,
  recovery/load and release approvals.
