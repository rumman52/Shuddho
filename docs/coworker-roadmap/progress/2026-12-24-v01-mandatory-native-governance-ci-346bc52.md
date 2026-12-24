# V-01 mandatory native governance CI coverage

- Objective: Part 05 Pass A.1–4, fail-closed source test execution. Current lightweight job ran the broad Python suite but mandatory runtime/governance diagnostic check did not name the five native governance modules or enforce zero skips for them.
- Refreshed base 346bc52fe87398d0e4f9c99663e84e031bbb79dc (#1177 merged); work branch work/rukh05-mandatory-native-governance-coverage.
- Extend existing `Require runtime import and governance diagnostic contracts without skips` step (no new CI job/gate and no existing tests/checks removed). Include main protection audit, native protection diagnostic, historical merge evidence, Day 1 drift, and governance credential redirect boundary modules in existing JUnit file. Run mandatory checker per module; existing always-run artifact upload unchanged.
- Test contract pins exact selectors, required-module checks, no continue-on-error and JUnit preservation. Initial RED: five omitted-module assertions. Reproduce on exact lightweight frozen dependency group (after required full dev/Coworker sync) and check source gate/related contracts.
- Files: existing CI workflow, CI runtime dependency contract tests and this note. No ruleset, credential, native merge attempt, deployment or approval changes. Local fixtures and historical synthetic governance evidence only.
- Exact checks: 310 focused tests and all seven mandatory gates, 729 broader tests, both rerun on the refreshed main base. No failures/skips (final verified count on PR).

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Yes | Existing CI step requires five named governance regression modules. |
| Repository-verified | Pending | Exact local checks and hosted CI on PR. |
| Staging-verified | No | Native policy and operated staging evidence required. |
| Production-qualified | No | Authentic live enforcement and release evidence outstanding. |
| Activated | No | No native policy or product activation. |

- Next: inspect actual exact-head CI artifact and independent administrator read-only enforcement evidence. The source gate verifies tests, not live policy.
