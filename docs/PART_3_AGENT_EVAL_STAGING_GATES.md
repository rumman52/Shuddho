# Agent Evaluation and Production Staging Gates

This increment converts Coworker release readiness from an informal checklist into repeatable evidence.

## What CI proves

CI runs the existing Coworker integration suite plus `scripts/agent_eval.py` in offline mode.

The offline evaluation:
- uses only checked-in, non-sensitive fixtures;
- exercises the server-owned bounded routing contract;
- verifies the exact expected tool sequence;
- rejects consequential tools such as `email.send` and `calendar.create` from ordinary planning cases;
- includes English plus mixed-language cases so multilingual regressions are visible without claiming broad language quality coverage.

CI is application-contract evidence only. It does not prove real DeepSeek output quality, production identity, storage, Temporal, backups, or provider integrations.

## Live planner evaluation

Run only in controlled staging with a backend-only `DEEPSEEK_API_KEY`:

```bash
export SHUDDHO_SOURCE_REVISION=<40-character-deployed-git-sha>
export DEEPSEEK_MODEL=<reviewed-model-id>
export SHUDDHO_AGENT_V3_PLANNER_COST_MICROUSD_PER_1K_TOKENS=<reviewed-positive-rate>
uv run --extra coworker python scripts/agent_eval.py --live --runtime-v3 --release-id coworker-cohort-001 --rollout /secure/release/cohort-rollout.json --min-pass-rate 1.0 --max-total-tokens 100000 --max-total-cost-microusd 500000 --output /secure/release/agent-eval-v3.json
```

Do not run paid live evaluation in CI. Do not add user prompts, user files, secrets, hidden reasoning, or production data to the fixture set or generated artifacts.
Both live collectors bind fixture and rollout digests to the exact bounded bytes
used for the evaluation. Provide a new output file for each authorized run in
its protected evidence directory. An occupied output path (including an input
alias) is refused before any model call; private write-once publication also
refuses a path that becomes occupied later. Preserve failed evaluation reports
as original receipts. Offline CI output behavior is unchanged. Hashes establish
which input bytes were used, not independent proof of the actual provider run.


The initial release threshold is 100% on this deliberately small contract set. Expanding the fixture set is preferred over lowering the threshold when new tools or languages are introduced.

## Curated multilingual output-quality evaluation

Routing correctness is necessary but not sufficient. Before broader production enablement, run the checked-in Coworker quality suite through the configured DeepSeek draft model:

```bash
export SHUDDHO_SOURCE_REVISION=<40-character-deployed-git-sha>
export SHUDDHO_AGENT_V3_PLANNER_COST_MICROUSD_PER_1K_TOKENS=<reviewed-positive-rate>
uv run --extra coworker python scripts/coworker_quality_eval.py --live --release-id coworker-cohort-001 --rollout /secure/release/cohort-rollout.json --min-pass-rate 1.0 --min-fact-recall 1.0 --max-average-tokens 20000 --max-p95-latency-ms 90000 --max-total-tokens 100000 --max-total-cost-microusd 500000 --output /secure/release/coworker-quality-eval.json
```

The initial synthetic suite covers English, Bangla, Spanish, and Arabic. It objectively checks schema validity, requested language, required fact preservation, known unsupported-claim absence, provenance references, missing-information behavior, latency, and token use. The report includes independent per-language pass/fact-recall results. The live runner requires a positive reviewed cost rate, a total-token ceiling and a total micro-USD ceiling; missing token usage stops subsequent provider calls. It does not use an LLM judge or claim universal language quality.

CI runs the same scorer against fixed known-good drafts without paid provider calls.

## Production staging gate

First verify the checked-in release templates still match the canonical capability contract:

```bash
uv run python -m scripts.release_contract_check
```

Then copy `docs/staging-evidence.template.json` outside the repository and replace only the evidence required by the reviewed rollout with:

```json
{"status":"passed","evidence":"ticket/run/dashboard reference"}
```

Unused optional capability records may remain `pending`; the final cohort gate derives the required set from the rollout manifest.

Then run:

```bash
uv run python scripts/staging_gate.py --evidence /secure/path/staging-evidence.json --require-research --require-actions
```

The command exits non-zero and reports `NO-GO` until every required gate passes.

Required base evidence:
- repository CI including Coworker/Temporal recovery;
- managed identity and owner-isolation validation;
- TLS PostgreSQL and migrations;
- private object storage and owner-scoped downloads;
- production Temporal plus worker restart/replay validation;
- live DeepSeek call and live planner evaluation;
- curated multilingual live output-quality/fidelity evaluation;
- backup/restore exercise;
- retention/deletion exercise;
- two-branch parallel restart with no duplicate tasks/artifacts;
- fan-in dependency enforcement;
- feature-flag rollback from v2 to v1.

Research and approved-action evidence is required only when those capabilities are intended to be enabled. The canonical optional-capability contract in `scripts/release_contract.py` defines the supported staging evidence IDs, dependency requirements, provider requirements, and exact feature kill switches.

## Minimum conditions to enable Coworker

Do not enable `SHUDDHO_COWORKER_ENABLED` or `SHUDDHO_AGENT_RUNTIME_ENABLED` for general production traffic unless the staging gate returns `GO`.

For the first production cohort:
- keep intelligent planning, memory, handoffs, dependency graph, parallel execution, research, and actions independently flaggable;
- enable only capabilities with completed evidence;
- begin with a small approved cohort;
- retain an immediate flag rollback path;
- monitor queue age, task success, provider errors, retries, latency, token use, storage growth, and action outcomes.

A green gate authorizes a controlled rollout, not unrestricted autonomy or a global scale claim.


### Runtime v3 live planner evaluation contract

The Runtime v3 live path is manual and opt-in. It requires:

- a backend-only `DEEPSEEK_API_KEY` and an explicitly selected `DEEPSEEK_MODEL`;
- a full 40-character `SHUDDHO_SOURCE_REVISION` matching the deployed candidate;
- a rollout manifest whose `release_id` matches `--release-id`;
- a reviewed positive blended effective rate in `SHUDDHO_AGENT_V3_PLANNER_COST_MICROUSD_PER_1K_TOKENS`;
- explicit total token and micro-USD budgets. Defaults are 100,000 tokens and 500,000 micro-USD; operators must lower or raise them only with an approved budget.

The evaluator does not execute provider tools. It asks the live planner for each expected step, supplies only synthetic completed observations between decisions, checks the selected tool against the server tool surface and fixture forbidden-tool list, and requires a final completion decision. It also checks safe no-tool decisions, required context facts, forbidden prompt-injection terms and memory-proposal source IDs. Missing usage accounting fails the run and stops further model calls.

The checked-in fixtures are synthetic and must not contain user prompts, files, credentials or production data. Do not invoke the paid live command in ordinary CI or against production.
