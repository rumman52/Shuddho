from __future__ import annotations

from copy import deepcopy

import pytest

from scripts.cohort_release_gate import evaluate_release
from scripts.cohort_scale_review import ScaleReviewError, validate_quality
from scripts.coworker_model_evidence import ModelEvidenceError, validate_live_model_evidence
from scripts.coworker_quality_evidence import QualityEvidenceError, validate_live_quality_evidence
from live_evaluation_fixtures import budget_evidence, model_evidence, quality_evidence
from test_cohort_release_gate import evidence, rollout
from test_cohort_scale_review import NOW, plan, quality as historical_quality


def validate_quality_report(value):
    return validate_live_quality_evidence(
        value, release_id=value["release_id"], rollout_sha256="b" * 64,
        min_pass_rate=1.0, min_fact_recall=1.0,
        expected_provider_model="deepseek-flash", expected_source_revision="1" * 40,
    )


def validate_model_report(value):
    return validate_live_model_evidence(
        value, release_id=value["release_id"], rollout_sha256="b" * 64,
        expected_provider_model="deepseek-flash", min_pass_rate=1.0,
    )


def change(value, path, replacement):
    target = value
    for part in path[:-1]:
        target = target[part]
    if replacement is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = deepcopy(replacement)


DELETE = object()


@pytest.mark.parametrize("path,replacement", [
    (("results",), DELETE),
    (("results",), []),
    (("cases",), 0),
    (("cases",), True),
    (("cases",), 2.0),
    (("evaluated_cases",), 1),
    (("evaluation_complete",), False),
    (("results", 1, "id"), "quality-en"),
    (("results", 0, "id"), " "),
    (("results", 0, "language"), []),
    (("results", 0, "passed"), False),
    (("results", 0, "passed"), 1),
    (("results", 0, "checks", "schema_valid"), False),
    (("results", 0, "checks", "schema_valid"), 1),
    (("results", 0, "facts_matched"), 1),
    (("results", 0, "facts_matched"), 3),
    (("results", 0, "facts_total"), True),
    (("passed",), 0),
    (("failed",), 1),
    (("languages",), ["en"]),
    (("by_language", "bn"), DELETE),
    (("by_language", "en", "cases"), 2),
    (("by_language", "bn", "required_fact_recall"), 0.5),
    (("results", 0, "tokens"), None),
    (("results", 0, "tokens"), True),
    (("results", 0, "latency_ms"), -1),
    (("results", 0, "latency_ms"), False),
    (("token_usage_complete",), False),
    (("total_tokens",), 0),
    (("average_tokens",), 0),
    (("total_latency_ms",), 0),
    (("p95_latency_ms",), 0),
    (("by_language", "bn", "p95_latency_ms"), 0),
    (("by_language", "bn", "average_tokens"), 0),
    (("budget_failures",), ["token_usage_incomplete"]),
])
def test_live_quality_rejects_summary_contradicting_original_results(path, replacement):
    value = quality_evidence()
    change(value, path, replacement)
    with pytest.raises(QualityEvidenceError):
        validate_quality_report(value)


def test_live_quality_accepts_complete_original_results_and_measured_zeros():
    assert validate_quality_report(quality_evidence()).isoformat() == "2026-09-24T12:00:00+00:00"


@pytest.mark.parametrize("defect", ["empty", "failed_result", "missing_usage"])
def test_canonical_release_cannot_credit_unmeasured_or_failed_quality(defect):
    value = quality_evidence()
    if defect == "empty":
        value.update(cases=0, evaluated_cases=0, evaluation_complete=False,
                     results=[], languages=[], total_tokens=None,
                     token_usage_complete=False, p95_latency_ms=None)
    elif defect == "failed_result":
        value["results"][0].update(passed=False, facts_matched=0)
    else:
        value["results"][0]["tokens"] = None
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert "quality" in result["staging"]["missing"]


@pytest.mark.parametrize("path,replacement", [
    (("generation", "validator_result"), "failed"),
    (("generation", "validator_result"), "PASS"),
    (("generation", "validator_result"), False),
    (("generation", "validator_result"), DELETE),
    (("generation", "error_class"), "quality_evaluation_failed"),
    (("generation", "error_class"), False),
    (("model_error",), "provider_timeout"),
    (("error",), "ValidationError"),
    (("skill_id",), DELETE),
    (("skill_id",), " "),
    (("checks",), {"unrelated_check": True}),
    *[(("checks", key), DELETE) for key in (
        "schema_valid", "task_type_match", "language_match", "source_reference_valid",
        "required_source_coverage", "required_fact_preservation", "forbidden_claim_absence",
        "missing_information_contract", "empty_path_contracts",
    )],
])
def test_canonical_release_rejects_quality_with_failed_or_incomplete_producer_outcome(
    path, replacement,
):
    value = quality_evidence()
    change(value["results"][0], path, replacement)
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert "quality" in result["staging"]["missing"]
    with pytest.raises(QualityEvidenceError):
        validate_quality_report(value)


def test_canonical_release_accepts_additional_original_boolean_quality_checks():
    value = quality_evidence()
    value["results"][0]["checks"]["additional_check"] = True
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "GO_CONTROLLED_COHORT"


QUALITY_DETAIL_FIELDS = (
    "missing_required_terms", "found_forbidden_terms", "empty_path_failures",
)


@pytest.mark.parametrize("field", QUALITY_DETAIL_FIELDS)
def test_canonical_release_rejects_quality_details_contradicting_pass(field):
    value = quality_evidence()
    value["results"][0][field] = ["synthetic original failure detail"]
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert "quality" in result["staging"]["missing"]
    with pytest.raises(QualityEvidenceError):
        validate_quality_report(value)


@pytest.mark.parametrize("field", QUALITY_DETAIL_FIELDS)
@pytest.mark.parametrize("replacement", [
    pytest.param(DELETE, id="missing"),
    pytest.param(None, id="null"),
    pytest.param(False, id="boolean"),
    pytest.param("", id="string"),
    pytest.param({}, id="object"),
    pytest.param([None], id="null-item"),
    pytest.param(["original detail", 1], id="mixed-items"),
])
def test_live_quality_details_require_original_string_arrays(field, replacement):
    value = quality_evidence()
    change(value["results"][0], (field,), replacement)
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert "quality" in result["staging"]["missing"]
    with pytest.raises(QualityEvidenceError):
        validate_quality_report(value)


def test_live_quality_details_allow_empty_arrays_and_zero_required_facts():
    value = quality_evidence()
    for row in value["results"]:
        row.update(facts_total=0, facts_matched=0)
    assert validate_quality_report(value)
    result = evaluate_release(evidence(), rollout(), quality_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "GO_CONTROLLED_COHORT"


@pytest.mark.parametrize("path,replacement", [
    (("results",), DELETE),
    (("results",), []),
    (("cases",), 0),
    (("cases",), True),
    (("evaluated_cases",), 1),
    (("results", 1, "id"), "planner-en"),
    (("results", 0, "passed"), False),
    (("results", 0, "passed"), 1),
    (("results", 0, "actual"), ["email.send"]),
    (("results", 0, "error_code"), "invalid_live_evidence"),
    (("results", 0, "tokens"), None),
    (("results", 0, "tokens"), True),
    (("results", 0, "latency_ms"), -1),
    (("passed",), 1),
    (("failed",), 1),
    (("token_usage_complete",), False),
    (("total_tokens",), 0),
    (("total_latency_ms",), 0),
    (("p95_latency_ms",), 0),
    (("by_language", "bn", "evaluated_cases"), 0),
    (("model_calls",), 1),
    (("budget_failures",), ["total_token_budget"]),
])
def test_live_planner_rejects_summary_contradicting_original_results(path, replacement):
    value = model_evidence()
    change(value, path, replacement)
    with pytest.raises(ModelEvidenceError):
        validate_model_report(value)


@pytest.mark.parametrize("mode", ["live", "live-legacy-planner", "live-runtime-v3"])
def test_live_planner_accepts_actual_producer_modes_and_original_measurements(mode):
    assert validate_model_report(model_evidence(mode=mode)).isoformat() == "2026-09-24T12:00:00+00:00"


def test_canonical_release_cannot_credit_planner_summary_without_original_results():
    value = model_evidence()
    value.update(cases=0, evaluated_cases=0, results=[])
    result = evaluate_release(evidence(), rollout(), model_evidence=value,
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert "model" in result["staging"]["missing"]


@pytest.mark.parametrize("path,replacement", [
    (("evaluated_cases",), DELETE),
    (("results", 0, "decisions"), []),
    (("results", 0, "decisions", 1, "decision"), "next_step"),
    (("results", 1, "decisions", 0, "decision"), "complete"),
    (("results", 0, "decisions", 0, "tokens"), None),
    (("results", 0, "decisions", 0, "latency_ms"), True),
    (("results", 0, "tokens"), 0),
    (("results", 0, "latency_ms"), 18),
    (("model_calls",), 2),
    (("failed_model_calls",), 1),
    (("p95_latency_ms",), 20),
    (("by_language", "en", "p95_latency_ms"), 20),
])
def test_live_v3_reconciles_decision_measurements_not_case_percentiles(path, replacement):
    value = model_evidence(mode="live-runtime-v3")
    change(value, path, replacement)
    with pytest.raises(ModelEvidenceError):
        validate_model_report(value)


def test_historical_full_planner_rows_remain_verifiable_without_new_summary_fields():
    value = model_evidence()
    for field in ("evaluated_cases", "by_language", "token_usage_complete", "total_tokens",
                  "total_latency_ms", "p50_latency_ms", "p95_latency_ms", "p99_latency_ms",
                  "model_calls", "budget_failures"):
        del value[field]
    assert validate_model_report(value)


def test_historical_scale_read_path_is_preserved_but_new_operational_input_is_strict():
    value = historical_quality()
    assert validate_quality(value, plan(), NOW)
    value["rollout_manifest_sha256"] = "b" * 64
    with pytest.raises(ScaleReviewError):
        validate_quality(value, plan(), NOW, rollout_sha256="b" * 64)


MODERN_REPORTS = [
    pytest.param(quality_evidence, validate_quality_report, QualityEvidenceError, id="quality"),
    pytest.param(lambda: model_evidence(mode="live-runtime-v3"),
                 validate_model_report, ModelEvidenceError, id="planner-v3"),
    pytest.param(lambda: model_evidence(mode="live-legacy-planner"),
                 validate_model_report, ModelEvidenceError, id="planner-legacy"),
]


@pytest.mark.parametrize("factory,validate,error", MODERN_REPORTS)
@pytest.mark.parametrize("models", [DELETE, [], ["other-model"], ["deepseek-flash", "deepseek-flash"]])
def test_modern_report_model_inventory_matches_reviewed_provider(factory, validate, error, models):
    value = factory()
    change(value, ("models",), models)
    with pytest.raises(error):
        validate(value)


@pytest.mark.parametrize("path,replacement", [
    (("results", 0, "generation"), DELETE),
    (("results", 0, "generation", "model"), None),
    (("results", 0, "generation", "model"), "other-model"),
    (("results", 0, "generation", "total_tokens"), 10),
    (("results", 0, "generation", "latency_ms"), 20),
])
def test_quality_reconciles_original_generation_metadata(path, replacement):
    value = quality_evidence()
    change(value, path, replacement)
    with pytest.raises(QualityEvidenceError):
        validate_quality_report(value)


@pytest.mark.parametrize("path,replacement", [
    (("results", 0, "model"), DELETE),
    (("results", 0, "model"), []),
    (("results", 0, "model"), ["other-model"]),
    (("results", 0, "decisions", 0, "model"), "other-model"),
])
def test_v3_reconciles_original_case_and_decision_models(path, replacement):
    value = model_evidence(mode="live-runtime-v3")
    change(value, path, replacement)
    with pytest.raises(ModelEvidenceError):
        validate_model_report(value)


@pytest.mark.parametrize("factory,validate,error", MODERN_REPORTS)
@pytest.mark.parametrize("field,replacement", [
    ("cost_rate_microusd_per_1k_tokens", DELETE),
    ("cost_rate_microusd_per_1k_tokens", 0),
    ("cost_rate_microusd_per_1k_tokens", True),
    ("estimated_cost_microusd", DELETE),
    ("estimated_cost_microusd", 0),
    ("estimated_cost_microusd", 10.0),
    ("max_total_tokens", DELETE),
    ("max_total_tokens", 9),
    ("max_total_cost_microusd", DELETE),
    ("max_total_cost_microusd", 9),
    ("effective_token_limit", DELETE),
    ("effective_token_limit", 99),
    ("cost_is_estimate", False),
    ("cost_basis", ""),
])
def test_modern_report_reconciles_supplied_budgets_and_cost_estimate(
    factory, validate, error, field, replacement,
):
    value = factory()
    change(value, (field,), replacement)
    with pytest.raises(error):
        validate(value)


@pytest.mark.parametrize("factory,validate,_error", MODERN_REPORTS)
def test_budget_estimate_uses_existing_rounding_and_allows_exact_limits(factory, validate, _error):
    value = factory()
    value.update(budget_evidence(total_tokens=10, rate=1001, max_tokens=10, max_cost=11))
    assert value["estimated_cost_microusd"] == 11
    assert value["effective_token_limit"] == 10
    assert validate(value)


@pytest.mark.parametrize("factory,validate,error", MODERN_REPORTS)
def test_budget_exhaustion_cannot_hide_later_zero_token_calls(factory, validate, error):
    value = factory()
    observations = [decision for row in value["results"] for decision in row["decisions"]] \
        if value["mode"] == "live-runtime-v3" else value["results"]
    for ordinal, observation in enumerate(observations):
        observation["tokens"] = 10 if ordinal == 0 else 0
    for row in value["results"]:
        if "decisions" in row:
            row["tokens"] = sum(item["tokens"] for item in row["decisions"])
        if "generation" in row:
            row["generation"]["total_tokens"] = row["tokens"]
            value["by_language"][row["language"]]["average_tokens"] = row["tokens"]
    value.update(budget_evidence(max_tokens=10))
    with pytest.raises(error):
        validate(value)


@pytest.mark.parametrize("reported_model", [None, ""])
def test_v3_preserves_producer_configured_model_fallback(reported_model):
    value = model_evidence(mode="live-runtime-v3")
    value["results"][0]["decisions"][0]["model"] = reported_model
    assert validate_model_report(value)


@pytest.mark.parametrize("claims", [
    {"models": ["other-model"]},
    {"max_total_tokens": 9},
    {"cost_rate_microusd_per_1k_tokens": 1000, "estimated_cost_microusd": 0},
    {"cost_rate_microusd_per_1k_tokens": 1000, "max_total_cost_microusd": 9},
])
def test_historical_planner_reconciles_newer_claims_when_supplied(claims):
    value = model_evidence()
    value.update(claims)
    with pytest.raises(ModelEvidenceError):
        validate_model_report(value)


@pytest.mark.parametrize("kind", ["quality", "model"])
@pytest.mark.parametrize("claims", [{"models": ["other-model"]}, {"max_total_tokens": 9}])
def test_canonical_release_rejects_report_with_contradictory_model_or_budget(kind, claims):
    value = quality_evidence() if kind == "quality" else model_evidence(mode="live-runtime-v3")
    value.update(claims)
    result = evaluate_release(evidence(), rollout(), **{kind + "_evidence": value},
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert kind in result["staging"]["missing"]


@pytest.fixture(params=["scripts.agent_eval", "scripts.coworker_quality_eval"])
def evaluation_cli(request, tmp_path, monkeypatch):
    import hashlib
    import importlib
    import json
    import sys

    module = importlib.import_module(request.param)
    cases = tmp_path / "cases.jsonl"
    cases.write_bytes(module.DEFAULT_CASES.read_bytes())
    rollout = tmp_path / "rollout.json"
    rollout.write_text(json.dumps({"release_id": "synthetic-release"}) + "\n", encoding="utf-8")
    output = tmp_path / "evaluation.json"
    args = [module.__name__, "--live", "--cases", str(cases), "--rollout", str(rollout),
            "--release-id", "synthetic-release", "--output", str(output)]
    evaluator = "evaluate_live"
    if module.__name__.endswith("agent_eval"):
        args.append("--runtime-v3")
        evaluator = "evaluate_live_v3"
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setenv("SHUDDHO_SOURCE_REVISION", "a" * 40)
    monkeypatch.setenv("SHUDDHO_AGENT_V3_PLANNER_COST_MICROUSD_PER_1K_TOKENS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-test-key-never-sent")
    monkeypatch.setenv("DEEPSEEK_MODEL", "synthetic-model")
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (cases, rollout)}
    return module, evaluator, cases, rollout, output, hashes


def test_live_evaluation_reports_bind_original_input_snapshots(evaluation_cli, monkeypatch):
    import json
    import stat

    module, evaluator, cases, rollout, output, hashes = evaluation_cli
    async def synthetic_evaluation(rows, **kwargs):
        assert rows  # full fixture read; no provider invoked
        cases.write_text("{}\n", encoding="utf-8")
        rollout.write_text("{}\n", encoding="utf-8")
        return {"pass_rate": 1.0, "required_fact_recall": 1.0, "budget_failures": []}
    monkeypatch.setattr(module, evaluator, synthetic_evaluation)
    module.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["fixture_sha256"] == hashes[cases]
    assert result["rollout_manifest_sha256"] == hashes[rollout]
    assert stat.S_IMODE(output.stat().st_mode) == 0o600


@pytest.mark.parametrize("destination", ["existing", "input", "symlink"])
def test_live_evaluation_refuses_occupied_output_before_provider_call(evaluation_cli, monkeypatch, destination):
    import sys

    module, evaluator, cases, _, output, _ = evaluation_cli
    if destination == "existing":
        output.write_text("prior private receipt\n", encoding="utf-8")
        original = output
    elif destination == "input":
        original = cases
        sys.argv[sys.argv.index("--output") + 1] = str(cases)
    else:
        original = cases
        output.symlink_to(cases)
    before = original.read_bytes()
    called = []
    async def synthetic_evaluation(rows, **kwargs):
        called.append(True)
        return {"pass_rate": 1.0, "required_fact_recall": 1.0, "budget_failures": []}
    monkeypatch.setattr(module, evaluator, synthetic_evaluation)
    with pytest.raises(SystemExit, match="output"):
        module.main()
    assert called == []
    assert original.read_bytes() == before


def test_live_evaluation_preserves_receipt_created_during_generation(evaluation_cli, monkeypatch):
    module, evaluator, _, _, output, _ = evaluation_cli
    async def synthetic_evaluation(rows, **kwargs):
        output.write_text("another private receipt\n", encoding="utf-8")
        return {"pass_rate": 1.0, "required_fact_recall": 1.0, "budget_failures": []}
    monkeypatch.setattr(module, evaluator, synthetic_evaluation)
    with pytest.raises(SystemExit, match="output"):
        module.main()
    assert output.read_text(encoding="utf-8") == "another private receipt\n"


def test_live_evaluation_binds_rollout_bytes_used_for_release_check(evaluation_cli, monkeypatch):
    import json
    from pathlib import Path

    module, evaluator, _, rollout, output, hashes = evaluation_cli
    original_read = Path.read_text
    def read_then_new_snapshot(path, *args, **kwargs):
        content = original_read(path, *args, **kwargs)
        if path == rollout:
            path.write_text('{"release_id":"different-synthetic-release"}\n', encoding="utf-8")
        return content
    monkeypatch.setattr(Path, "read_text", read_then_new_snapshot)
    async def synthetic_evaluation(rows, **kwargs):
        return {"pass_rate": 1.0, "required_fact_recall": 1.0, "budget_failures": []}
    monkeypatch.setattr(module, evaluator, synthetic_evaluation)
    module.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["rollout_manifest_sha256"] == hashes[rollout]


def test_live_evaluation_retains_failed_result_once(evaluation_cli, monkeypatch):
    import json

    module, evaluator, _, _, output, _ = evaluation_cli
    async def synthetic_evaluation(rows, **kwargs):
        return {"pass_rate": 0.0, "required_fact_recall": 0.0, "budget_failures": []}
    monkeypatch.setattr(module, evaluator, synthetic_evaluation)
    with pytest.raises(SystemExit, match="failed"):
        module.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["gate_decision"] == "FAIL"
    assert "pass_rate" in result["gate_failures"]


@pytest.mark.parametrize("script", ["agent_eval.py", "coworker_quality_eval.py"])
def test_documented_direct_offline_command_remains_provider_free(tmp_path, script):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    output = tmp_path / "offline.json"
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    completed = subprocess.run([sys.executable, str(root / "scripts" / script), "--output", str(output)],
                               cwd=root, env=env, text=True, capture_output=True, check=False)
    assert completed.returncode == 0, completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["mode"] == "offline"
    assert result["gate_decision"] == "PASS"


@pytest.mark.parametrize("kind", ["quality", "model"])
@pytest.mark.parametrize("stamp", [
    "2999-01-01T00:00:00Z",
    "2999-01-01T06:00:00+06:00",
    "0001-01-01T00:00:00+14:00",
    "9999-12-31T23:59:59-14:00",
])
def test_canonical_release_rejects_impossible_live_evaluation_generation_time(kind, stamp):
    value = quality_evidence() if kind == "quality" else model_evidence(mode="live-runtime-v3")
    value["generated_at"] = stamp
    validator = validate_quality_report if kind == "quality" else validate_model_report
    error = QualityEvidenceError if kind == "quality" else ModelEvidenceError
    with pytest.raises(error):
        validator(value)
    result = evaluate_release(evidence(), rollout(), **{kind + "_evidence": value},
                              rollout_sha256="b" * 64)
    assert result["decision"] == "NO-GO"
    assert kind in result["staging"]["missing"]


@pytest.mark.parametrize("kind", ["quality", "model"])
def test_live_evaluation_accepts_equivalent_historical_timezone_offset(kind):
    value = quality_evidence() if kind == "quality" else model_evidence(mode="live-runtime-v3")
    value["generated_at"] = "2026-09-24T18:00:00+06:00"
    validator = validate_quality_report if kind == "quality" else validate_model_report
    assert validator(value).isoformat() == "2026-09-24T12:00:00+00:00"
