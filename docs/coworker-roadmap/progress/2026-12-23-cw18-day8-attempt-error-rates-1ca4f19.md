# CW-18 / Rukh-05: Day 8 attempt error rates

- Objective: preserve error-rate evidence in the existing development
  comparison, including failures that recovered and failed reruns. The
  existing summaries count failure events but do not identify affected
  attempt denominators or rates.
- Base: main `1ca4f19425a0960af97f5ae36b7bb3b3fbb52288` (PR #1154 merged).
  Work branch: `work/rukh05-day8-error-rate-evidence`.
- Change: additive `error_rate_evidence` in each profile and each of its four
  workflow/language cells in the private comparison JSON. Keep event totals
  unchanged. Report primary attempts and all recorded attempts separately;
  count an attempt with multiple error events once for the overall fraction,
  and once for each affected category. The denominator is executions, not
  individual provider calls. An accepted output may have recovered errors.
- Keep known observed counts and measured/recorded coverage visible. Rates are
  null if failure breakdowns or attempt identities are incomplete; missing
  rerun ledger and legacy primary identities cannot be treated as proof of
  zero errors. This change reports observations; it does not redefine quality,
  cost, latency, safety, release or approval policy. No new telemetry export.
- Acceptance: synthetic multiple-event and failed-rerun examples, unknown
  breakdown, missing rerun ledger, legacy schema, and missing first-run ID.
  Five tests reproduced missing or incorrectly reported evidence before their
  corresponding fixes.
- Verification: `uv sync --frozen --group dev --extra coworker`; final
  `uv run --frozen --extra coworker pytest -q -rs` over the observability,
  task economics, telemetry privacy/CI gate, capacity qualification,
  mandatory test gate, main/native governance audits, merge evidence,
  release contract, cohort release gate, independent pilot evaluator and
  Day 10 decision modules: 1,267 passed, no skips. Mandatory JUnit checks
  passed for observability and telemetry privacy. Synthetic only.
- Dependencies: PR #1154's exact-head CI passed; its merged-main CI was still
  in progress when this work started. Day 8 measurements need approved real
  paired profiles, independent receipt custody, reviewed pricing and an
  authorized environment. This patch introduces no model/provider calls.
- Remaining: actual Day 8 rate numerator and denominator remain unknown.
  Private pilot remains NO-GO: native release checks, candidate-bound
  staging backup/restore, deployed identity, blinded 40-case holdout,
  operated recovery and independent release approvals remain unverified.
  See the earlier V-01 Pass A note for exact gate/owner resume points.
  No changes to credentials, permissions, staging, production or feature
  defaults. Repository verification requires exact-head hosted CI.

