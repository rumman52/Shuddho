from __future__ import annotations

import json

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for cohort observability tests")

from scripts.cohort_observability_export import atomic_write, operator_status, render_openmetrics


def result(*, decision="CONTINUE_COHORT", breaches=None):
    return {
        "decision": decision,
        "release_id": "coworker-cohort-001",
        "breaches": [] if breaches is None else breaches,
        "rollback": None if decision == "CONTINUE_COHORT" else {
            "global_kill_switch": "SHUDDHO_COWORKER_ENABLED=false"
        },
        "snapshot": {
            "generated_at": "2026-09-22T04:00:00+00:00",
            "window_minutes": 15,
            "cohort_members_configured": 10,
            "active": {
                "tasks": 1,
                "agent_runs": 2,
                "provider_actions": 0,
                "oldest_work_age_seconds": 42,
            },
            "tasks": {
                "samples": 10,
                "completed": 9,
                "failed": 1,
                "needs_input": 0,
                "success_rate": 0.9,
                "failure_rate": 0.1,
            },
            "provider": {
                "samples": 10,
                "failed_or_unknown": 1,
                "failure_rate": 0.1,
                "p95_latency_ms": 1234,
                "window_tokens": 50000,
                "reserved_attempts": 1,
            },
            "agents": {"samples": 5, "failed": 1, "failure_rate": 0.2},
            "research": {"samples": 0, "failed": 0, "failure_rate": None},
            "actions": {
                "samples": 0,
                "failed_or_unknown": 0,
                "outcome_unknown": 0,
                "failure_rate": None,
            },
            "storage": {"total_bytes": 123456},
        },
    }


def _admitted_measurements():
    definition = {"release_id": "candidate", "revision": "a" * 40,
                  "rollout_manifest_sha256": "b" * 64, "approved_at": "2026-08-31T23:59:58Z"}
    policy = {**definition, "schema_version": 1, "definition_sha256": "c" * 64,
              "approved_at": "2026-08-31T23:59:59Z",
              "workflows": {"a" * 64: {"deadline_ms": 2000, "accepted_states": ["completed"]},
                            "b" * 64: {"deadline_ms": 3000, "accepted_states": ["completed", "needs_input"]}}}

    def expected(key, entry, deadline=None, workflow="a", state="admitted", exclusion=None):
        return dict(admission_sha256=key * 64, entry_at=entry, deadline_at=deadline,
                    workflow_sha256=workflow * 64 if workflow is not None else None,
                    admission_state=state, exclusion=exclusion, evidence_sha256="f" * 64)

    def observation(key, state, at, review="accepted"):
        return dict(admission_sha256=key * 64, state=state, observed_at=at, review=review,
                    review_evidence_sha256="e" * 64 if review != "unreviewed" else None,
                    reviewed_at=at if review != "unreviewed" else None, evidence_sha256="d" * 64)

    def t(second):
        return f"2026-09-01T00:00:{second:02d}Z"

    value = {
        "schema_version": 1, "release_id": "candidate", "revision": "a" * 40,
        "rollout_manifest_sha256": "b" * 64, "definition_sha256": "c" * 64,
        "policy_sha256": "d" * 64, "window_start": t(0), "window_end": "2026-09-01T00:01:00Z",
        "observed_through": "2026-09-01T00:01:01Z",
        "coverage": {"missing_collection_intervals": 0, "incidents": 1},
        "expected": [
            expected("1", t(0), t(2)), expected("2", t(1), t(3)),
            expected("3", t(2), t(4)), expected("4", t(3), t(5)),
            expected("5", t(4), t(7), workflow="b"), expected("6", t(5), t(7)),
            expected("7", t(59), "2026-09-01T00:01:02Z", workflow="b"),
            expected("8", t(6), workflow=None, state="not_admitted", exclusion="not_admitted"),
            expected("9", t(7), t(9), exclusion="load_test"),
            expected("a", t(8), workflow=None, state="unknown"),
            expected("b", t(9), t(11)), expected("c", t(10), t(12)),
        ],
        "observed": [
            observation("1", "completed", "2026-09-01T06:00:02+06:00"),
            observation("3", "completed", "2026-09-01T00:00:04.001Z"),
            observation("4", "completed", t(4), review="unreviewed"),
            observation("5", "needs_input", t(7)),
            observation("6", "cancelled", t(6), review="rejected"),
            observation("9", "completed", t(8)),
            observation("b", "failed", t(10), review="unreviewed"),
            observation("c", "needs_input", t(11), review="rejected"),
        ],
    }
    return value, definition, policy


def test_admitted_sli_counts_keep_missing_late_review_and_exclusions_separate():
    from scripts.cohort_observability_export import reconcile_admitted_observations

    value, definition, policy = _admitted_measurements()
    report = reconcile_admitted_observations(value, definition, policy,
                                             definition_sha256="c" * 64, policy_sha256="d" * 64)
    assert report["qualification"] == "REPORT_ONLY"
    assert report["admitted_run_completion"] == {
        "eligible_good": 2, "eligible_bad": 5, "unknown": 3,
        "excluded": {"not_admitted": 1, "load_test": 1},
        "missing_collection_intervals": 0, "incidents": 1, "total_observed": 12,
    }
    assert report["missing_admitted_observations"] == 2
    assert "expected" not in report and "observed" not in report
    value["coverage"]["missing_collection_intervals"] = 1
    report = reconcile_admitted_observations(value, definition, policy,
                                             definition_sha256="c" * 64, policy_sha256="d" * 64)
    assert report["admitted_run_completion"]["eligible_bad"] == 4
    assert report["admitted_run_completion"]["unknown"] == 4


@pytest.mark.parametrize("mutation", [
    "duplicate-admission", "duplicate-terminal", "unknown-run", "outside-window",
    "wrong-deadline", "unknown-workflow", "not-admitted-terminal", "invalid-exclusion",
    "admitted-excluded-as-not-admitted", "missing-review", "accepted-unapproved-state",
    "accepted-failure", "before-admission", "after-cutoff", "naive-deadline", "review-before-terminal",
    "wrong-policy-sha", "wrong-policy-release", "late-policy-approval", "future-observation",
])
def test_admitted_sli_rejects_invalid_original_receipts(mutation):
    from scripts.cohort_observability_export import reconcile_admitted_observations

    value, definition, policy = _admitted_measurements()
    rows, events = value["expected"], value["observed"]
    if mutation == "duplicate-admission":
        rows[1]["admission_sha256"] = rows[0]["admission_sha256"]
    elif mutation == "duplicate-terminal":
        events.append(dict(events[0]))
    elif mutation == "unknown-run":
        events[0]["admission_sha256"] = "0" * 64
    elif mutation == "outside-window":
        rows[0]["entry_at"] = value["window_end"]
    elif mutation == "wrong-deadline":
        rows[0]["deadline_at"] = "2026-09-01T00:00:03Z"
    elif mutation == "unknown-workflow":
        rows[0]["workflow_sha256"] = "c" * 64
    elif mutation == "not-admitted-terminal":
        events[0]["admission_sha256"] = rows[7]["admission_sha256"]
    elif mutation == "invalid-exclusion":
        rows[8]["exclusion"] = "timeout"
    elif mutation == "admitted-excluded-as-not-admitted":
        rows[0]["exclusion"] = "not_admitted"
    elif mutation == "missing-review":
        events[0]["review_evidence_sha256"] = None
    elif mutation == "accepted-unapproved-state":
        events[0]["state"] = "needs_input"
    elif mutation == "accepted-failure":
        events[0]["state"] = "failed"
    elif mutation == "before-admission":
        events[0]["observed_at"] = "2026-08-31T23:59:59Z"
    elif mutation == "after-cutoff":
        events[0]["observed_at"] = "2026-09-01T00:01:02Z"
    elif mutation == "naive-deadline":
        rows[0]["deadline_at"] = "2026-09-01T00:00:02"
    elif mutation == "review-before-terminal":
        events[0]["reviewed_at"] = "2026-09-01T00:00:01Z"
    elif mutation == "wrong-policy-sha":
        value["policy_sha256"] = "a" * 64
    elif mutation == "wrong-policy-release":
        policy["revision"] = "c" * 40
    elif mutation == "late-policy-approval":
        policy["approved_at"] = value["window_end"]
    elif mutation == "future-observation":
        value["observed_through"] = "2999-01-01T00:00:00Z"
    with pytest.raises(ValueError):
        reconcile_admitted_observations(value, definition, policy,
                                        definition_sha256="c" * 64, policy_sha256="d" * 64)


def test_admitted_sli_cli_preserves_output_and_binds_original_inputs(tmp_path, monkeypatch):
    import hashlib
    import sys
    from scripts import cohort_observability_export as obs

    value, definition, policy = _admitted_measurements()
    original, reviewed, frozen, output = (tmp_path / name for name in ("source.json", "definition.json", "policy.json", "counts.json"))
    reviewed.write_text(json.dumps(definition), encoding="utf-8")
    value["definition_sha256"] = policy["definition_sha256"] = hashlib.sha256(reviewed.read_bytes()).hexdigest()
    frozen.write_text(json.dumps(policy), encoding="utf-8")
    value["policy_sha256"] = hashlib.sha256(frozen.read_bytes()).hexdigest()
    original.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["export", "--admission-observations", str(original),
        "--admission-definition", str(reviewed), "--admission-policy", str(frozen),
        "--admission-counts", str(output)])
    obs.main()
    raw = output.read_bytes()
    report = json.loads(raw)
    assert report["input_sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
    assert report["definition_sha256"] == value["definition_sha256"]
    assert report["policy_sha256"] == value["policy_sha256"]
    assert b"admission_sha256" not in raw and b"workflow_sha256" not in raw
    with pytest.raises(SystemExit):
        obs.main()
    assert output.read_bytes() == raw


def test_admitted_sli_count_mode_rejects_live_health_inputs(tmp_path, monkeypatch):
    import sys
    from scripts import cohort_observability_export as obs
    output = tmp_path / "unused.json"
    monkeypatch.setattr(sys, "argv", ["export", "--admission-observations", "source.json",
        "--admission-definition", "definition.json", "--admission-policy", "policy.json",
        "--admission-counts", str(output), "--rollout", "rollout.json"])
    with pytest.raises(SystemExit):
        obs.main()
    assert not output.exists()


def test_openmetrics_export_is_sanitized_and_complete():
    text = render_openmetrics(result())
    assert text.startswith("# HELP shuddho_coworker_cohort_continue")
    assert "shuddho_coworker_cohort_continue 1" in text
    assert "shuddho_coworker_cohort_stop 0" in text
    assert "shuddho_coworker_cohort_model_reserved_attempts 1" in text
    assert "shuddho_coworker_cohort_research_failure_ratio NaN" in text
    assert "shuddho_coworker_cohort_action_failure_ratio NaN" in text
    assert text.endswith("# EOF\n")
    assert "coworker-cohort-001" not in text
    assert "owner_id" not in text
    assert "account_id" not in text
    assert "subject" not in text.lower()
    assert "email" not in text.lower()
    assert "{" not in text  # No metric labels / user-derived dimensions.


def test_stop_decision_and_breach_count_are_exported():
    value = result(
        decision="STOP_ROLLOUT",
        breaches=[{
            "metric": "actions.outcome_unknown",
            "actual": 1,
            "threshold": 0,
            "reason": "Consequential action outcomes are uncertain.",
        }],
    )
    text = render_openmetrics(value)
    assert "shuddho_coworker_cohort_continue 0" in text
    assert "shuddho_coworker_cohort_stop 1" in text
    assert "shuddho_coworker_cohort_breaches 1" in text


def test_operator_status_contains_only_sanitized_decision_context():
    value = result(
        decision="STOP_ROLLOUT",
        breaches=[{
            "metric": "provider.failure_rate",
            "actual": 0.3,
            "threshold": 0.1,
            "reason": "Model/provider failure rate exceeded the rollout limit.",
        }],
    )
    status = operator_status(value)
    assert status["schema_version"] == 1
    assert status["decision"] == "STOP_ROLLOUT"
    assert status["release_id"] == "coworker-cohort-001"
    assert status["cohort_members_configured"] == 10
    assert status["breaches"][0]["metric"] == "provider.failure_rate"
    assert status["rollback"]["global_kill_switch"] == "SHUDDHO_COWORKER_ENABLED=false"
    encoded = json.dumps(status)
    assert "owner_id" not in encoded
    assert "subject" not in encoded
    assert "instruction" not in encoded


def test_atomic_write_replaces_existing_file(tmp_path):
    path = tmp_path / "metrics.prom"
    path.write_text("old\n", encoding="utf-8")
    atomic_write(path, "new\n")
    assert path.read_text(encoding="utf-8") == "new\n"
    assert list(tmp_path.iterdir()) == [path]


def test_new_observability_metrics_are_unknown_for_legacy_snapshot():
    text = render_openmetrics(result())
    assert "shuddho_coworker_cohort_task_dispatch_samples NaN\n" in text
    assert "shuddho_coworker_cohort_agent_dispatch_p95_ms NaN\n" in text
    assert "shuddho_coworker_queue_worker_fresh_running NaN\n" in text
    assert "shuddho_coworker_provider_active_leases NaN\n" in text


def test_dispatch_heartbeat_metrics_preserve_measured_zero_and_privacy():
    value = result()
    snapshot = value["snapshot"]
    snapshot["dispatch"] = {
        "tasks": {"admissions": 2, "samples": 1, "unobserved": 1, "invalid_clock": 0,
                  "p50_ms": 0, "p95_ms": 0, "private_id": "secret-task"},
        "agents": {"admissions": 0, "samples": 0, "unobserved": 0, "invalid_clock": 0,
                   "p50_ms": None, "p95_ms": None},
    }
    snapshot["workers"] = {
        "active_rows": 1, "fresh_running": 0, "stale": 1, "invalid_clock": 0,
        "starting": 0, "draining": 0, "oldest_valid_heartbeat_age_seconds": 16,
        "private_id": "secret-worker",
    }
    snapshot["provider"]["active_leases"] = 0
    text = render_openmetrics(value)
    assert "shuddho_coworker_cohort_task_dispatch_samples 1\n" in text
    assert "shuddho_coworker_cohort_task_dispatch_p95_ms 0\n" in text
    assert "shuddho_coworker_cohort_agent_dispatch_p95_ms NaN\n" in text
    assert "shuddho_coworker_queue_worker_fresh_running 0\n" in text
    assert "shuddho_coworker_queue_worker_stale 1\n" in text
    assert "shuddho_coworker_provider_active_leases 0\n" in text
    assert "secret-task" not in text and "secret-worker" not in text and "{" not in text


def test_terminal_agent_outcome_metrics_distinguish_unknown_and_zero():
    value = result()
    legacy = render_openmetrics(value)
    assert "shuddho_coworker_cohort_agents_blocked NaN\n" in legacy
    value["snapshot"]["agents"].update(completed=4, cancelled=0, needs_input=2, blocked=1)
    metrics = render_openmetrics(value)
    assert "shuddho_coworker_cohort_agents_completed 4\n" in metrics
    assert "shuddho_coworker_cohort_agents_cancelled 0\n" in metrics
    assert "shuddho_coworker_cohort_agents_needs_input 2\n" in metrics
    assert "shuddho_coworker_cohort_agents_blocked 1\n" in metrics
    assert "{" not in metrics


def test_openmetrics_reports_all_time_unresolved_action_count_separately():
    value = result()
    value["snapshot"]["actions"]["unresolved_outcome_unknown"] = 2
    text = render_openmetrics(value)
    assert "shuddho_coworker_cohort_actions_outcome_unknown 0" in text
    assert "shuddho_coworker_cohort_actions_unresolved_outcome_unknown 2" in text
    assert "shuddho_coworker_cohort_actions_unresolved_outcome_unknown NaN" in render_openmetrics(result())


def test_post_window_budget_share_is_unknown_for_legacy_snapshot_and_not_discarded():
    value = result()
    text = render_openmetrics(value)
    assert "shuddho_coworker_cohort_model_post_window_tokens NaN" in text
    assert "shuddho_coworker_cohort_model_post_window_reserved_attempts NaN" in text
    value["snapshot"]["provider"].update(post_window_tokens=123, post_window_reserved_attempts=2)
    text = render_openmetrics(value)
    assert "shuddho_coworker_cohort_model_post_window_tokens 123" in text
    assert "shuddho_coworker_cohort_model_post_window_reserved_attempts 2" in text
    assert "shuddho_coworker_cohort_model_window_tokens 50000" in text
