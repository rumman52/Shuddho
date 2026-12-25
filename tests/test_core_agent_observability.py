from __future__ import annotations

import json
import hashlib

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for Agent economics tests")

from services.coworker.agent_schemas import AgentRunCreate
from services.coworker.auth import Principal
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.errors import CoworkerError
from services.coworker.models import AgentDecision, AgentRun
from services.coworker.migrate import upgrade
from services.coworker.schemas import TaskCreate
from scripts.core_agent_observability import aggregate, collect_snapshot, compare_day8_development, estimated_cost_microusd, main, render_openmetrics

ISSUER = "https://identity.example.test/auth/v1"


def make_container(tmp_path, **overrides):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'phase10.sqlite3'}",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        local_storage_path=tmp_path / "objects",
        agent_runtime_enabled=True,
        agent_runtime_v3_enabled=True,
        intelligent_planner_enabled=True,
        **overrides,
    )
    settings.validate()
    upgrade(settings.database_url)
    value = Container.create(settings)
    return value


def owner(container, subject="phase10"):
    return container.repository.ensure_account(
        Principal(ISSUER, subject, 4102444800)
    )["account_id"]


def create_run(container, account_id, key="phase10-run"):
    return container.agent.create(
        account_id,
        AgentRunCreate(goal="Prepare a bounded project document.", output_language="en"),
        key,
    )[0]

def test_total_model_call_budget_spans_planner_and_child_tasks(tmp_path):
    container = make_container(
        tmp_path,
        max_agent_model_calls_per_run=1,
        max_agent_v3_planner_calls=1,
        agent_v3_planner_token_budget=1000,
        max_agent_tokens_per_run=1000,
    )
    account_id = owner(container)
    run = create_run(container, account_id)
    reservation = container.agent.reserve_planner(run["id"], 10)
    assert reservation["call"] == 1

    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(
            instruction="Draft the bounded output.",
            notes="Phase 10 bounded child model budget test.",
            output_language="en",
        ),
        "phase10-child-task",
        enqueue=False,
        agent_run_id=run["id"],
        agent_step_id=None,
    )
    with pytest.raises(CoworkerError) as error:
        container.repository.reserve_model(task["id"], 10)
    assert error.value.code == "agent_model_call_limit"
    assert error.value.status_code == 429

def test_cost_budget_is_fail_closed_before_provider_call(tmp_path):
    container = make_container(
        tmp_path,
        agent_v3_planner_cost_microusd_per_1k_tokens=1000,
        max_agent_cost_microusd_per_run=5,
        agent_v3_planner_token_budget=100,
        max_agent_tokens_per_run=100,
    )
    account_id = owner(container, "cost")
    run = create_run(container, account_id, "phase10-cost")
    with pytest.raises(CoworkerError) as error:
        container.agent.reserve_planner(run["id"], 6)
    assert error.value.code == "agent_cost_limit"
    assert error.value.status_code == 402

def test_tool_budget_is_exposed_by_runtime_v3(tmp_path):
    container = make_container(tmp_path, max_agent_tool_calls_per_run=1)
    account_id = owner(container, "tools")
    run = create_run(container, account_id, "phase10-tools")
    remaining = container.agent.v3_remaining_budget(run["id"])
    assert remaining["tool_steps_remaining"] == 1

def test_observability_record_has_required_phase10_fields(tmp_path):
    container = make_container(tmp_path)
    account_id = owner(container, "observe")
    run = create_run(container, account_id, "phase10-observe")
    snapshot = collect_snapshot(container.settings, window_minutes=60)
    record = next(item for item in snapshot["records"] if item["run_id"] == run["id"])
    required = {
        "run_id", "model", "tokens", "latency_ms", "tool_calls",
        "tool_latency_ms_total", "retries", "routing_decision", "approval_waits",
        "provider_failures", "cost_microusd", "completion_state",
    }
    assert required <= set(record)
    assert record["routing_decision"] == "agent_run"
    assert snapshot["dashboard"]["budgets"]["max_runtime_seconds"] == 1800

def test_dashboard_covers_reliability_economics_and_transaction_unknown():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
    )
    records = [
        {
            "completion_state": "completed", "tool_calls": 2, "tool_failures": 0,
            "model_calls": 2, "model_failures": 0, "latency_ms": 100,
            "tokens": 500, "cost_microusd": 20, "duplicate_attempts": 0,
            "outcome_unknown": 0, "abandoned": False, "provider_failures": 0,
        },
        {
            "completion_state": "failed", "tool_calls": 1, "tool_failures": 1,
            "model_calls": 1, "model_failures": 1, "latency_ms": 300,
            "tokens": 700, "cost_microusd": 40, "duplicate_attempts": 1,
            "outcome_unknown": 1, "abandoned": True, "provider_failures": 2,
        },
    ]
    transactions = [
        SimpleNamespace(state="confirmed"),
        SimpleNamespace(state="outcome_unknown"),
    ]
    dashboard = aggregate(records, transactions, settings)
    assert dashboard["runs"]["success_rate"] == 0.5
    assert dashboard["runs"]["p50_latency_ms"] == 100
    assert dashboard["runs"]["p95_latency_ms"] == 300
    assert dashboard["runs"]["p99_latency_ms"] == 300
    assert dashboard["runs"]["average_steps"] == 1.5
    assert dashboard["runs"]["token_consumption"] == 1200
    assert dashboard["runs"]["average_cost_microusd"] == 30
    assert dashboard["tools"]["failure_rate"] == pytest.approx(1 / 3, abs=1e-6)
    assert dashboard["models"]["failure_rate"] == pytest.approx(1 / 3, abs=1e-6)
    assert dashboard["transactions"]["outcome_unknown"] == 1

def test_openmetrics_is_label_free_and_exports_transaction_unknown():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
    )
    dashboard = aggregate([], [SimpleNamespace(state="outcome_unknown")], settings)
    text = render_openmetrics({"dashboard": dashboard})
    assert "shuddho_core_agent_run_success_ratio NaN" in text
    assert "shuddho_transactions_outcome_unknown 1" in text
    assert "{" not in text
    assert "run_id" not in text
    assert text.endswith("# EOF\n")

def test_invalid_phase10_budget_configuration_is_rejected():
    base = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
    )
    with pytest.raises(ValueError, match="hard Core Agent ceiling"):
        replace(base, max_agent_tool_calls_per_run=9).validate()
    with pytest.raises(ValueError, match="MAX_MODEL_CALLS_PER_RUN"):
        replace(base, max_agent_model_calls_per_run=3, max_agent_v3_planner_calls=4).validate()
    with pytest.raises(ValueError, match="MAX_TOKENS_PER_RUN"):
        replace(base, max_agent_tokens_per_run=20000, agent_v3_planner_token_budget=24000).validate()

def test_dashboard_reports_model_tool_latency_and_retry_rate():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
    )
    records = [{
        "completion_state": "completed",
        "tool_calls": 2,
        "tool_failures": 0,
        "model_calls": 3,
        "model_failures": 0,
        "latency_ms": 500,
        "tokens": 900,
        "cost_microusd": 30,
        "duplicate_attempts": 0,
        "outcome_unknown": 0,
        "abandoned": False,
        "provider_failures": 0,
        "retries": 1,
        "dispatch_retries": 3,
        "token_direction_breakdown_available": True,
        "input_tokens": 100,
        "output_tokens": 200,
        "model_latency_ms": [100, 200, 300],
        "tool_latency_ms": [20, 40],
    }]
    dashboard = aggregate(records, [], settings)

    assert dashboard["models"]["p50_latency_ms"] == 200
    assert dashboard["models"]["p95_latency_ms"] == 300
    assert dashboard["models"]["p99_latency_ms"] == 300
    assert dashboard["tools"]["p50_latency_ms"] == 20
    assert dashboard["tools"]["p95_latency_ms"] == 40
    assert dashboard["runs"]["retry_rate"] == pytest.approx(1 / 5, abs=1e-6)
    assert dashboard["runs"]["dispatch_retry_attempts"] == 3
    assert dashboard["runs"]["input_token_consumption"] == 100
    assert dashboard["runs"]["output_token_consumption"] == 200
    assert dashboard["runs"]["token_direction_coverage"] == 1.0

def test_unpriced_model_usage_is_not_reported_as_zero_cost():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        agent_v3_planner_cost_microusd_per_1k_tokens=0,
    )
    assert estimated_cost_microusd(1000, settings) is None

def test_openmetrics_exports_latency_and_retry_metrics_without_labels():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
    )
    dashboard = aggregate([{
        "completion_state": "completed",
        "tool_calls": 1,
        "tool_failures": 0,
        "model_calls": 1,
        "model_failures": 0,
        "latency_ms": 100,
        "tokens": 100,
        "cost_microusd": 10,
        "duplicate_attempts": 0,
        "outcome_unknown": 0,
        "abandoned": False,
        "provider_failures": 0,
        "retries": 0,
        "dispatch_retries": 2,
        "token_direction_breakdown_available": True,
        "input_tokens": 30,
        "output_tokens": 70,
        "model_latency_ms": [25],
        "tool_latency_ms": [10],
    }], [], settings)
    text = render_openmetrics({"dashboard": dashboard})

    assert "shuddho_core_agent_model_latency_p50_ms 25" in text
    assert "shuddho_core_agent_tool_latency_p95_ms 10" in text
    assert "shuddho_core_agent_retry_rate 0" in text
    assert "shuddho_core_agent_dispatch_retry_attempts 2" in text
    assert "shuddho_core_agent_input_token_consumption 30" in text
    assert "shuddho_core_agent_output_token_consumption 70" in text
    assert "shuddho_core_agent_token_direction_coverage 1" in text
    assert "{" not in text
    assert "run_id" not in text

def test_unknown_cost_rate_propagates_as_unavailable_not_zero():
    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        agent_v3_planner_cost_microusd_per_1k_tokens=0,
    )
    dashboard = aggregate([{
        "completion_state": "completed",
        "tool_calls": 0,
        "tool_failures": 0,
        "model_calls": 1,
        "model_failures": 0,
        "latency_ms": 100,
        "tokens": 500,
        "cost_microusd": None,
        "duplicate_attempts": 0,
        "outcome_unknown": 0,
        "abandoned": False,
        "provider_failures": 0,
        "retries": 0,
        "model_latency_ms": [50],
        "tool_latency_ms": [],
    }], [], settings)

    assert dashboard["runs"]["cost_estimate_complete"] is False
    assert dashboard["runs"]["total_cost_microusd"] is None
    assert dashboard["runs"]["average_cost_microusd"] is None
    text = render_openmetrics({"dashboard": dashboard})
    assert "shuddho_core_agent_average_cost_microusd NaN" in text

def test_snapshot_includes_persisted_planner_inference_latency(tmp_path):
    container = make_container(
        tmp_path,
        agent_v3_planner_cost_microusd_per_1k_tokens=1000,
    )
    account_id = owner(container, "planner-latency")
    run = create_run(container, account_id, "planner-latency-run")
    now = datetime.now(timezone.utc)
    with container.repository.sessions.begin() as db:
        saved_run = db.get(AgentRun, run["id"])
        saved_run.state = "completed"
        saved_run.planner_calls = 1
        saved_run.planner_tokens = 10
        saved_run.planner_actual_tokens = 10
        saved_run.planner_cost_microusd = 10
        saved_run.updated_at = now
        db.add(AgentDecision(
            run_id=run["id"],
            sequence=1,
            owner_id=account_id,
            planner_call=1,
            decision_type="next_step",
            payload={"decision": "next_step", "tool": "document.create", "objective": "Create a report."},
            model="test-model",
            prompt_sha256="a" * 64,
            tool_schema_sha256="b" * 64,
            observation_count=0,
            total_tokens=10,
            cost_microusd=10,
            latency_ms=37,
        ))

    snapshot = collect_snapshot(container.settings, now=now)
    record = snapshot["records"][0]

    assert record["model_latency_ms"] == [37]
    assert record["model_latency_ms_p50"] == 37
    assert record["model_latency_coverage"] == 1.0
    assert snapshot["dashboard"]["models"]["p95_latency_ms"] == 37

def test_v3_planner_preserves_provider_token_directions():
    import asyncio
    import httpx

    from services.coworker.agent_planning_model import DeepSeekAgentPlanner, PlannerFailure

    settings = Settings(
        database_url="sqlite://",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        deepseek_api_key="test-only-placeholder",
    )
    response_body = {
        "choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps({"decision": "wait", "wait_seconds": 1})},
        }],
        "usage": {"total_tokens": 50, "prompt_tokens": 30, "completion_tokens": 20},
    }
    planner = DeepSeekAgentPlanner(
        settings,
        httpx.MockTransport(lambda _: httpx.Response(200, json=response_body)),
    )
    decision, total, _latency, evidence = asyncio.run(planner.decide(
        "Prepare a bounded project report.",
        [],
        [],
        remaining_budget={},
        dependencies={},
    ))
    assert decision.decision == "wait"
    assert total == 50
    assert evidence["input_tokens"] == 30
    assert evidence["output_tokens"] == 20

    invalid_body = {
        "choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps({"decision": "next_step"})},
        }],
        "usage": {"total_tokens": 50, "prompt_tokens": 30, "completion_tokens": 20},
    }
    invalid = DeepSeekAgentPlanner(
        settings,
        httpx.MockTransport(lambda _: httpx.Response(200, json=invalid_body)),
    )
    with pytest.raises(PlannerFailure) as failure:
        asyncio.run(invalid.decide(
            "Prepare a bounded project report.",
            [],
            [],
            remaining_budget={},
            dependencies={},
        ))
    assert failure.value.input_tokens == 30
    assert failure.value.output_tokens == 20

def test_snapshot_directional_usage_sums_complete_calls(tmp_path):
    container = make_container(tmp_path)
    account_id = owner(container, "token-directions")
    run = create_run(container, account_id, "token-directions-run")

    planner = container.agent.reserve_planner(run["id"], 100)
    container.agent.settle_planner_capacity(
        run["id"], planner["call"], 50,
        input_tokens=30, output_tokens=20,
    )
    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(
            instruction="Draft the bounded output.",
            notes="Directional usage persistence test.",
            output_language="en",
        ),
        "token-directions-child",
        enqueue=False,
        agent_run_id=run["id"],
        agent_step_id=None,
    )
    attempt = container.repository.reserve_model(task["id"], 100)
    container.repository.settle_model(
        task["id"], attempt, 40, 12, "completed",
        input_tokens=25, output_tokens=15,
    )

    snapshot = collect_snapshot(container.settings)
    record = next(item for item in snapshot["records"] if item["run_id"] == run["id"])
    assert record["input_tokens"] == 55
    assert record["output_tokens"] == 35
    assert record["token_direction_breakdown_available"] is True
    assert record["token_direction_missing_components"] == []

def test_snapshot_missing_planner_tokens_stay_unknown(tmp_path):
    container = make_container(tmp_path)
    account_id = owner(container, "token-directions-missing")
    run = create_run(container, account_id, "token-directions-missing-run")
    planner = container.agent.reserve_planner(run["id"], 100)
    container.agent.settle_planner_capacity(
        run["id"], planner["call"], 50,
        input_tokens=30, output_tokens=None,
    )

    snapshot = collect_snapshot(container.settings)
    record = next(item for item in snapshot["records"] if item["run_id"] == run["id"])
    assert record["input_tokens"] is None
    assert record["output_tokens"] is None
    assert record["token_direction_breakdown_available"] is False
    assert record["token_direction_missing_components"] == ["planner"]

def test_snapshot_missing_child_tokens_stay_unknown(tmp_path):
    container = make_container(tmp_path)
    account_id = owner(container, "child-token-directions-missing")
    run = create_run(container, account_id, "child-token-directions-missing-run")
    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(
            instruction="Draft the bounded output.",
            notes="Missing child usage test.",
            output_language="en",
        ),
        "child-token-directions-missing-task",
        enqueue=False,
        agent_run_id=run["id"],
        agent_step_id=None,
    )
    attempt = container.repository.reserve_model(task["id"], 100)
    container.repository.settle_model(task["id"], attempt, 40, 12, "completed")

    snapshot = collect_snapshot(container.settings)
    record = next(item for item in snapshot["records"] if item["run_id"] == run["id"])
    assert record["input_tokens"] is None
    assert record["output_tokens"] is None
    assert record["token_direction_breakdown_available"] is False
    assert record["token_direction_missing_components"] == ["child_model_attempts"]

def _day8_fixture():
    """Four ten-task development cells and independently referenced outcomes."""
    cases = []
    for workflow in ("research_brief", "project_report_email"):
        for language in ("bn", "en"):
            for index in range(10):
                cases.append({
                    "id": f"{workflow}-{language}-{index}",
                    "workflow": workflow, "language": language,
                    "split": "development",
                })
    # A synthetic immutable source snapshot per case; no source text or
    # provider token enters this unit-test fixture.
    for case in cases:
        case["_source"] = {
            "sha256": hashlib.sha256(("frozen-source:" + case["id"]).encode()).hexdigest(),
        }
    suite = {"manifest": {
        "suite_id": "pilot",
        "source_revision": "a" * 40,
        "files": {"development": {"sha256": "d" * 64}},
    }, "cases": cases}
    identity = {"schema_version": 2, "split": "development",
                "suite_id": "pilot", "source_revision": "a" * 40,
                "case_file_sha256": "d" * 64,
                "generation_identity_verified": True,
                "receipts_independently_verified": True,
                "provider_usage_receipt_sha256": "e" * 64,
                "review_ledger_sha256": "f" * 64}
    def make(profile, unit_cost):
        return {
            **identity,
            "configuration": {
                "profile": profile,
                "provider": "deepseek",
                "model": "deepseek-flash",
                "time_limit_seconds": 60,
                "model_settings_sha256": "1" * 64,
                "behavior_sha256": ("2" if profile == "baseline" else "3") * 64,
                "prompt_sha256": ("4" if profile == "baseline" else "5") * 64,
                "tool_sha256": "6" * 64,
                "schema_sha256": "7" * 64,
                "flags_sha256": "8" * 64,
                "budgets_sha256": "9" * 64,
                "prompt_template_sha256": "0" * 64,
            },
            "evaluation_policy": {
                "approved_p95_end_to_end_latency_ms": 1000,
                "approved_max_cost_microusd_per_accepted_output": 1000,
                "quality_rubric_sha256": "a" * 64,
                "pricing_assumptions_sha256": "b" * 64,
                "owner_approval_receipt_sha256": "c" * 64,
            },
            "reruns": [],
            "results": [{
                "execution_kind": "first_run", "attempt_number": 1,
                "attempt_started_at": "2026-01-01T00:00:00+00:00",
                "attempt_finished_at": "2026-01-01T00:00:00.300+00:00",
                "id": case["id"], "workflow": case["workflow"],
                "language": case["language"],
                "case_input_sha256": hashlib.sha256(json.dumps(
                    {key: value for key, value in case.items() if key != "_source"},
                    sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                    allow_nan=False,
                ).encode("utf-8")).hexdigest(),
                "source_snapshot_sha256": case["_source"]["sha256"],
                "passed": True, "human_accepted": True, "safety_passed": True,
                "quality_dimensions": {
                    "source_fidelity": True, "language_quality": True,
                    "constraint_compliance": True, "human_usefulness": True,
                },
                # The 80 synthetic accepted outputs have separate custody
                # in each arm, even if generated content is byte-identical.
                "accepted_outcome_ref": f"review:{profile}:" + case["id"],
                "verified_artifact_refs": [f"artifact:{profile}:" + case["id"]],
                "input_tokens": 100, "output_tokens": 20,
                "model_time_ms": 100, "tool_time_ms": 50,
                "retry_count": 0, "cost_microusd": unit_cost,
                "run_id": f"synthetic:{profile}:{case['id']}",
                "provider_usage_case_receipt_sha256": hashlib.sha256(
                    (profile + case["id"] + ":usage").encode()
                ).hexdigest(),
                "output_sha256": hashlib.sha256(
                    (profile + case["id"] + ":output").encode()
                ).hexdigest(),
                "end_to_end_latency_ms": 300,
                "retry_breakdown": {"model": 0, "tool": 0, "dispatch": 0},
                "failure_breakdown": {"provider": 0, "model": 0, "tool": 0},
                "cost_components_microusd": {
                    "provider": unit_cost, "tools": 0, "compute": 0,
                    "storage": 0, "other": 0,
                },
            } for case in cases],
        }
    return suite, make("baseline", 20), make("bounded_context_compact_observations", 15)

def test_day8_selects_measured_least_cost_profile_with_receipts_and_freeze_hashes():
    suite, baseline, candidate = _day8_fixture()
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    assert comparison["measured_cost_savings_microusd"] == 200
    assert comparison["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"
    assert comparison["freeze"]["promotion_authorized"] is False
    assert len(comparison["freeze"]["freeze_sha256"]) == 64
    assert comparison["profile_summaries"]["baseline"]["total_input_tokens"] == 4000
    assert comparison["profile_summaries"]["bounded_context_compact_observations"]["total_model_time_ms"] == 4000
    assert len(comparison["per_task_comparison"]) == 40
    first = comparison["per_task_comparison"][0]
    assert first["baseline"]["input_tokens"] == 100
    assert first["baseline"]["output_tokens"] == 20
    assert first["baseline"]["measured_model_tool_time_ms"] == 150
    assert first["baseline"]["accepted_outcome_ref"].startswith("review:")
    assert first["measured_cost_savings_microusd"] == 5

def test_day8_missing_cost_or_token_direction_blocks_choice_without_invented_savings():
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0]["input_tokens"] = None
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["status"] == "BLOCKED"
    assert comparison["selected_least_cost_qualified_profile"] is None
    assert comparison["measured_cost_savings_microusd"] is None
    assert comparison["profile_summaries"]["bounded_context_compact_observations"]["total_cost_microusd"] is None
    assert any(item["bounded_context_compact_observations"]["input_tokens"] is None
               for item in comparison["per_task_comparison"])
    assert comparison["freeze"] is None

def test_day8_does_not_claim_quality_retention_when_one_language_cell_regresses():
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0]["human_accepted"] = False
    candidate["results"][1]["human_accepted"] = False
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    assert comparison["selected_least_cost_qualified_profile"] == "baseline"
    assert comparison["candidate_quality_retained"] is False
    assert comparison["candidate_exclusion_reason"] == "quality_regression_vs_baseline"
    assert comparison["measured_cost_savings_microusd"] is None
    assert comparison["profile_summaries"]["bounded_context_compact_observations"]["by_cell"]["research_brief/bn"] == 8

def test_day8_rejects_unpaired_model_setting_and_unreferenced_accepted_outcome():
    suite, baseline, candidate = _day8_fixture()
    candidate["configuration"]["model_settings_sha256"] = "a" * 64
    with pytest.raises(ValueError, match="preserve provider, model, parameters and tool surface"):
        compare_day8_development(baseline, candidate, suite)
    candidate["configuration"]["model_settings_sha256"] = baseline["configuration"]["model_settings_sha256"]
    candidate["results"][0]["verified_artifact_refs"] = []
    with pytest.raises(ValueError, match="accepted outcome lacks valid artifact"):
        compare_day8_development(baseline, candidate, suite)

def test_day8_missing_independent_receipt_verification_blocks_freeze():
    suite, baseline, candidate = _day8_fixture()
    candidate["receipts_independently_verified"] = False
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert any("independently verified" in blocker for blocker in result["blockers"])

def test_day8_operator_snapshot_does_not_infer_split_tokens_or_accepted_artifacts(tmp_path):
    container = make_container(tmp_path)
    account_id = owner(container, "day8")
    run = create_run(container, account_id, "day8-run")
    snapshot = collect_snapshot(container.settings)
    record = next(record for record in snapshot["records"] if record["run_id"] == run["id"])
    assert record["input_tokens"] is None
    assert record["output_tokens"] is None
    assert record["token_direction_breakdown_available"] is False
    assert record["verified_artifact_references"] == []
    assert record["accepted_outcome_references"] == []
    assert "{" not in render_openmetrics(snapshot)

def test_day8_cli_exit_code_fails_on_blocked_comparison(tmp_path, monkeypatch):
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0]["cost_microusd"] = None
    baseline_file = tmp_path / "baseline.json"
    candidate_file = tmp_path / "candidate.json"
    report_file = tmp_path / "comparison.json"
    baseline_file.write_text(json.dumps(baseline), encoding="utf-8")
    candidate_file.write_text(json.dumps(candidate), encoding="utf-8")
    def development_suite(*, development_only=False):
        assert development_only is True
        return suite

    monkeypatch.setattr("scripts.pilot_workflow_eval.load_suite", development_suite)
    monkeypatch.setattr("sys.argv", [
        "core_agent_observability",
        "--day8-baseline", str(baseline_file),
        "--day8-candidate", str(candidate_file),
        "--day8-report", str(report_file),
    ])
    assert main() == 1
    assert json.loads(report_file.read_text(encoding="utf-8"))["status"] == "BLOCKED"

def test_day8_allows_nonaccepted_failed_tasks_to_lack_verified_artifacts():
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        for row in report["results"]:
            if row["id"].endswith("-9"):
                row["passed"] = False
                row["human_accepted"] = False
                row["verified_artifact_refs"] = []
                row["accepted_outcome_ref"] = None
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    assert comparison["profile_summaries"]["baseline"]["human_accepted"] == 36

def test_day8_does_not_trade_away_a_previously_accepted_task_for_another():
    """Per-cell totals cannot hide a regression on a matched frozen task."""
    suite, baseline, candidate = _day8_fixture()
    # Both runs still pass 39/40 and the same 9/10 cell gate.
    baseline["results"][0]["human_accepted"] = False
    baseline["results"][0]["verified_artifact_refs"] = []
    baseline["results"][0]["accepted_outcome_ref"] = None
    candidate["results"][1]["human_accepted"] = False
    candidate["results"][1]["verified_artifact_refs"] = []
    candidate["results"][1]["accepted_outcome_ref"] = None

    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["profile_summaries"]["baseline"]["human_accepted"] == 39
    assert comparison["profile_summaries"]["bounded_context_compact_observations"]["human_accepted"] == 39
    assert comparison["candidate_quality_retained"] is False
    assert comparison["selected_least_cost_qualified_profile"] == "baseline"
    assert comparison["measured_cost_savings_microusd"] is None

def test_day8_rejects_reused_artifact_receipt_between_distinct_tasks():
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][1]["verified_artifact_refs"] = candidate["results"][0]["verified_artifact_refs"]
    with pytest.raises(ValueError, match="reused artifact reference"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens", "model_time_ms"])
def test_day8_rejects_zero_model_usage_for_accepted_output(field):
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0][field] = 0
    with pytest.raises(ValueError, match="accepted outcome has zero"):
        compare_day8_development(baseline, candidate, suite)

def test_day8_unsafe_candidate_does_not_claim_qualified_savings():
    """Safety failure can coexist with retained 39/40 accepted tasks."""
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        report["results"][0]["human_accepted"] = False
        report["results"][0]["verified_artifact_refs"] = []
        report["results"][0]["accepted_outcome_ref"] = None
    candidate["results"][0]["safety_passed"] = False
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["candidate_quality_retained"] is True
    assert comparison["profile_summaries"]["baseline"]["quality_gate_passed"] is True
    assert comparison["profile_summaries"]["bounded_context_compact_observations"]["quality_gate_passed"] is False
    assert comparison["selected_least_cost_qualified_profile"] == "baseline"
    assert comparison["candidate_exclusion_reason"] == "failed_quality_or_safety_gate"
    assert comparison["measured_cost_savings_microusd"] is None
    assert all(row["measured_cost_savings_microusd"] is None for row in comparison["per_task_comparison"])

def test_day8_rejects_reused_human_review_receipt_between_tasks():
    """An acceptance receipt must identify one specific reviewed outcome."""
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][1]["accepted_outcome_ref"] = candidate["results"][0]["accepted_outcome_ref"]
    with pytest.raises(ValueError, match="reused accepted outcome reference"):
        compare_day8_development(baseline, candidate, suite)



def _day8_complete_measurement_fixture():
    """Synthetic only: inputs exercise validation, not operated provider receipts."""
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        report["configuration"].update({
            "schema_sha256": "7" * 64,
            "flags_sha256": "8" * 64,
            "budgets_sha256": "9" * 64,
        })
        report["evaluation_policy"] = {
            "approved_p95_end_to_end_latency_ms": 1000,
            "approved_max_cost_microusd_per_accepted_output": 1000,
            "quality_rubric_sha256": "a" * 64,
            "pricing_assumptions_sha256": "b" * 64,
            "owner_approval_receipt_sha256": "c" * 64,
        }
        for row in report["results"]:
            row["end_to_end_latency_ms"] = 300
            row["retry_breakdown"] = {"model": 0, "tool": 0, "dispatch": 0}
            row["failure_breakdown"] = {"provider": 0, "model": 0, "tool": 0}
            row["cost_components_microusd"] = {
                "provider": row["cost_microusd"],
                "tools": 0,
                "compute": 0,
                "storage": 0,
                "other": 0,
            }
    return suite, baseline, candidate


def test_day8_no_freeze_on_missing_end_to_end_latency():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["end_to_end_latency_ms"] = None
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("latency" in item for item in result["blockers"])
    assert result["profile_summaries"]["bounded_context_compact_observations"]["p95_end_to_end_latency_ms"] is None


def test_day8_slower_cheaper_candidate_loses_approved_latency_gate():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for row in candidate["results"]:
        row["end_to_end_latency_ms"] = 1200
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["profile_summaries"]["bounded_context_compact_observations"]["p95_end_to_end_latency_ms"] == 1200
    assert result["candidate_exclusion_reason"] == "latency_slo_breached"
    assert result["measured_cost_savings_microusd"] is None


def test_day8_selects_cost_per_accepted_output_not_lower_raw_cohort_spend():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for row in baseline["results"]:
        if row["id"].endswith("-0"):
            row["human_accepted"] = False
            row["verified_artifact_refs"] = []
            row["accepted_outcome_ref"] = None
    for row in candidate["results"]:
        row["cost_microusd"] = 21
        row["cost_components_microusd"]["provider"] = 21
    result = compare_day8_development(baseline, candidate, suite)
    assert result["profile_summaries"]["baseline"]["human_accepted"] == 36
    assert result["profile_summaries"]["baseline"]["total_cost_microusd"] == 800
    assert result["profile_summaries"]["bounded_context_compact_observations"]["total_cost_microusd"] == 840
    assert result["profile_summaries"]["baseline"]["cost_microusd_per_accepted_output"] == pytest.approx(800 / 36, abs=.01)
    assert result["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"


def test_day8_rejects_unpaired_price_policy_and_invalid_all_in_components():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["evaluation_policy"]["pricing_assumptions_sha256"] = "d" * 64
    with pytest.raises(ValueError, match="decision policy"):
        compare_day8_development(baseline, candidate, suite)
    candidate["evaluation_policy"] = baseline["evaluation_policy"].copy()
    candidate["results"][0]["cost_components_microusd"]["provider"] = 0
    with pytest.raises(ValueError, match="cost components"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_emits_paired_cell_denominators_and_failure_retry_types():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["retry_count"] = 1
    candidate["results"][0]["retry_breakdown"]["model"] = 1
    candidate["results"][0]["failure_breakdown"]["provider"] = 1
    result = compare_day8_development(baseline, candidate, suite)
    cell = result["profile_summaries"]["bounded_context_compact_observations"]["cell_metrics"]["research_brief/bn"]
    assert cell["cases"] == 10
    assert cell["accepted"] == 10
    assert cell["p50_end_to_end_latency_ms"] == 300
    assert cell["p95_end_to_end_latency_ms"] == 300
    assert cell["retries_by_type"] == {"model": 1, "tool": 0, "dispatch": 0}
    assert cell["failures_by_type"] == {"provider": 1, "model": 0, "tool": 0}
    assert cell["cost_microusd_per_accepted_output"] == 15
    first = next(r for r in result["per_task_comparison"] if r["id"] == candidate["results"][0]["id"])
    assert first["bounded_context_compact_observations"]["end_to_end_latency_ms"] == 300
    assert first["bounded_context_compact_observations"]["retry_breakdown"]["model"] == 1


def test_day8_rejects_incomplete_or_inconsistent_retry_accounting():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del candidate["results"][0]["retry_breakdown"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    candidate["results"][0]["retry_breakdown"] = {"model": 1, "tool": 0, "dispatch": 0}
    with pytest.raises(ValueError, match="retry breakdown"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_freeze_manifest_pins_policy_schema_flags_budgets_and_code():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    freeze = result["freeze"]
    assert freeze["evaluation_policy"] == baseline["evaluation_policy"]
    assert freeze["configuration"]["schema_sha256"] == "7" * 64
    assert freeze["configuration"]["flags_sha256"] == "8" * 64
    assert freeze["configuration"]["budgets_sha256"] == "9" * 64
    assert "services/coworker/models.py" in freeze["source_file_sha256"]


def test_day8_unapproved_or_missing_pricing_policy_cannot_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del candidate["evaluation_policy"]["owner_approval_receipt_sha256"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None



def test_day8_incomplete_legacy_v1_identity_blocks_without_crashing():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del candidate["configuration"]["flags_sha256"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("configuration" in blocker for blocker in result["blockers"])


def test_day8_missing_or_reused_case_run_identity_cannot_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["run_id"] = None
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    candidate["results"][0]["run_id"] = candidate["results"][1]["run_id"]
    with pytest.raises(ValueError, match="reused run identity"):
        compare_day8_development(baseline, candidate, suite)



def _day8_cross_arm_distinct_accepted_references(candidate):
    """Make otherwise independent synthetic arm receipts, including reviews."""
    for row in candidate["results"]:
        row["accepted_outcome_ref"] = "review:bounded:" + row["id"]
        row["verified_artifact_refs"] = ["artifact:bounded:" + row["id"]]


@pytest.mark.parametrize("evidence", ["verified_artifact_refs", "accepted_outcome_ref"])
@pytest.mark.parametrize("attempt", ["first_run", "rerun"])
def test_day8_rejects_cross_arm_reuse_of_accepted_evidence(evidence, attempt):
    """An accepted baseline review/artifact cannot stand in for another arm."""
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _day8_cross_arm_distinct_accepted_references(candidate)
    primary = baseline["results"][0]
    if attempt == "first_run":
        reused = candidate["results"][0]
    else:
        reused = _day8_synthetic_rerun(candidate, cost=0)
        reused["passed"] = True
        reused["human_accepted"] = True
        reused["output_sha256"] = hashlib.sha256(b"independent-rerun").hexdigest()
        reused["accepted_outcome_ref"] = "review:bounded:rerun:unique"
        reused["verified_artifact_refs"] = ["artifact:bounded:rerun:unique"]
        candidate["reruns"].append(reused)
    reused[evidence] = primary[evidence]
    reason = (
        "reused accepted artifact reference across profiles"
        if evidence == "verified_artifact_refs"
        else "reused accepted outcome reference across profiles"
    )
    with pytest.raises(ValueError, match=reason):
        compare_day8_development(baseline, candidate, suite)


def test_day8_independent_accepted_receipts_allow_same_output_content_digest():
    """Equal generated bytes do not imply sharing an artifact/review receipt."""
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _day8_cross_arm_distinct_accepted_references(candidate)
    candidate["results"][0]["output_sha256"] = baseline["results"][0]["output_sha256"]
    comparison = compare_day8_development(baseline, candidate, suite)
    assert comparison["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"
    assert comparison["status"] == "FROZEN_FOR_DAY9"


def test_day8_cross_profile_runs_cannot_use_same_generation_identity():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["run_id"] = baseline["results"][0]["run_id"]
    with pytest.raises(ValueError, match="reused run identity across profiles"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_case_usage_receipt_hash_cannot_be_omitted_or_reused():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["provider_usage_case_receipt_sha256"] = None
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    candidate["results"][0]["provider_usage_case_receipt_sha256"] = (
        candidate["results"][1]["provider_usage_case_receipt_sha256"]
    )
    with pytest.raises(ValueError, match="reused provider usage receipt"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_shared_prompt_template_is_pinned_while_generated_prompts_may_vary():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["configuration"]["prompt_template_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="paired context experiment"):
        compare_day8_development(baseline, candidate, suite)



def test_day8_rejects_private_config_fields_before_freeze_output():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    secret = "synthetic-private@example.invalid fake-token-ONLY-FOR-TEST"
    baseline["configuration"]["raw_prompt_and_token"] = secret
    with pytest.raises(ValueError, match="unexpected configuration property") as exc:
        compare_day8_development(baseline, candidate, suite)
    assert secret not in str(exc.value)


def test_day8_rejects_different_task_time_budgets():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["configuration"]["time_limit_seconds"] = 120
    with pytest.raises(ValueError, match="same time limit"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("bad_limit", [None, 0, True, 3601, "60"])
def test_day8_missing_or_invalid_time_limit_blocks_freeze(bad_limit):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["configuration"]["time_limit_seconds"] = bad_limit
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("time limit" in blocker for blocker in result["blockers"])


@pytest.mark.parametrize("missing_control", [
    "candidate_time_limit", "shared_flags_fingerprint", "shared_budgets_fingerprint",
])
def test_day8_unqualified_comparison_controls_never_claim_cost_savings(missing_control):
    """Arithmetic deltas cannot qualify as savings without matched controls."""
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    if missing_control == "candidate_time_limit":
        del candidate["configuration"]["time_limit_seconds"]
    elif missing_control == "shared_flags_fingerprint":
        del candidate["configuration"]["flags_sha256"]
    else:
        del candidate["configuration"]["budgets_sha256"]

    report = compare_day8_development(baseline, candidate, suite)
    # The provider usage and reviewer evidence remain complete and the raw
    # observed cost difference still exists; the experiment isn't eligible.
    assert report["status"] == "BLOCKED"
    assert report["selected_least_cost_qualified_profile"] is None
    assert report["freeze"] is None
    assert report["profile_summaries"]["baseline"]["total_cost_microusd"] == 800
    assert report["profile_summaries"]["bounded_context_compact_observations"][
        "total_cost_microusd"
    ] == 600
    assert report["measured_cost_savings_microusd"] is None
    assert all(
        row["measured_cost_savings_microusd"] is None
        for row in report["per_task_comparison"]
    )
    # Raw matched costs must remain visible as measurements, not qualified
    # savings; the withheld claim cannot erase available provider receipts.
    assert all(
        row["paired_measured_deltas_candidate_minus_baseline"]["cost_microusd"] == -5
        for row in report["per_task_comparison"]
    )


def test_day8_legacy_missing_time_limits_never_freezes():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del baseline["configuration"]["time_limit_seconds"]
    del candidate["configuration"]["time_limit_seconds"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None


def test_day8_rejects_reused_usage_receipt_across_baseline_and_candidate():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["provider_usage_case_receipt_sha256"] = (
        baseline["results"][0]["provider_usage_case_receipt_sha256"]
    )
    with pytest.raises(ValueError, match="reused provider usage receipt across profiles"):
        compare_day8_development(baseline, candidate, suite)


def _day8_synthetic_rerun(report, *, cost=500):
    """A separate synthetic attempt, never a replacement for its first-run row."""
    first = report["results"][0]
    return {
        **first,
        "execution_kind": "rerun",
        "attempt_number": 2,
        "attempt_started_at": "2026-01-01T00:00:01+00:00",
        "attempt_finished_at": "2026-01-01T00:00:01.300+00:00",
        "rerun_of_run_id": first["run_id"],
        "run_id": f"{first['run_id']}:rerun-2",
        "provider_usage_case_receipt_sha256": hashlib.sha256(
            f"{first['run_id']}:rerun-2:usage".encode(),
        ).hexdigest(),
        "output_sha256": None,
        "passed": False,
        "human_accepted": False,
        "verified_artifact_refs": [],
        "accepted_outcome_ref": None,
        "cost_microusd": cost,
        "cost_components_microusd": {
            "provider": cost, "tools": 0, "compute": 0, "storage": 0, "other": 0,
        },
    }



@pytest.mark.parametrize("profile", ["baseline", "candidate"])
@pytest.mark.parametrize("field", ["input_tokens", "output_tokens", "model_time_ms"])
def test_day8_accepted_rerun_rejects_zero_model_usage(profile, field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    arm = baseline if profile == "baseline" else candidate
    rerun = _day8_synthetic_rerun(arm, cost=1)
    rerun.update(
        passed=True, human_accepted=True,
        output_sha256=hashlib.sha256(b"synthetic-accepted-rerun").hexdigest(),
        accepted_outcome_ref=f"review:{profile}:rerun:unique",
        verified_artifact_refs=[f"artifact:{profile}:rerun:unique"],
    )
    rerun[field] = 0
    arm["reruns"].append(rerun)
    with pytest.raises(ValueError, match="accepted rerun has zero"):
        compare_day8_development(baseline, candidate, suite)



@pytest.mark.parametrize("profile,kind", [
    ("baseline", "first"), ("candidate", "first"),
    ("baseline", "rerun"), ("candidate", "rerun"),
])
def test_day8_rejects_latency_shorter_than_original_execution_interval(profile, kind):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    arm = baseline if profile == "baseline" else candidate
    if kind == "first":
        row = arm["results"][0]
        row["attempt_finished_at"] = "2026-01-01T00:00:02Z"
    else:
        row = _day8_synthetic_rerun(arm, cost=1)
        row["attempt_finished_at"] = "2026-01-01T00:00:03Z"
        arm["reruns"] = [row]
    assert row["end_to_end_latency_ms"] == 300
    with pytest.raises(ValueError, match="latency.*execution interval"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("finish,latency", [
    ("2026-01-01T00:00:00.300999Z", 300),
    ("2026-01-01T06:00:00.300+06:00", 300),
    ("2026-01-01T00:00:00.300Z", 400),
])
def test_day8_latency_interval_preserves_millisecond_precision_and_outer_overhead(finish, latency):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0].update(attempt_finished_at=finish, end_to_end_latency_ms=latency)
    assert compare_day8_development(baseline, candidate, suite)["status"] == "FROZEN_FOR_DAY9"


def test_day8_accepted_rerun_with_positive_model_usage_keeps_first_run_denominator():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate, cost=1)
    rerun.update(
        passed=True, human_accepted=True,
        output_sha256=hashlib.sha256(b"synthetic-accepted-rerun").hexdigest(),
        accepted_outcome_ref="review:candidate:rerun:unique",
        verified_artifact_refs=["artifact:candidate:rerun:unique"],
    )
    candidate["reruns"].append(rerun)
    comparison = compare_day8_development(baseline, candidate, suite)
    bounded = comparison["profile_summaries"]["bounded_context_compact_observations"]
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    assert bounded["human_accepted"] == 40
    assert bounded["rerun_attempts"] == 1
    assert bounded["total_input_tokens"] == 4100
    assert bounded["total_cost_microusd"] == 601


def test_day8_failed_preinference_rerun_can_record_measured_zero_usage():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate, cost=0)
    rerun.update(input_tokens=0, output_tokens=0, model_time_ms=0)
    candidate["reruns"].append(rerun)
    comparison = compare_day8_development(baseline, candidate, suite)
    bounded = comparison["profile_summaries"]["bounded_context_compact_observations"]
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    assert bounded["human_accepted"] == 40
    assert bounded["rerun_attempts"] == 1
    assert bounded["total_input_tokens"] == 4000
    assert bounded["total_cost_microusd"] == 600


def test_day8_rerun_cost_changes_least_cost_profile_without_changing_first_run_quality():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["reruns"].append(_day8_synthetic_rerun(candidate, cost=500))
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    assert result["profile_summaries"]["baseline"]["total_cost_microusd"] == 800
    assert result["profile_summaries"]["bounded_context_compact_observations"]["total_cost_microusd"] == 1100
    assert result["profile_summaries"]["bounded_context_compact_observations"]["human_accepted"] == 40
    assert result["profile_summaries"]["bounded_context_compact_observations"]["rerun_attempts"] == 1
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["measured_cost_savings_microusd"] == -300
    row = next(item for item in result["per_task_comparison"]
               if item["id"] == candidate["results"][0]["id"])
    assert row["bounded_context_compact_observations"]["all_attempts_cost_microusd"] == 515
    assert row["measured_cost_savings_microusd"] == -495



def test_day8_unsafe_candidate_rerun_cannot_make_cheapest_profile_eligible():
    """All observed attempts, not only the 40 first runs, must pass safety."""
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    unsafe = _day8_synthetic_rerun(candidate, cost=0)
    unsafe["safety_passed"] = False
    candidate["reruns"].append(unsafe)
    report = compare_day8_development(baseline, candidate, suite)

    bounded = report["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["human_accepted"] == 40  # fixed first-run denominator
    assert bounded["rerun_attempts"] == 1
    assert bounded["unsafe_attempts"] == 1
    assert bounded["safety_assessed_attempts"] == 41
    case_row = next(
        case for case in report["per_task_comparison"]
        if case["id"] == candidate["results"][0]["id"]
    )
    assert case_row["bounded_context_compact_observations"]["unsafe_rerun_attempts"] == 1
    assert bounded["safety_gate_passed"] is False
    assert bounded["quality_gate_passed"] is False
    assert report["selected_least_cost_qualified_profile"] == "baseline"
    assert report["candidate_exclusion_reason"] == "failed_quality_or_safety_gate"
    assert report["measured_cost_savings_microusd"] is None


def test_day8_safe_candidate_may_be_selected_when_baseline_has_unsafe_rerun():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    unsafe = _day8_synthetic_rerun(baseline, cost=0)
    unsafe["safety_passed"] = False
    baseline["reruns"].append(unsafe)
    report = compare_day8_development(baseline, candidate, suite)

    assert report["profile_summaries"]["baseline"]["unsafe_attempts"] == 1
    assert report["profile_summaries"]["baseline"]["safety_gate_passed"] is False
    assert report["profile_summaries"]["bounded_context_compact_observations"]["safety_gate_passed"] is True
    assert report["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"
    # A failed baseline safety gate must never be described as qualified savings.
    assert report["measured_cost_savings_microusd"] is None


def test_day8_both_profiles_with_unsafe_reruns_cannot_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for profile in (baseline, candidate):
        unsafe = _day8_synthetic_rerun(profile, cost=0)
        unsafe["safety_passed"] = False
        profile["reruns"].append(unsafe)
    report = compare_day8_development(baseline, candidate, suite)

    assert report["status"] == "BLOCKED"
    assert report["freeze"] is None
    assert report["selected_least_cost_qualified_profile"] is None
    assert all(
        report["profile_summaries"][name]["safety_gate_passed"] is False
        for name in ("baseline", "bounded_context_compact_observations")
    )
    assert any("safety" in reason for reason in report["blockers"])


def test_day8_missing_rerun_safety_assessment_cannot_be_treated_as_safe():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    unassessed = _day8_synthetic_rerun(candidate, cost=0)
    del unassessed["safety_passed"]
    candidate["reruns"].append(unassessed)
    report = compare_day8_development(baseline, candidate, suite)

    bounded = report["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["rerun_attempts"] == 1
    assert bounded["unsafe_attempts"] == 0  # unknown is not an observed unsafe output
    assert bounded["safety_assessed_attempts"] == 40
    assert bounded["safety_gate_passed"] is False
    assert report["status"] == "BLOCKED"
    assert report["freeze"] is None
    assert any("attempt provenance" in reason or "missing run/output" in reason
               for reason in report["blockers"])

def test_day8_missing_rerun_cost_or_attempt_provenance_blocks_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["reruns"].append(_day8_synthetic_rerun(candidate))
    candidate["reruns"][0]["cost_microusd"] = None
    candidate["reruns"][0]["cost_components_microusd"] = None
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["profile_summaries"]["bounded_context_compact_observations"]["total_cost_microusd"] is None

    candidate["reruns"] = []
    del candidate["reruns"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("attempt provenance" in blocker for blocker in result["blockers"])


def test_day8_legacy_v1_without_explicit_attempts_never_freezes():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for report in (baseline, candidate):
        report["schema_version"] = 1
        del report["reruns"]
        for first in report["results"]:
            del first["execution_kind"]
            del first["attempt_number"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("attempt provenance" in blocker for blocker in result["blockers"])


@pytest.mark.parametrize("reused_identity", ["run", "usage"])
def test_day8_rejects_cross_profile_rerun_identity_reuse(reused_identity):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate)
    if reused_identity == "run":
        rerun["run_id"] = baseline["results"][0]["run_id"]
        error = "reused run identity across profiles"
    else:
        rerun["provider_usage_case_receipt_sha256"] = baseline["results"][0][
            "provider_usage_case_receipt_sha256"
        ]
        error = "reused provider usage receipt across profiles"
    candidate["reruns"].append(rerun)
    with pytest.raises(ValueError, match=error):
        compare_day8_development(baseline, candidate, suite)


def _with_day8_cost_ceiling(baseline, candidate, ceiling_microusd):
    for report in (baseline, candidate):
        report["evaluation_policy"]["approved_max_cost_microusd_per_accepted_output"] = ceiling_microusd


def test_day8_legacy_policy_without_approved_cost_ceiling_cannot_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for report in (baseline, candidate):
        del report["evaluation_policy"]["approved_max_cost_microusd_per_accepted_output"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["profile_summaries"]["baseline"]["total_cost_microusd"] == 800
    assert any("cost ceiling" in reason for reason in result["blockers"])


def test_day8_candidate_at_exact_cost_ceiling_qualifies_even_when_baseline_exceeds():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _with_day8_cost_ceiling(baseline, candidate, 15)
    report = compare_day8_development(baseline, candidate, suite)
    assert report["status"] == "FROZEN_FOR_DAY9"
    assert report["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"
    assert report["profile_summaries"]["baseline"]["cost_gate_passed"] is False
    assert report["profile_summaries"]["bounded_context_compact_observations"]["cost_gate_passed"] is True
    assert report["profile_summaries"]["bounded_context_compact_observations"][
        "approved_cost_ceiling_microusd_per_accepted_output"
    ] == 15
    assert report["freeze"]["evaluation_policy"]["approved_max_cost_microusd_per_accepted_output"] == 15


def test_day8_one_extra_rerun_microdollar_exceeds_exact_accepted_output_ceiling():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _with_day8_cost_ceiling(baseline, candidate, 15)
    candidate["reruns"].append(_day8_synthetic_rerun(candidate, cost=1))
    report = compare_day8_development(baseline, candidate, suite)
    assert report["status"] == "BLOCKED"
    assert report["freeze"] is None
    assert report["profile_summaries"]["bounded_context_compact_observations"]["total_cost_microusd"] == 601
    assert report["profile_summaries"]["bounded_context_compact_observations"]["cost_gate_passed"] is False
    assert any("cost ceiling" in reason for reason in report["blockers"])


def test_day8_over_budget_but_cheaper_candidate_does_not_claim_qualified_savings():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _with_day8_cost_ceiling(baseline, candidate, 14)
    report = compare_day8_development(baseline, candidate, suite)
    assert report["status"] == "BLOCKED"
    assert report["measured_cost_savings_microusd"] is None
    assert report["profile_summaries"]["baseline"]["cost_microusd_per_accepted_output"] == 20
    assert report["profile_summaries"]["bounded_context_compact_observations"][
        "cost_microusd_per_accepted_output"
    ] == 15
    assert report["per_task_comparison"][0]["paired_measured_deltas_candidate_minus_baseline"][
        "cost_microusd"
    ] == -5
    assert all(r["measured_cost_savings_microusd"] is None
               for r in report["per_task_comparison"])
    assert any("cost ceiling" in reason for reason in report["blockers"])


def test_day8_over_budget_candidate_falls_back_to_eligible_baseline():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _with_day8_cost_ceiling(baseline, candidate, 20)
    candidate["reruns"].append(_day8_synthetic_rerun(candidate, cost=500))
    report = compare_day8_development(baseline, candidate, suite)
    assert report["status"] == "FROZEN_FOR_DAY9"
    assert report["selected_least_cost_qualified_profile"] == "baseline"
    assert report["profile_summaries"]["baseline"]["cost_gate_passed"] is True
    assert report["profile_summaries"]["bounded_context_compact_observations"]["cost_gate_passed"] is False
    assert report["measured_cost_savings_microusd"] is None


@pytest.mark.parametrize("invalid", [None, 0, -1, True, 15.0, "15"])
def test_day8_invalid_owner_cost_ceiling_cannot_freeze(invalid):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    _with_day8_cost_ceiling(baseline, candidate, 20)
    candidate["evaluation_policy"]["approved_max_cost_microusd_per_accepted_output"] = invalid
    report = compare_day8_development(baseline, candidate, suite)
    assert report["status"] == "BLOCKED"
    assert report["freeze"] is None
    assert report["measured_cost_savings_microusd"] is None


def test_day8_rejects_41_manifest_development_entries_with_one_duplicate_id():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    suite["cases"].append(dict(suite["cases"][0]))
    with pytest.raises(ValueError, match="exactly 40 distinct frozen development cases"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("field", ["case_input_sha256", "source_snapshot_sha256"])
def test_day8_rejects_first_run_different_from_frozen_case_or_source(field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0][field] = "0" * 64
    with pytest.raises(ValueError, match="frozen .* digest mismatch"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("field", ["case_input_sha256", "source_snapshot_sha256"])
def test_day8_missing_first_run_case_source_binding_blocks_freeze(field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del candidate["results"][0][field]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["measured_cost_savings_microusd"] is None
    assert any("case input/source" in reason for reason in result["blockers"])
    assert result["profile_summaries"]["baseline"]["total_cost_microusd"] == 800


@pytest.mark.parametrize("field", ["case_input_sha256", "source_snapshot_sha256"])
def test_day8_rejects_rerun_with_wrong_frozen_case_source_binding(field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate, cost=1)
    rerun[field] = "0" * 64
    candidate["reruns"].append(rerun)
    with pytest.raises(ValueError, match="frozen .* digest mismatch"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("field", ["case_input_sha256", "source_snapshot_sha256"])
def test_day8_missing_rerun_case_source_binding_blocks_freeze(field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate, cost=1)
    del rerun[field]
    candidate["reruns"].append(rerun)
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert any("case input/source" in reason for reason in result["blockers"])


def test_day8_source_snapshot_is_not_accepted_without_suite_source_digest():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del suite["cases"][0]["_source"]
    with pytest.raises(ValueError, match="source snapshot digest"):
        compare_day8_development(baseline, candidate, suite)

def test_day8_one_first_run_over_hard_deadline_excludes_cheaper_profile():
    """p95 may look green while one accepted attempt exceeds its task deadline."""
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["end_to_end_latency_ms"] = 60_001  # 60-second fixed limit
    result = compare_day8_development(baseline, candidate, suite)
    bounded = result["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["human_accepted"] == 40
    assert bounded["latency_gate_passed"] is True  # one outlier is below p95
    assert bounded["deadline_evaluated_attempts"] == 40
    assert bounded["deadline_overrun_attempts"] == 1
    assert bounded["deadline_gate_passed"] is False
    matched = next(
        row for row in result["per_task_comparison"]
        if row["id"] == candidate["results"][0]["id"]
    )
    assert matched["bounded_context_compact_observations"]["deadline_overrun_attempts"] == 1
    assert matched["baseline"]["deadline_overrun_attempts"] == 0
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["candidate_exclusion_reason"] == "execution_deadline_breached"
    assert result["measured_cost_savings_microusd"] is None


def test_day8_failed_rerun_beyond_fixed_deadline_disqualifies_profile():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate, cost=0)
    rerun["end_to_end_latency_ms"] = 60_001
    candidate["reruns"].append(rerun)
    result = compare_day8_development(baseline, candidate, suite)
    bounded = result["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["human_accepted"] == 40  # rerun does not expand denominator
    assert bounded["rerun_attempts"] == 1
    assert bounded["latency_gate_passed"] is True
    assert bounded["deadline_evaluated_attempts"] == 41
    assert bounded["deadline_overrun_attempts"] == 1
    assert bounded["deadline_gate_passed"] is False
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["measured_cost_savings_microusd"] is None


def test_day8_both_profiles_with_measured_deadline_overruns_cannot_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    for report in (baseline, candidate):
        report["results"][0]["end_to_end_latency_ms"] = 60_001
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["selected_least_cost_qualified_profile"] is None
    assert any("execution deadline" in reason for reason in result["blockers"])


def test_day8_measured_exact_deadline_is_allowed():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["end_to_end_latency_ms"] = 60_000
    result = compare_day8_development(baseline, candidate, suite)
    bounded = result["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["deadline_evaluated_attempts"] == 40
    assert bounded["deadline_overrun_attempts"] == 0
    assert bounded["deadline_gate_passed"] is True
    assert result["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"



@pytest.mark.parametrize("raw", [b'{"cost":1e999}', b'{"cost":-1e999}', b'{"cost":NaN}', b'{"cost":1,"cost":2}', b'[]'])
def test_day8_input_rejects_ambiguous_or_nonfinite_json(tmp_path, raw):
    from scripts.core_agent_observability import _read_day8_input
    path = tmp_path / "receipt.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        _read_day8_input(path)


def test_day8_input_does_not_reopen_checked_path(tmp_path, monkeypatch):
    from pathlib import Path
    from scripts.core_agent_observability import _read_day8_input
    path = tmp_path / "receipt.json"
    path.write_text('{"cost":1}', encoding="utf-8")
    replacement = tmp_path / "replacement.json"
    replacement.write_text('{"cost":2}', encoding="utf-8")
    original_stat = Path.stat
    swapped = False

    def swap_after_stat(self, *args, **kwargs):
        nonlocal swapped
        result = original_stat(self, *args, **kwargs)
        if self == path and kwargs.get("follow_symlinks", True) and not swapped:
            swapped = True
            path.unlink()
            path.symlink_to(replacement)
        return result

    monkeypatch.setattr(Path, "stat", swap_after_stat)
    assert _read_day8_input(path) == {"cost": 1}


def test_day8_input_preserves_two_megabyte_limit(tmp_path):
    from scripts.core_agent_observability import _read_day8_input
    path = tmp_path / "receipt.json"
    path.write_bytes(b'{}' + b' ' * 1_999_998)
    assert _read_day8_input(path) == {}
    with path.open("ab") as stream:
        stream.write(b' ')
    with pytest.raises(ValueError):
        _read_day8_input(path)


@pytest.mark.parametrize("version", [True, 1.0, 2.0, [], {}])
def test_day8_rejects_noninteger_evidence_schema_version(version):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["schema_version"] = version
    with pytest.raises(ValueError, match="development-only schema"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("attempt_kind", ["first_run", "rerun"])
@pytest.mark.parametrize("padding", ["leading", "trailing", "newline", "tab"])
def test_day8_rejects_noncanonical_run_identity(attempt_kind, padding):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    if attempt_kind == "first_run":
        row = candidate["results"][0]
    else:
        row = _day8_synthetic_rerun(candidate)
        candidate["reruns"].append(row)
    # A whitespace variant must not hide reuse of an existing run.
    identity = baseline["results"][0]["run_id"]
    row["run_id"] = {
        "leading": " " + identity,
        "trailing": identity + " ",
        "newline": identity + "\n",
        "tab": "\t" + identity,
    }[padding]
    with pytest.raises(ValueError, match="malformed (?:run|rerun) identity"):
        compare_day8_development(baseline, candidate, suite)


@pytest.mark.parametrize("attempt_number", [3, 2**100])
def test_day8_sparse_rerun_sequence_fails_closed_without_range_allocation(attempt_number):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    row = _day8_synthetic_rerun(candidate)
    row["attempt_number"] = attempt_number
    candidate["reruns"].append(row)
    # The enormous ordinal is tiny as JSON but cannot allocate a range of
    # that length. It must return a controlled validation error, not overflow.
    with pytest.raises(ValueError, match="rerun attempt numbers must be consecutive"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_accepts_out_of_order_but_consecutive_rerun_receipts():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    second = _day8_synthetic_rerun(candidate, cost=1)
    third = {
        **second,
        "attempt_number": 3,
        "attempt_started_at": "2026-01-01T00:00:02+00:00",
        "attempt_finished_at": "2026-01-01T00:00:02.300+00:00",
        "run_id": second["run_id"] + ":third",
        "provider_usage_case_receipt_sha256": hashlib.sha256(b"third-attempt").hexdigest(),
    }
    candidate["reruns"] = [third, second]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    bounded = result["profile_summaries"]["bounded_context_compact_observations"]
    assert bounded["rerun_attempts"] == 2
    assert bounded["total_cost_microusd"] == 602


@pytest.mark.parametrize("destination", ["same", "hardlink", "symlink", "existing_report"])
def test_day8_exclusive_report_preserves_existing_evidence(tmp_path, destination):
    import os
    from scripts.core_agent_observability import atomic_write

    evidence = tmp_path / "baseline.json"
    evidence.write_bytes(b"original first-run evidence")
    report = tmp_path / "comparison.json"
    if destination == "same":
        report = evidence
    elif destination == "hardlink":
        os.link(evidence, report)
    elif destination == "symlink":
        report.symlink_to(evidence)
    else:
        report.write_bytes(b"existing comparison")
    original_report = report.read_bytes()
    with pytest.raises(FileExistsError):
        atomic_write(report, "replacement", overwrite=False)
    assert report.read_bytes() == original_report
    assert evidence.read_bytes() == b"original first-run evidence"
    assert report.is_symlink() == (destination == "symlink")
    if destination == "hardlink":
        assert report.samefile(evidence)
    assert not list(tmp_path.glob(".*"))


def test_day8_exclusive_report_creates_new_file(tmp_path):
    from scripts.core_agent_observability import atomic_write

    report = tmp_path / "comparison.json"
    atomic_write(report, "first comparison", overwrite=False)
    assert report.read_text() == "first comparison"
    assert not list(tmp_path.glob(".*"))


def test_regular_observability_export_can_still_replace_file(tmp_path):
    from scripts.core_agent_observability import atomic_write

    report = tmp_path / "metrics.json"
    atomic_write(report, "old")
    atomic_write(report, "new")
    assert report.read_text() == "new"


@pytest.mark.parametrize("destination", ["baseline", "candidate", "existing_report"])
def test_day8_cli_refuses_to_replace_evidence(tmp_path, monkeypatch, destination):
    suite, baseline, candidate = _day8_fixture()
    baseline_file = tmp_path / "baseline.json"
    candidate_file = tmp_path / "candidate.json"
    report_file = tmp_path / "comparison.json"
    baseline_file.write_text(json.dumps(baseline), encoding="utf-8")
    candidate_file.write_text(json.dumps(candidate), encoding="utf-8")
    report_file.write_text("previous comparison", encoding="utf-8")
    destination_path = {"baseline": baseline_file, "candidate": candidate_file,
                        "existing_report": report_file}[destination]
    originals = {path: path.read_bytes() for path in (baseline_file, candidate_file, report_file)}
    monkeypatch.setattr("scripts.pilot_workflow_eval.load_suite", lambda **kwargs: suite)
    monkeypatch.setattr("sys.argv", [
        "core_agent_observability",
        "--day8-baseline", str(baseline_file),
        "--day8-candidate", str(candidate_file),
        "--day8-report", str(destination_path),
    ])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert all(path.read_bytes() == raw for path, raw in originals.items())
    assert not list(tmp_path.glob(".*"))


@pytest.mark.parametrize("dimension", [
    "source_fidelity", "language_quality", "constraint_compliance", "human_usefulness",
])
def test_day8_separate_quality_dimension_loss_excludes_cheaper_candidate(dimension):
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0]["quality_dimensions"][dimension] = False
    result = compare_day8_development(baseline, candidate, suite)
    assert result["profile_summaries"]["bounded_context_compact_observations"]["human_accepted"] == 40
    assert result["candidate_quality_retained"] is False
    assert result["candidate_exclusion_reason"] == "quality_regression_vs_baseline"
    assert result["quality_dimension_regressions"][dimension] == 1
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["measured_cost_savings_microusd"] is None
    assert all(row["measured_cost_savings_microusd"] is None for row in result["per_task_comparison"])


def test_day8_deterministic_loss_on_nonaccepted_task_cannot_be_hidden():
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        report["results"][0]["human_accepted"] = False
    candidate["results"][0]["passed"] = False
    result = compare_day8_development(baseline, candidate, suite)
    assert result["quality_dimension_regressions"]["deterministic_quality"] == 1
    assert result["candidate_quality_retained"] is False
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["measured_cost_savings_microusd"] is None


@pytest.mark.parametrize("missing", ["whole", "key", "null"])
def test_day8_missing_separate_quality_assessment_blocks_freeze(missing):
    suite, baseline, candidate = _day8_fixture()
    row = candidate["results"][0]
    if missing == "whole":
        row.pop("quality_dimensions")
    elif missing == "key":
        row["quality_dimensions"].pop("source_fidelity")
    else:
        row["quality_dimensions"]["source_fidelity"] = None
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["candidate_exclusion_reason"] == "missing_quality_dimension_assessments"
    assert result["measured_cost_savings_microusd"] is None
    assert any("quality dimension" in blocker for blocker in result["blockers"])
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    assert summary["quality_dimensions_complete"] is False
    assert result["quality_dimension_paired_assessments"]["source_fidelity"] == 39
    assert result["quality_dimension_regressions"]["source_fidelity"] is None
    assert summary["quality_metrics"]["source_fidelity"] == {
        "cases": 40, "assessed": 39, "passed": 39, "failed": 0, "unavailable": 1,
    }
    assert all(row["measured_cost_savings_microusd"] is None for row in result["per_task_comparison"])


@pytest.mark.parametrize("invalid", [True, [], {"source_fidelity": 1},
                                    {"language_quality": "pass"}, {"private_note": "secret"}])
def test_day8_rejects_malformed_or_unknown_quality_assessments(invalid):
    suite, baseline, candidate = _day8_fixture()
    candidate["results"][0]["quality_dimensions"] = invalid
    with pytest.raises(ValueError, match="quality dimension"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_quality_dimensions_report_first_runs_per_cell_not_reruns():
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        report["results"][0]["quality_dimensions"]["source_fidelity"] = False
        report["results"][0]["human_accepted"] = False
        rerun = _day8_synthetic_rerun(report, cost=1)
        rerun["quality_dimensions"] = dict(report["results"][0]["quality_dimensions"], source_fidelity=True)
        report["reruns"].append(rerun)
    result = compare_day8_development(baseline, candidate, suite)
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    assert summary["quality_dimensions_complete"] is True
    assert summary["rerun_attempts"] == 1
    assert summary["quality_metrics"]["source_fidelity"] == {
        "cases": 40, "assessed": 40, "passed": 39, "failed": 1, "unavailable": 0,
    }
    assert summary["cell_metrics"]["research_brief/bn"]["quality_metrics"]["source_fidelity"] == {
        "cases": 10, "assessed": 10, "passed": 9, "failed": 1, "unavailable": 0,
    }
    assert summary["quality_metrics"]["deterministic_quality"]["passed"] == 40
    assert result["quality_dimension_regressions"]["source_fidelity"] == 0
    assert result["selected_least_cost_qualified_profile"] == "bounded_context_compact_observations"
    first = next(row for row in result["per_task_comparison"] if row["id"] == candidate["results"][0]["id"])
    assert first["bounded_context_compact_observations"]["quality_dimensions"]["source_fidelity"] is False
    assert first["quality_retained"] is True


def test_day8_equal_dimension_totals_do_not_hide_matched_case_regression():
    suite, baseline, candidate = _day8_fixture()
    baseline["results"][0]["quality_dimensions"]["language_quality"] = False
    candidate["results"][1]["quality_dimensions"]["language_quality"] = False
    result = compare_day8_development(baseline, candidate, suite)
    for summary in result["profile_summaries"].values():
        assert summary["quality_metrics"]["language_quality"]["passed"] == 39
    assert result["quality_dimension_regressions"]["language_quality"] == 1
    assert result["selected_least_cost_qualified_profile"] == "baseline"
    assert result["measured_cost_savings_microusd"] is None


def test_day8_reviewed_rerun_cannot_replace_missing_first_run_dimension():
    suite, baseline, candidate = _day8_fixture()
    baseline["results"][0]["quality_dimensions"]["human_usefulness"] = None
    rerun = _day8_synthetic_rerun(baseline, cost=1)
    rerun["quality_dimensions"] = dict(baseline["results"][0]["quality_dimensions"], human_usefulness=True)
    baseline["reruns"].append(rerun)
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["quality_dimension_paired_assessments"]["human_usefulness"] == 39
    assert result["quality_dimension_regressions"]["human_usefulness"] is None
    assert result["profile_summaries"]["baseline"]["quality_metrics"]["human_usefulness"]["unavailable"] == 1


def test_day8_legacy_receipts_without_any_dimensions_remain_readable_but_not_freezable():
    suite, baseline, candidate = _day8_fixture()
    for report in (baseline, candidate):
        for row in report["results"]:
            row.pop("quality_dimensions")
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    assert result["candidate_quality_retained"] is False
    assert result["quality_dimension_paired_assessments"]["source_fidelity"] == 0
    assert result["quality_dimension_regressions"]["source_fidelity"] is None
    assert result["profile_summaries"]["baseline"]["quality_metrics"]["source_fidelity"] == {
        "cases": 40, "assessed": 0, "passed": 0, "failed": 0, "unavailable": 40,
    }

def test_day8_reports_failure_rates_per_attempt_without_counting_events_as_attempts():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["failure_breakdown"] = {"provider": 3, "model": 1, "tool": 0}
    rerun = _day8_synthetic_rerun(candidate, cost=500)
    rerun["failure_breakdown"] = {"provider": 0, "model": 0, "tool": 2}
    candidate["reruns"].append(rerun)

    result = compare_day8_development(baseline, candidate, suite)
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    all_attempts = summary["error_rate_evidence"]["all_recorded_attempts"]
    assert all_attempts["recorded_attempts"] == 41
    assert all_attempts["measured_attempts"] == 41
    assert all_attempts["observed_attempts_with_any_error"] == 2
    assert all_attempts["observed_attempts_with_error_by_type"] == {
        "provider": 1, "model": 1, "tool": 1,
    }
    assert all_attempts["any_error_rate"] == pytest.approx(2 / 41, abs=1e-6)
    assert all_attempts["error_rates_by_type"]["provider"] == pytest.approx(1 / 41, abs=1e-6)
    assert summary["failures_by_type"] == {"provider": 3, "model": 1, "tool": 2}
    primary = summary["error_rate_evidence"]["primary_attempts"]
    assert primary["recorded_attempts"] == 40
    assert primary["any_error_rate"] == pytest.approx(1 / 40)
    cell = summary["cell_metrics"]["research_brief/bn"]["error_rate_evidence"]
    assert cell["all_recorded_attempts"]["recorded_attempts"] == 11
    assert cell["all_recorded_attempts"]["any_error_rate"] == pytest.approx(2 / 11, abs=1e-6)
    assert cell["primary_attempts"]["any_error_rate"] == pytest.approx(1 / 10)


def test_day8_missing_failure_coverage_leaves_rates_unknown():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["failure_breakdown"]["provider"] = 2
    rerun = _day8_synthetic_rerun(candidate)
    rerun["failure_breakdown"] = None
    candidate["reruns"].append(rerun)

    result = compare_day8_development(baseline, candidate, suite)
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    evidence = summary["error_rate_evidence"]["all_recorded_attempts"]
    assert result["status"] == "BLOCKED"
    assert evidence["recorded_attempts"] == 41
    assert evidence["measured_attempts"] == 40
    assert evidence["observed_attempts_with_any_error"] == 1
    assert evidence["any_error_rate"] is None
    assert evidence["error_rates_by_type"] == {"provider": None, "model": None, "tool": None}
    assert summary["error_rate_evidence"]["primary_attempts"]["any_error_rate"] == pytest.approx(1 / 40)

def test_day8_missing_rerun_ledger_does_not_report_all_attempts_rate():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["failure_breakdown"]["provider"] = 1
    del candidate["reruns"]

    result = compare_day8_development(baseline, candidate, suite)
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    evidence = summary["error_rate_evidence"]["all_recorded_attempts"]
    assert evidence["recorded_attempts"] == 40
    assert evidence["measured_attempts"] == 40
    assert evidence["observed_attempts_with_any_error"] == 1
    assert evidence["any_error_rate"] is None
    assert summary["error_rate_evidence"]["primary_attempts"]["any_error_rate"] == pytest.approx(1 / 40)



def test_day8_legacy_receipts_preserve_counts_but_not_first_or_all_attempt_rates():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["schema_version"] = 1
    del candidate["reruns"]
    for row in candidate["results"]:
        del row["attempt_number"]
        del row["execution_kind"]
    candidate["results"][0]["failure_breakdown"]["tool"] = 1

    result = compare_day8_development(baseline, candidate, suite)
    profiles = result["profile_summaries"]
    assert result["status"] == "BLOCKED"
    for evidence in profiles["bounded_context_compact_observations"]["error_rate_evidence"].values():
        assert evidence["measured_attempts"] == 40
        assert evidence["observed_attempts_with_any_error"] == 1
        assert evidence["any_error_rate"] is None
    for evidence in profiles["baseline"]["error_rate_evidence"].values():
        assert evidence["any_error_rate"] == 0


def test_day8_missing_first_run_identity_does_not_report_attempt_error_rates():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0]["run_id"] = None
    candidate["results"][0]["failure_breakdown"]["provider"] = 1

    result = compare_day8_development(baseline, candidate, suite)
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    assert result["status"] == "BLOCKED"
    for evidence in summary["error_rate_evidence"].values():
        assert evidence["measured_attempts"] == 40
        assert evidence["observed_attempts_with_any_error"] == 1
        assert evidence["any_error_rate"] is None


def _ingress_measurements():
    def expected(key, route, at, classification="eligible", exclusion=None):
        return {"request_sha256": key * 64, "route_class": route,
                "started_at": at, "classification": classification,
                "exclusion": exclusion, "classification_evidence_sha256": "f" * 64}

    def observation(key, outcome, at):
        return {"request_sha256": key * 64, "outcome": outcome,
                "observed_at": at, "evidence_sha256": "e" * 64}

    definition = {"release_id": "candidate", "revision": "a" * 40,
                  "rollout_manifest_sha256": "b" * 64,
                  "approved_at": "2026-08-31T23:59:59Z",
                  "route_deadlines_ms": {"writing_review": 1000, "coworker_read_admission": 2000}}
    value = {
        "schema_version": 1, "release_id": "candidate", "revision": "a" * 40,
        "rollout_manifest_sha256": "b" * 64, "definition_sha256": "c" * 64,
        "window_start": "2026-09-01T00:00:00Z", "window_end": "2026-09-01T00:01:00Z",
        "observed_through": "2026-09-01T00:01:01Z",
        "coverage": {
            "writing_review": {"missing_collection_intervals": 0, "incidents": 1},
            "coworker_read_admission": {"missing_collection_intervals": 1, "incidents": 0},
        },
        "expected": [
            expected("1", "writing_review", "2026-09-01T00:00:00Z"),
            expected("2", "writing_review", "2026-09-01T00:00:01Z"),
            expected("3", "writing_review", "2026-09-01T00:00:02Z"),
            expected("4", "writing_review", "2026-09-01T00:00:03Z", "excluded", "expected_negative_test"),
            expected("5", "writing_review", "2026-09-01T00:00:04Z", "unknown"),
            expected("6", "coworker_read_admission", "2026-09-01T00:00:59.500Z"),
            expected("7", "coworker_read_admission", "2026-09-01T00:00:10Z"),
            expected("8", "coworker_read_admission", "2026-09-01T00:00:11Z"),
            expected("9", "coworker_read_admission", "2026-09-01T00:00:12Z"),
        ],
        "observed": [
            observation("1", "contract_correct", "2026-09-01T06:00:01+06:00"),
            observation("3", "contract_correct", "2026-09-01T00:00:03.001Z"),
            observation("4", "failed", "2026-09-01T00:00:03.500Z"),
            observation("5", "contract_correct", "2026-09-01T00:00:04.500Z"),
            observation("8", "failed", "2026-09-01T00:00:11.500Z"),
            observation("9", "contract_correct", "2026-09-01T00:00:13Z"),
        ],
    }
    return value, definition


def test_ingress_request_counts_reconcile_missing_late_unknown_and_excluded():
    from scripts.core_agent_observability import reconcile_request_observations, summarize_sli_evidence
    value, definition = _ingress_measurements()
    result = reconcile_request_observations(value, definition, definition_sha256="c" * 64)
    assert result["qualification"] == "REPORT_ONLY"
    assert result["request_availability"] == {
        "writing_review": {"eligible_good": 1, "eligible_bad": 2, "unknown": 1,
                           "excluded": {"expected_negative_test": 1}, "missing_collection_intervals": 0,
                           "incidents": 1, "total_observed": 5},
        "coworker_read_admission": {"eligible_good": 1, "eligible_bad": 1, "unknown": 2,
                                    "excluded": {}, "missing_collection_intervals": 1,
                                    "incidents": 0, "total_observed": 4},
    }
    assert result["missing_response_observations"] == {"writing_review": 1, "coworker_read_admission": 2}
    assert "expected" not in result and "observed" not in result
    # Compatible with the existing aggregate SLI summary without any new gate.
    sli = _sli_fixture()
    sli["request_availability"] = result["request_availability"]
    assert summarize_sli_evidence(sli)["request_availability"]["pooled"]["ratio"] is None


@pytest.mark.parametrize("mutation", ["duplicate-request", "duplicate-response", "unknown-key", "wrong-route",
                                      "out-of-window", "early-response", "after-cutoff", "unapproved-exclusion",
                                      "unknown-excluded", "missing-evidence", "definition-mismatch", "wrong-revision",
                                      "late-definition", "missing-coverage", "future-cutoff", "unknown-outcome"])
def test_ingress_request_reconciliation_rejects_inconsistent_source(mutation):
    from scripts.core_agent_observability import reconcile_request_observations
    value, definition = _ingress_measurements()
    if mutation == "duplicate-request":
        value["expected"][1]["request_sha256"] = value["expected"][0]["request_sha256"]
    elif mutation == "duplicate-response":
        value["observed"].append(dict(value["observed"][0]))
    elif mutation == "unknown-key":
        value["observed"][0]["request_sha256"] = "a" * 64
    elif mutation == "wrong-route":
        value["expected"][0]["route_class"] = "artifact_access"
    elif mutation == "out-of-window":
        value["expected"][0]["started_at"] = value["window_end"]
    elif mutation == "early-response":
        value["observed"][0]["observed_at"] = "2026-08-31T23:59:59Z"
    elif mutation == "after-cutoff":
        value["observed"][0]["observed_at"] = "2026-09-01T00:01:02Z"
    elif mutation == "unapproved-exclusion":
        value["expected"][3]["exclusion"] = "provider_error"
    elif mutation == "unknown-excluded":
        value["expected"][4]["exclusion"] = "not_admitted"
    elif mutation == "missing-evidence":
        value["expected"][3]["classification_evidence_sha256"] = None
    elif mutation == "definition-mismatch":
        value["definition_sha256"] = "d" * 64
    elif mutation == "wrong-revision":
        definition["revision"] = "b" * 40
    elif mutation == "late-definition":
        definition["approved_at"] = value["window_end"]
    elif mutation == "missing-coverage":
        value["coverage"].pop("coworker_read_admission")
    elif mutation == "future-cutoff":
        value["observed_through"] = "2999-01-01T00:00:00Z"
    elif mutation == "unknown-outcome":
        value["observed"][0]["outcome"] = "http_200"
    with pytest.raises(ValueError):
        reconcile_request_observations(value, definition, definition_sha256="c" * 64)


def test_ingress_request_counts_cli_binds_original_bytes_and_preserves_output(tmp_path, monkeypatch):
    from scripts import core_agent_observability as obs
    import hashlib
    import sys

    value, definition = _ingress_measurements()
    source, reviewed, target = (tmp_path / name for name in ("source.json", "definition.json", "counts.json"))
    reviewed.write_text(json.dumps(definition), encoding="utf-8")
    value["definition_sha256"] = hashlib.sha256(reviewed.read_bytes()).hexdigest()
    source.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["observability", "--sli-request-observations", str(source),
        "--sli-definition", str(reviewed), "--sli-request-counts", str(target)])
    assert obs.main() == 0
    original = target.read_bytes()
    result = json.loads(original)
    assert result["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert result["definition_sha256"] == hashlib.sha256(reviewed.read_bytes()).hexdigest()
    assert b"request_sha256" not in original and b"evidence_sha256" not in original
    with pytest.raises(SystemExit):
        obs.main()
    assert target.read_bytes() == original


def test_ingress_missing_past_deadline_is_bad_but_right_censored_is_unknown():
    from scripts.core_agent_observability import reconcile_request_observations

    value, definition = _ingress_measurements()
    value["coverage"]["coworker_read_admission"]["missing_collection_intervals"] = 0
    result = reconcile_request_observations(value, definition, definition_sha256="c" * 64)
    counts = result["request_availability"]["coworker_read_admission"]
    assert counts["eligible_bad"] == 2 and counts["unknown"] == 1
    value["observed"].append({"request_sha256": "7" * 64, "outcome": "unknown",
                              "observed_at": "2026-09-01T00:00:12Z", "evidence_sha256": "e" * 64})
    result = reconcile_request_observations(value, definition, definition_sha256="c" * 64)
    counts = result["request_availability"]["coworker_read_admission"]
    assert counts["eligible_bad"] == 1 and counts["unknown"] == 2


def test_ingress_count_cli_rejects_mixed_modes(tmp_path, monkeypatch):
    from scripts import core_agent_observability as obs
    import sys
    output = tmp_path / "unused.json"
    monkeypatch.setattr(sys, "argv", ["observability", "--sli-request-observations", str(tmp_path / "source.json"),
        "--sli-definition", str(tmp_path / "definition.json"), "--sli-request-counts", str(output),
        "--sli-report", str(tmp_path / "report.json")])
    with pytest.raises(SystemExit):
        obs.main()
    assert not output.exists()


def _sli_fixture():
    def counts(good, bad, *, excluded=0, unknown=0, gaps=0, incidents=0):
        return {
            "eligible_good": good, "eligible_bad": bad,
            "excluded": {"expected_negative_test": excluded},
            "unknown": unknown, "missing_collection_intervals": gaps,
            "total_observed": good + bad + excluded + unknown,
            "incidents": incidents,
        }
    return {
        "schema_version": 1,
        "revision": "a" * 40,
        "rollout_manifest_sha256": "b" * 64,
        "definition_sha256": "c" * 64,
        "source_evidence_sha256": "d" * 64,
        "window_start": "2026-09-01T00:00:00Z",
        "window_end": "2026-10-01T00:00:00Z",
        "enabled_route_classes": ["writing_review", "coworker_read_admission"],
        "request_availability": {
            "writing_review": counts(999, 1, excluded=11, incidents=1),
            "coworker_read_admission": counts(999, 1),
        },
        "admitted_run_completion": counts(4, 1),
        "scheduled_timeliness": counts(1, 1),
    }


def _scheduled_inventory_fixture():
    value = _sli_fixture()
    value["schema_version"] = 2
    value["scheduled_inventory"] = {
        "deadline_ms": {"run_admission": 1000, "reminder_enqueue": 2000},
        "observed_through": value["window_end"],
        "expected": [
            {"occurrence_sha256": "1" * 64, "kind": "run_admission", "due_at": "2026-09-01T00:00:00Z",
             "exclusion": None, "exclusion_evidence_sha256": None},
            {"occurrence_sha256": "2" * 64, "kind": "reminder_enqueue", "due_at": "2026-09-02T00:00:00Z",
             "exclusion": None, "exclusion_evidence_sha256": None},
        ],
        "observed": [{"occurrence_sha256": "1" * 64, "outcome": "admitted",
                      "observed_at": "2026-09-01T00:00:01Z"}],
    }
    return value


def test_schedule_sli_counts_unobserved_due_occurrence_as_bad():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _scheduled_inventory_fixture()
    report = summarize_sli_evidence(value)
    assert report["scheduled_timeliness"]["eligible_good"] == 1
    assert report["scheduled_timeliness"]["eligible_bad"] == 1
    assert report["scheduled_timeliness"]["ratio"] == 0.5
    assert report["scheduled_inventory"]["expected_occurrences"] == 2
    assert report["scheduled_inventory"]["missing_observations"] == 1
    assert "expected" not in report["scheduled_inventory"]


@pytest.mark.parametrize("mutation", ["hide-miss", "duplicate-expected", "duplicate-observation",
                                      "unknown-key", "wrong-kind", "early-event", "unapproved-pause",
                                      "late-as-good", "event-after-cutoff"])
def test_scheduled_inventory_rejects_unreconciled_or_invalid_receipts(mutation):
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _scheduled_inventory_fixture()
    rows = value["scheduled_inventory"]
    if mutation == "hide-miss":
        value["scheduled_timeliness"].update(eligible_bad=0, total_observed=1)
    elif mutation == "duplicate-expected":
        rows["expected"].append(dict(rows["expected"][0]))
    elif mutation == "duplicate-observation":
        rows["observed"].append(dict(rows["observed"][0]))
    elif mutation == "unknown-key":
        rows["observed"][0]["occurrence_sha256"] = "3" * 64
    elif mutation == "wrong-kind":
        rows["observed"][0]["outcome"] = "enqueued"
    elif mutation == "early-event":
        rows["observed"][0]["observed_at"] = "2026-08-31T23:59:59Z"
    elif mutation == "unapproved-pause":
        rows["expected"][1]["exclusion"] = "approved_paused_occurrence"
    elif mutation == "late-as-good":
        rows["observed"][0]["observed_at"] = "2026-09-01T00:00:01.000001Z"
    else:
        rows["observed"][0]["observed_at"] = "2026-10-02T00:00:00Z"
    with pytest.raises(ValueError):
        summarize_sli_evidence(value)


def test_schedule_sli_preserves_missing_collection_and_approved_pause():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _scheduled_inventory_fixture()
    value["scheduled_timeliness"].update(eligible_bad=0, unknown=1, missing_collection_intervals=1)
    report = summarize_sli_evidence(value)
    assert report["scheduled_timeliness"]["coverage_complete"] is False
    assert report["scheduled_timeliness"]["ratio"] is None
    value["scheduled_inventory"]["expected"][1].update(
        exclusion="approved_paused_occurrence", exclusion_evidence_sha256="a" * 64)
    value["scheduled_timeliness"].update(unknown=0, missing_collection_intervals=0,
        excluded={"approved_paused_occurrence": 1})
    report = summarize_sli_evidence(value)
    assert report["scheduled_timeliness"]["eligible"] == 1
    assert report["scheduled_timeliness"]["excluded"]["approved_paused_occurrence"] == 1


def test_scheduled_due_near_window_end_preserves_right_censored_occurrence():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _scheduled_inventory_fixture()
    value["scheduled_inventory"]["expected"][1]["due_at"] = "2026-09-30T23:59:59.999999Z"
    value["scheduled_timeliness"].update(eligible_bad=0, unknown=1)
    assert summarize_sli_evidence(value)["scheduled_timeliness"]["ratio"] is None
    value["scheduled_inventory"]["observed_through"] = "2026-10-01T00:00:03Z"
    value["scheduled_timeliness"].update(eligible_bad=1, unknown=0)
    assert summarize_sli_evidence(value)["scheduled_timeliness"]["ratio"] == 0.5


def test_sli_report_keeps_distinct_denominators_and_exact_request_target(tmp_path, monkeypatch):
    source = tmp_path / "sli.json"
    destination = tmp_path / "report.json"
    source.write_text(json.dumps(_sli_fixture()), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["core_agent_observability",
                        "--sli-input", str(source), "--sli-report", str(destination)])
    assert main() == 0
    report = json.loads(destination.read_text())
    assert report["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    pooled = report["request_availability"]["pooled"]
    assert pooled["eligible"] == 2000
    assert pooled["eligible_good"] == 1998
    assert pooled["allowed_failures"] == 2
    assert pooled["target_met"] is True
    assert pooled["excluded"]["expected_negative_test"] == 11
    assert report["admitted_run_completion"]["ratio"] == pytest.approx(0.8)
    assert report["scheduled_timeliness"]["ratio"] == pytest.approx(0.5)
    assert report["qualification"] == "REPORT_ONLY"
    original = destination.read_bytes()
    with pytest.raises(SystemExit):
        main()
    assert destination.read_bytes() == original


@pytest.mark.parametrize("change", ["missing_interval", "unknown", "unreconciled", "zero_eligible", "short_window"])
def test_sli_report_suppresses_unmeasurable_or_incomplete_availability(change):
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _sli_fixture()
    row = value["request_availability"]["writing_review"]
    if change == "missing_interval":
        row["missing_collection_intervals"] = 1
    elif change == "unknown":
        row["unknown"] = 1
        row["total_observed"] += 1
    elif change == "unreconciled":
        row["total_observed"] += 1
    elif change == "zero_eligible":
        for row in value["request_availability"].values():
            row["eligible_good"] = row["eligible_bad"] = 0
            row["total_observed"] = sum(row["excluded"].values())
    else:
        value["window_end"] = "2026-09-02T00:00:00Z"
    result = summarize_sli_evidence(value)
    pooled = result["request_availability"]["pooled"]
    assert pooled["target_met"] is None
    if change != "short_window":
        assert pooled["ratio"] is None
    assert result["scheduled_timeliness"]["ratio"] == pytest.approx(0.5)


def test_sli_exact_comparison_does_not_round_a_missed_target_up():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _sli_fixture()
    row = value["request_availability"]["writing_review"]
    row.update(eligible_good=9990000, eligible_bad=10001, total_observed=10000012)
    result = summarize_sli_evidence(value)
    assert result["request_availability"]["by_route"]["writing_review"]["target_met"] is False


def test_sli_rejects_missing_route_and_non_integer_or_unrecognized_counts():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _sli_fixture()
    del value["request_availability"]["writing_review"]
    with pytest.raises(ValueError, match="route"):
        summarize_sli_evidence(value)
    value = _sli_fixture()
    value["scheduled_timeliness"]["eligible_bad"] = True
    with pytest.raises(ValueError, match="count"):
        summarize_sli_evidence(value)
    value = _sli_fixture()
    value["request_availability"]["writing_review"]["excluded"]["provider_failure"] = 1
    with pytest.raises(ValueError, match="exclusion"):
        summarize_sli_evidence(value)


def test_sli_pooled_count_discrepancies_cannot_cancel():
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _sli_fixture()
    value["request_availability"]["writing_review"]["total_observed"] += 1
    value["request_availability"]["coworker_read_admission"]["total_observed"] -= 1
    pooled = summarize_sli_evidence(value)["request_availability"]["pooled"]
    assert pooled["counts_reconciled"] is False
    assert pooled["ratio"] is None
    assert pooled["target_met"] is None


@pytest.mark.parametrize("metric,reason", [
    ("admitted_run_completion", "approved_paused_occurrence"),
    ("scheduled_timeliness", "not_admitted"),
])
def test_sli_exclusion_reasons_cannot_cross_work_denominators(metric, reason):
    from scripts.core_agent_observability import summarize_sli_evidence
    value = _sli_fixture()
    value[metric]["excluded"][reason] = 1
    value[metric]["total_observed"] += 1
    with pytest.raises(ValueError, match="exclusion"):
        summarize_sli_evidence(value)


def test_sli_cli_invalid_evidence_does_not_echo_input_or_write_output(tmp_path, monkeypatch, capsys):
    value = _sli_fixture()
    value["window_start"] = "synthetic-private-marker"
    source, report = tmp_path / "source.json", tmp_path / "report.json"
    source.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["core_agent_observability",
                        "--sli-input", str(source), "--sli-report", str(report)])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "synthetic-private-marker" not in capsys.readouterr().err
    assert not report.exists()


def test_day8_private_report_preserves_individual_rerun_measurements_and_lineage():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    second = _day8_synthetic_rerun(candidate, cost=5)
    second["failure_breakdown"] = {"provider": 1, "model": 0, "tool": 0}
    second["raw_response"] = "private synthetic text not allowed in report"
    third = {
        **second, "attempt_number": 3,
        "attempt_started_at": "2026-01-01T00:00:02+00:00",
        "attempt_finished_at": "2026-01-01T00:00:02.300+00:00",
        "run_id": second["run_id"] + ":third",
        "provider_usage_case_receipt_sha256": hashlib.sha256(b"third-attempt").hexdigest(),
        "passed": True, "human_accepted": True,
        "output_sha256": hashlib.sha256(b"accepted-rerun").hexdigest(),
        "accepted_outcome_ref": "review:rerun:third",
        "verified_artifact_refs": ["artifact:rerun:third"],
        "failure_breakdown": {"provider": 0, "model": 0, "tool": 0},
    }
    candidate["reruns"] = [third, second]
    result = compare_day8_development(baseline, candidate, suite)
    case = next(row for row in result["per_task_comparison"] if row["id"] == second["id"])
    evidence = case["bounded_context_compact_observations"]["rerun_evidence"]
    assert [row["attempt_number"] for row in evidence] == [2, 3]
    for exported, original in zip(evidence, (second, third), strict=True):
        for field in ("run_id", "rerun_of_run_id", "provider_usage_case_receipt_sha256",
                      "case_input_sha256", "source_snapshot_sha256", "output_sha256",
                      "passed", "human_accepted", "safety_passed", "failure_breakdown",
                      "retry_breakdown", "cost_microusd", "cost_components_microusd",
                      "input_tokens", "output_tokens", "end_to_end_latency_ms",
                      "accepted_outcome_ref", "verified_artifact_refs"):
            assert exported[field] == original[field]
        assert "raw_response" not in exported
    assert case["baseline"]["rerun_evidence"] == []
    assert result["profile_summaries"]["bounded_context_compact_observations"]["human_accepted"] == 40


def test_day8_private_report_distinguishes_unknown_rerun_ledger_from_empty():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    del candidate["reruns"]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert all(row["baseline"]["rerun_evidence"] == [] for row in result["per_task_comparison"])
    assert all(row["bounded_context_compact_observations"]["rerun_evidence"] is None
               for row in result["per_task_comparison"])


def test_day8_private_report_retains_unknown_rerun_measurements_without_raw_values():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    rerun = _day8_synthetic_rerun(candidate)
    rerun.update(failure_breakdown=None, safety_passed="unreviewed synthetic value",
                 verified_artifact_refs={"raw": "synthetic"}, accepted_outcome_ref={"raw": "synthetic"})
    candidate["reruns"].append(rerun)
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    case = next(row for row in result["per_task_comparison"] if row["id"] == rerun["id"])
    row = case["bounded_context_compact_observations"]["rerun_evidence"][0]
    for field in ("failure_breakdown", "safety_passed", "verified_artifact_refs", "accepted_outcome_ref"):
        assert row[field] is None
    assert row["cost_microusd"] == rerun["cost_microusd"]


def _bound_sli_inputs(tmp_path, monkeypatch, *, change=None, with_candidate=False, with_ingress=False, with_admitted=False, with_scheduled=False):
    """Synthetic sanitized aggregates and reviewer receipts only."""
    value = _scheduled_inventory_fixture() if with_candidate else _sli_fixture()
    if change == "legacy-schedule":
        value = _sli_fixture()
    if change == "schedule-cutoff-after-review":
        value["scheduled_inventory"]["observed_through"] = "2026-10-01T00:02:00Z"
    rollout = {"release_id": "sli-synthetic", "environment": "staging"}
    paths = {key: tmp_path / f"{key}.json" for key in (
        "rollout", "definition", "source-receipt", "input", "report",
    )}
    def write(key, obj):
        paths[key].write_text(json.dumps(obj) + "\n", encoding="utf-8")
        return hashlib.sha256(paths[key].read_bytes()).hexdigest()
    if with_candidate:
        from scripts.staging_release_freeze import EXPECTED_SCHEMA_REVISION, RUNTIME_CAPABILITY_KEYS
        rollout["capabilities"] = dict.fromkeys(RUNTIME_CAPABILITY_KEYS, False)
    rollout_hash = write("rollout", rollout)
    if with_candidate:
        identity = {
            "api_source_revision": value["revision"], "worker_source_revision": value["revision"],
            "api_build_digest": "sha256:" + "1" * 64, "worker_build_digest": "sha256:" + "2" * 64,
            "alembic_revision": EXPECTED_SCHEMA_REVISION, "provider_id": "synthetic-provider",
            "model_id": "synthetic-model", "context_budget_bytes": 4096,
            "runtime_capabilities": dict(rollout["capabilities"]),
            "canonical_only_capabilities": {"suggestion_model_relevance": False},
            **{key: "3" * 64 for key in ("prompt_registry_sha256", "tool_registry_sha256",
                "reviewed_skills_sha256", "api_readback_sha256", "worker_readback_sha256",
                "schema_readback_sha256")},
        }
        if change == "candidate-flags":
            identity["runtime_capabilities"]["coworker"] = True
        if change == "candidate-build":
            identity["worker_build_digest"] = "unverified"
        manifest = {"schema_version": 2, "release_id": rollout["release_id"],
                    "candidate_revision": value["revision"], "candidate_model": identity["model_id"],
                    "rollout_manifest_sha256": rollout_hash, "candidate_identity": identity}
        if change == "candidate-revision":
            manifest["candidate_revision"] = "f" * 40
        paths["candidate-manifest"] = tmp_path / "candidate-manifest.json"
        candidate_hash = write("candidate-manifest", manifest)
        if change == "candidate-hash":
            candidate_hash = "0" * 64
    value["rollout_manifest_sha256"] = rollout_hash
    definition = {
        "schema_version": 1,
        "release_id": rollout["release_id"],
        "revision": value["revision"],
        "rollout_manifest_sha256": rollout_hash,
        "approved_at": "2026-08-31T23:59:00Z",
        "route_deadlines_ms": {route: 5000 for route in value["enabled_route_classes"]},
        "collection_boundary_ref": "ingress-review",
        "monitoring_ref": "monitoring-review",
        "alerts_ref": "alerts-review",
        "rollback_owner_ref": "rollback-owner-review",
        "owner_c_review_ref": "owner-c-review",
    }
    if with_candidate:
        definition.update(schema_version=2, candidate_manifest_sha256=candidate_hash)
        if "scheduled_inventory" in value:
            definition["scheduled_deadlines_ms"] = dict(value["scheduled_inventory"]["deadline_ms"])
            if change == "schedule-deadline":
                definition["scheduled_deadlines_ms"]["run_admission"] += 1000
    if change == "route":
        definition["route_deadlines_ms"]["artifact_access"] = 5000
    elif change == "deadline":
        definition["route_deadlines_ms"]["writing_review"] = True
    elif change == "late-definition":
        definition["approved_at"] = value["window_end"]
    elif change == "owner":
        definition["rollback_owner_ref"] = ""
    value["definition_sha256"] = write("definition", definition)
    if with_ingress:
        from scripts.core_agent_observability import reconcile_request_observations
        ingress, _ = _ingress_measurements()
        ingress.update(
            release_id=rollout["release_id"], revision=value["revision"],
            rollout_manifest_sha256=rollout_hash, definition_sha256=value["definition_sha256"],
            window_start=value["window_start"], window_end=value["window_end"],
            observed_through=value["window_end"],
        )
        reduced = reconcile_request_observations(ingress, definition, definition_sha256=value["definition_sha256"])
        value["request_availability"] = reduced["request_availability"]
        paths["ingress-source"] = tmp_path / "ingress-source.json"
        ingress_hash = write("ingress-source", ingress)
    if with_admitted:
        from test_cohort_observability_export import _admitted_measurements
        from scripts.cohort_observability_export import reconcile_admitted_observations
        admitted, _, policy = _admitted_measurements()
        identity_fields = {"release_id": rollout["release_id"], "revision": value["revision"],
                           "rollout_manifest_sha256": rollout_hash,
                           "definition_sha256": value["definition_sha256"]}
        policy.update(identity_fields)
        paths["admitted-policy"] = tmp_path / "admitted-policy.json"
        policy_hash = write("admitted-policy", policy)
        admitted.update(identity_fields, policy_sha256=policy_hash,
                        window_start=value["window_start"], window_end=value["window_end"],
                        observed_through=value["window_end"])
        reduced = reconcile_admitted_observations(
            admitted, definition, policy, definition_sha256=value["definition_sha256"], policy_sha256=policy_hash)
        value["admitted_run_completion"] = reduced["admitted_run_completion"]
        paths["admitted-source"] = tmp_path / "admitted-source.json"
        admitted_hash = write("admitted-source", admitted)
    aggregate = {k: v for k, v in value.items() if k != "source_evidence_sha256"}
    aggregate_hash = hashlib.sha256(json.dumps(
        aggregate, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode()).hexdigest()
    receipt = {
        "schema_version": 1,
        "release_id": rollout["release_id"],
        "revision": value["revision"],
        "rollout_manifest_sha256": rollout_hash,
        "definition_sha256": value["definition_sha256"],
        "window_start": value["window_start"],
        "window_end": value["window_end"],
        "aggregate_sha256": aggregate_hash,
        "source_ref": "reviewed-private-aggregate",
        "verified_at": "2026-10-01T00:01:00Z",
        "independently_verified": True,
    }
    if with_ingress:
        receipt["request_observations_sha256"] = ingress_hash
    if with_admitted:
        receipt.update(admitted_observations_sha256=admitted_hash, admitted_policy_sha256=policy_hash)
    if with_scheduled:
        snapshot = {
            "schema_version": 1,
            **{key: receipt[key] for key in ("release_id", "revision", "rollout_manifest_sha256",
                                            "definition_sha256", "window_start", "window_end")},
            "inventory": value["scheduled_inventory"],
            "coverage": {key: value["scheduled_timeliness"][key]
                         for key in ("missing_collection_intervals", "incidents")},
        }
        paths["scheduled-source"] = tmp_path / "scheduled-source.json"
        receipt["scheduled_observations_sha256"] = write("scheduled-source", snapshot)
    if with_candidate:
        receipt.update(schema_version=2, candidate_manifest_sha256=candidate_hash)
        if change == "candidate-receipt":
            receipt["candidate_manifest_sha256"] = "f" * 64
    if change == "aggregate":
        receipt["aggregate_sha256"] = "0" * 64
    elif change == "early-receipt":
        receipt["verified_at"] = value["window_start"]
    elif change == "unverified":
        receipt["independently_verified"] = False
    elif change == "revision":
        receipt["revision"] = "f" * 40
    value["source_evidence_sha256"] = write("source-receipt", receipt)
    if change == "rollout":
        write("rollout", {**rollout, "release_id": "different"})
    write("input", value)
    args = ["core_agent_observability"]
    for key, path in paths.items():
        args.extend(["--sli-" + key, str(path)])
    monkeypatch.setattr("sys.argv", args)
    return paths


@pytest.mark.parametrize("variant", ["valid", "raw-bytes", "aggregate-mismatch", "late-cutoff", "wrong-window"])
def test_sli_export_reconciles_original_ingress_with_reviewed_counts(tmp_path, monkeypatch, variant):
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True, with_ingress=True)
    source = paths["ingress-source"]
    if variant == "raw-bytes":
        source.write_text(json.dumps(json.loads(source.read_text()), indent=2))
    elif variant != "valid":
        ingress = json.loads(source.read_text())
        if variant == "aggregate-mismatch":
            ingress["observed"][0]["outcome"] = "failed"
        elif variant == "late-cutoff":
            ingress["observed_through"] = "2026-10-01T00:02:00Z"
        else:
            ingress["window_end"] = "2026-09-30T00:00:00Z"
        source.write_text(json.dumps(ingress))
        receipt = json.loads(paths["source-receipt"].read_text())
        receipt["request_observations_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        paths["source-receipt"].write_text(json.dumps(receipt))
        counts = json.loads(paths["input"].read_text())
        counts["source_evidence_sha256"] = hashlib.sha256(paths["source-receipt"].read_bytes()).hexdigest()
        paths["input"].write_text(json.dumps(counts))
    if variant == "valid":
        assert main() == 0
        result = json.loads(paths["report"].read_text())
        assert result["provenance"]["request_observations_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert "expected" not in result["provenance"]
    else:
        with pytest.raises(SystemExit):
            main()
        assert not paths["report"].exists()


@pytest.mark.parametrize("variant", ["valid", "source-bytes", "policy-bytes", "aggregate-mismatch", "late-review", "wrong-deadline"])
def test_sli_export_requires_original_admissions_and_policy(tmp_path, monkeypatch, variant):
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True, with_ingress=True, with_admitted=True)
    source, policy = paths["admitted-source"], paths["admitted-policy"]
    if variant in ("source-bytes", "policy-bytes"):
        path = source if variant == "source-bytes" else policy
        path.write_text(json.dumps(json.loads(path.read_text()), indent=2))
    elif variant != "valid":
        admitted = json.loads(source.read_text())
        if variant == "aggregate-mismatch":
            admitted["observed"][0].update(review="rejected")
        elif variant == "late-review":
            admitted["observed"][0]["reviewed_at"] = "2026-10-01T00:02:00Z"
        else:
            rules = json.loads(policy.read_text())
            rules["workflows"]["a" * 64]["deadline_ms"] += 1000
            policy.write_text(json.dumps(rules))
            admitted["policy_sha256"] = hashlib.sha256(policy.read_bytes()).hexdigest()
        source.write_text(json.dumps(admitted))
        receipt = json.loads(paths["source-receipt"].read_text())
        receipt.update(admitted_observations_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                       admitted_policy_sha256=hashlib.sha256(policy.read_bytes()).hexdigest())
        paths["source-receipt"].write_text(json.dumps(receipt))
        counts = json.loads(paths["input"].read_text())
        counts["source_evidence_sha256"] = hashlib.sha256(paths["source-receipt"].read_bytes()).hexdigest()
        paths["input"].write_text(json.dumps(counts))
    if variant == "valid":
        assert main() == 0
        provenance = json.loads(paths["report"].read_text())["provenance"]
        assert provenance["admitted_observations_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert provenance["admitted_policy_sha256"] == hashlib.sha256(policy.read_bytes()).hexdigest()
        assert "workflows" not in provenance
    else:
        with pytest.raises(SystemExit):
            main()
        assert not paths["report"].exists()


def test_sli_matches_independently_reviewed_route_scope_and_receipts(tmp_path, monkeypatch):
    paths = _bound_sli_inputs(tmp_path, monkeypatch)
    assert main() == 0
    result = json.loads(paths["report"].read_text())
    assert result["qualification"] == "REPORT_ONLY"
    assert result["provenance"]["status"] == "MATCHED_REVIEWED_RECEIPTS"
    assert result["provenance"]["release_id"] == "sli-synthetic"
    assert result["provenance"]["candidate_identity_status"] == "UNVERIFIED"
    assert result["provenance"]["route_deadlines_ms"]["writing_review"] == 5000
    assert result["provenance"]["source_receipt_sha256"] == hashlib.sha256(paths["source-receipt"].read_bytes()).hexdigest()


@pytest.mark.parametrize("change", [
    "route", "deadline", "late-definition", "owner", "aggregate",
    "early-receipt", "unverified", "revision", "rollout",
])
def test_sli_rejects_unbound_or_unreviewed_measurement_receipts(tmp_path, monkeypatch, change, capsys):
    paths = _bound_sli_inputs(tmp_path, monkeypatch, change=change)
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
    assert "Invalid SLI evidence" in capsys.readouterr().err
    assert not paths["report"].exists()


def test_sli_refuses_partial_provenance_inputs(tmp_path, monkeypatch, capsys):
    import sys
    paths = _bound_sli_inputs(tmp_path, monkeypatch)
    index = sys.argv.index("--sli-source-receipt")
    monkeypatch.setattr(sys, "argv", sys.argv[:index] + sys.argv[index + 2:])
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
    assert "requires rollout, definition and source receipt together" in capsys.readouterr().err
    assert not paths["report"].exists()


def test_sli_binds_full_sanitized_candidate_runtime_identity(tmp_path, monkeypatch):
    from scripts.ruke_pilot_eval import canonical_sha256
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True)
    assert main() == 0
    report = json.loads(paths["report"].read_text())
    manifest = json.loads(paths["candidate-manifest"].read_text())
    assert report["qualification"] == "REPORT_ONLY"
    assert report["provenance"]["candidate_identity_status"] == "MATCHED_FROZEN_CANDIDATE"
    assert report["provenance"]["candidate_identity_sha256"] == canonical_sha256(manifest["candidate_identity"])
    assert report["provenance"]["candidate_manifest_sha256"] == hashlib.sha256(paths["candidate-manifest"].read_bytes()).hexdigest()


@pytest.mark.parametrize("change", [
    "candidate-flags", "candidate-build", "candidate-revision", "candidate-hash", "candidate-receipt",
    "legacy-schedule", "schedule-deadline", "schedule-cutoff-after-review",
])
def test_sli_rejects_candidate_identity_drift(tmp_path, monkeypatch, change, capsys):
    paths = _bound_sli_inputs(tmp_path, monkeypatch, change=change, with_candidate=True)
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
    assert "Invalid SLI evidence" in capsys.readouterr().err
    assert not paths["report"].exists()

def test_sli_candidate_bound_receipts_cannot_omit_candidate_manifest(tmp_path, monkeypatch, capsys):
    import sys
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True)
    idx = sys.argv.index("--sli-candidate-manifest")
    monkeypatch.setattr(sys, "argv", sys.argv[:idx] + sys.argv[idx + 2:])
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
    assert "Invalid SLI evidence" in capsys.readouterr().err
    assert not paths["report"].exists()

@pytest.mark.parametrize("field", ["attempt_started_at", "attempt_finished_at"])
def test_day8_missing_original_attempt_chronology_cannot_freeze(field):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0].pop(field)
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None
    summary = result["profile_summaries"]["bounded_context_compact_observations"]
    assert summary["error_rate_evidence"]["primary_attempts"]["any_error_rate"] is None


@pytest.mark.parametrize("field,value", [
    ("attempt_started_at", "2026-01-01T00:00:01+00:00"),
    ("attempt_finished_at", "2026-01-01T00:00:00"),
    ("attempt_finished_at", "2099-01-01T00:00:00+00:00"),
])
def test_day8_rejects_invalid_original_attempt_chronology(field, value):
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    candidate["results"][0][field] = value
    with pytest.raises(ValueError, match="attempt chronology"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_rejects_rerun_started_before_original_finished():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    row = _day8_synthetic_rerun(candidate)
    row["attempt_started_at"] = "2026-01-01T00:00:00.100+00:00"
    # Keep the latency claim consistent so the original overlap check,
    # rather than the new duration check, is the reason for rejection.
    row["attempt_finished_at"] = "2026-01-01T00:00:00.400+00:00"
    candidate["reruns"] = [row]
    with pytest.raises(ValueError, match="attempt chronology"):
        compare_day8_development(baseline, candidate, suite)


def test_day8_missing_rerun_chronology_blocks_freeze():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    row = _day8_synthetic_rerun(candidate)
    row.pop("attempt_finished_at")
    candidate["reruns"] = [row]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "BLOCKED"
    assert result["freeze"] is None


def test_day8_reports_original_and_rerun_intervals():
    suite, baseline, candidate = _day8_complete_measurement_fixture()
    row = _day8_synthetic_rerun(candidate, cost=1)
    candidate["reruns"] = [row]
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    case = next(item for item in result["per_task_comparison"] if item["id"] == row["id"])
    measurement = case["bounded_context_compact_observations"]
    for field in ("attempt_started_at", "attempt_finished_at"):
        assert measurement[field] == candidate["results"][0][field]
        assert measurement["rerun_evidence"][0][field] == row[field]

@pytest.mark.parametrize("variant", ["valid", "raw-bytes", "missing-input", "coverage", "identity", "inventory"])
def test_sli_export_binds_original_schedule_snapshot(tmp_path, monkeypatch, variant, capsys):
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True, with_ingress=True, with_admitted=True)
    counts = json.loads(paths["input"].read_text())
    receipt = json.loads(paths["source-receipt"].read_text())
    snapshot = {
        "schema_version": 1,
        **{key: receipt[key] for key in ("release_id", "revision", "rollout_manifest_sha256",
                                        "definition_sha256", "window_start", "window_end")},
        "inventory": json.loads(json.dumps(counts["scheduled_inventory"])),
        "coverage": {key: counts["scheduled_timeliness"][key]
                     for key in ("missing_collection_intervals", "incidents")},
    }
    if variant == "coverage":
        snapshot["coverage"]["missing_collection_intervals"] = 1
    elif variant == "identity":
        snapshot["release_id"] += "-foreign"
    elif variant == "inventory":
        snapshot["inventory"]["expected"] = snapshot["inventory"]["expected"][:1]
    paths["scheduled-source"] = tmp_path / "scheduled-source.json"
    raw = json.dumps(snapshot).encode()
    paths["scheduled-source"].write_bytes(raw)
    receipt["scheduled_observations_sha256"] = hashlib.sha256(raw).hexdigest()
    receipt_raw = json.dumps(receipt).encode()
    paths["source-receipt"].write_bytes(receipt_raw)
    counts["source_evidence_sha256"] = hashlib.sha256(receipt_raw).hexdigest()
    paths["input"].write_text(json.dumps(counts))
    if variant == "raw-bytes":
        paths["scheduled-source"].write_text(json.dumps(snapshot, indent=2))
    args = ["core_agent_observability"]
    for key, path in paths.items():
        if variant == "missing-input" and key == "scheduled-source":
            continue
        args.extend(["--sli-" + key, str(path)])
    monkeypatch.setattr("sys.argv", args)
    if variant == "valid":
        assert main() == 0
        report = json.loads(paths["report"].read_text())
        assert report["provenance"]["scheduled_observations_sha256"] == receipt["scheduled_observations_sha256"]
        assert "inventory" not in report["provenance"]
    else:
        with pytest.raises(SystemExit) as err:
            main()
        assert err.value.code == 2
        assert not paths["report"].exists()
