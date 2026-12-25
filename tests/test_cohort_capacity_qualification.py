from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scripts.cohort_capacity_qualification import (
    CapacityQualificationError,
    evaluate_report,
    qualify,
)


def plan():
    return {
        "release_id": "coworker-cohort-001",
        "final_stage": "cohort-25",
        "freshness_minutes": 120,
        "expected_peak_concurrency": 10,
        "min_reserve_ratio": 1.5,
        "simulated": {
            "min_accounts": 10,
            "min_submitted": 200,
            "min_success_rate": 0.99,
            "max_rejection_rate": 0.01,
            "max_submit_p95_ms": 500,
            "max_submit_p99_ms": 1000,
            "max_completion_p95_ms": 15000,
            "max_completion_p99_ms": 30000,
            "max_queue_age_seconds": 30,
        },
        "live_provider": {
            "min_accounts": 5,
            "min_submitted": 20,
            "min_success_rate": 0.95,
            "max_rejection_rate": 0.05,
            "max_completion_p95_ms": 120000,
            "max_completion_p99_ms": 180000,
            "max_provider_failure_rate": 0.05,
            "max_provider_p95_latency_ms": 90000,
            "max_average_tokens_per_completed_task": 20000,
        },
    }


def report(kind):
    base = {
        "schema_version": 1,
        "release_id": "coworker-cohort-001",
        "kind": kind,
        "generated_at": "2026-09-22T08:30:00+00:00",
        "duration_seconds": 600,
        "accounts": 10 if kind == "simulated" else 5,
        "offered_concurrency": 15,
        "submitted": 200 if kind == "simulated" else 20,
        "completed": 200 if kind == "simulated" else 20,
        "failed": 0,
        "rejected": 0,
        "submit_p95_ms": 120,
        "submit_p99_ms": 250,
        "completion_p95_ms": 8000 if kind == "simulated" else 60000,
        "completion_p99_ms": 12000 if kind == "simulated" else 90000,
        "max_queue_age_seconds": 4,
        "provider_samples": 0 if kind == "simulated" else 20,
        "provider_failed": 0,
        "provider_p95_latency_ms": None if kind == "simulated" else 30000,
        "total_tokens": 0 if kind == "simulated" else 120000,
    }
    return base


def progression():
    return {
        "decision": "HOLD",
        "release_id": "coworker-cohort-001",
        "current_stage": "cohort-25",
        "next_stage": None,
        "reasons": ["final_stage_reached"],
    }


def status():
    return {
        "release_id": "coworker-cohort-001",
        "decision": "CONTINUE_COHORT",
        "generated_at": "2026-09-22T08:40:00+00:00",
        "breaches": [],
    }


def test_capacity_gate_qualifies_measured_reserve():
    value = qualify(
        capacity_plan=plan(),
        progression=progression(),
        simulated=report("simulated"),
        live=report("live_provider"),
        operator_status=status(),
        now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
    )
    assert value["decision"] == "ELIGIBLE_FOR_CAPACITY_REVIEW"
    assert value["required_test_concurrency"] == 15
    assert value["failures"] == []
    assert value["generated_at"] == "2026-09-22T08:45:00+00:00"


@pytest.mark.parametrize("field,value", [
    ("release_id", "different-release"), ("kind", "live_provider"),
    ("schema_version", True), ("submitted", 0), ("completed", 201),
    ("failed", -1), ("rejected", -1), ("duration_seconds", 0),
    ("submit_p95_ms", -1), ("total_tokens", -1), ("provider_failed", 1),
])
def test_in_memory_capacity_requires_same_report_validation_as_file_reader(tmp_path, field, value):
    import json
    from scripts.cohort_capacity_qualification import load_report

    simulated = report("simulated")
    simulated[field] = value
    p = tmp_path / "bad-report.json"
    p.write_text(json.dumps(simulated))
    with pytest.raises(CapacityQualificationError):
        load_report(p, "simulated", plan()["release_id"])
    with pytest.raises(CapacityQualificationError):
        evaluate_report(simulated, plan()["simulated"], kind="simulated", plan=plan())
    with pytest.raises(CapacityQualificationError):
        qualify(capacity_plan=plan(), progression=progression(), simulated=simulated,
                live=report("live_provider"), operator_status=status(),
                now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc))


def test_in_memory_capacity_rejects_malformed_approved_plan():
    approved = plan()
    approved["simulated"]["max_rejection_rate"] = 1.1
    with pytest.raises(CapacityQualificationError):
        qualify(capacity_plan=approved, progression=progression(), simulated=report("simulated"),
                live=report("live_provider"), operator_status=status(),
                now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc))


def test_in_memory_capacity_cannot_substitute_unreviewed_thresholds():
    approved = plan()
    changed = dict(approved["simulated"], min_success_rate=0.0)
    simulated = report("simulated")
    simulated.update(completed=190, failed=10)
    with pytest.raises(CapacityQualificationError, match="reviewed plan"):
        evaluate_report(simulated, changed, kind="simulated", plan=approved)


def test_frozen_pilot_rejects_foreign_in_memory_load_report(tmp_path, monkeypatch):
    import json
    from scripts.cohort_capacity_qualification import qualify_frozen_pilot
    _, paths, _ = _pilot_cli_inputs(tmp_path, monkeypatch)
    read = lambda key: json.loads(paths[key].read_text())
    simulated = read("simulated-report")
    simulated["release_id"] = "unrelated-release"
    binding = read("pilot-binding")
    with pytest.raises(CapacityQualificationError, match="release_id"):
        qualify_frozen_pilot(capacity_plan=read("plan"), rollout=read("rollout"),
                             manifest=read("pilot-manifest"), binding=binding,
                             simulated=simulated, live=read("live-report"),
                             operator_status=read("operator-status"),
                             artifact_sha256=binding["artifact_sha256"])


def test_capacity_gate_requires_final_stage_to_be_fully_earned():
    value = progression()
    value["reasons"] = ["insufficient_provider_samples"]
    with pytest.raises(CapacityQualificationError, match="final_stage_reached"):
        qualify(
            capacity_plan=plan(),
            progression=value,
            simulated=report("simulated"),
            live=report("live_provider"),
            operator_status=status(),
            now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
        )


def test_capacity_gate_requires_reserve_concurrency():
    simulated = report("simulated")
    simulated["offered_concurrency"] = 14
    failures = evaluate_report(
        simulated,
        plan()["simulated"],
        kind="simulated",
        plan=plan(),
    )
    assert any(item["metric"] == "offered_concurrency" for item in failures)


def test_live_capacity_requires_provider_measurements():
    live = report("live_provider")
    live["provider_samples"] = 0
    live["provider_p95_latency_ms"] = None
    failures = evaluate_report(
        live,
        plan()["live_provider"],
        kind="live_provider",
        plan=plan(),
    )
    names = {item["metric"] for item in failures}
    assert "provider_failure_rate" in names
    assert "provider_p95_latency_ms" in names


def test_live_capacity_rejects_excessive_token_cost():
    live = report("live_provider")
    live["total_tokens"] = 500000
    failures = evaluate_report(
        live,
        plan()["live_provider"],
        kind="live_provider",
        plan=plan(),
    )
    assert any(item["metric"] == "average_tokens_per_completed_task" for item in failures)


def test_capacity_gate_requires_fresh_post_report_health():
    operator = status()
    operator["generated_at"] = "2026-09-22T08:20:00+00:00"
    with pytest.raises(CapacityQualificationError, match="after both capacity reports"):
        qualify(
            capacity_plan=plan(),
            progression=progression(),
            simulated=report("simulated"),
            live=report("live_provider"),
            operator_status=operator,
            now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
        )


def test_capacity_gate_rejects_stale_reports():
    with pytest.raises(CapacityQualificationError, match="stale"):
        qualify(
            capacity_plan=plan(),
            progression=progression(),
            simulated=report("simulated"),
            live=report("live_provider"),
            operator_status=status(),
            now=datetime(2026, 9, 22, 11, 0, tzinfo=timezone.utc),
        )


def test_capacity_gate_accepts_dynamic_post_scale_requalification():
    dynamic_plan = plan()
    dynamic_plan["final_stage"] = "cohort-40"
    progression_value = {
        "decision": "ELIGIBLE_FOR_REQUALIFICATION",
        "release_id": "coworker-cohort-001",
        "current_stage": "cohort-40",
        "next_stage": None,
        "stage_max_users": 40,
        "epoch_start": "2026-09-22T08:00:00+00:00",
        "reasons": [],
    }
    value = qualify(
        capacity_plan=dynamic_plan,
        progression=progression_value,
        simulated=report("simulated"),
        live=report("live_provider"),
        operator_status=status(),
        now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
    )
    assert value["decision"] == "ELIGIBLE_FOR_CAPACITY_REVIEW"
    assert value["final_stage"] == "cohort-40"


def test_capacity_gate_rejects_unearned_dynamic_stage():
    dynamic_plan = plan()
    dynamic_plan["final_stage"] = "cohort-40"
    progression_value = {
        "decision": "HOLD",
        "release_id": "coworker-cohort-001",
        "current_stage": "cohort-40",
        "next_stage": None,
        "stage_max_users": 40,
        "epoch_start": "2026-09-22T08:00:00+00:00",
        "reasons": ["insufficient_healthy_windows"],
    }
    with pytest.raises(CapacityQualificationError, match="post-scale observation"):
        qualify(
            capacity_plan=dynamic_plan,
            progression=progression_value,
            simulated=report("simulated"),
            live=report("live_provider"),
            operator_status=status(),
            now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
        )


def test_capacity_propagates_dynamic_rollout_identity():
    dynamic_plan = plan()
    dynamic_plan["final_stage"] = "cohort-40"
    progression_value = {
        "decision": "ELIGIBLE_FOR_REQUALIFICATION",
        "release_id": "coworker-cohort-001",
        "current_stage": "cohort-40",
        "next_stage": None,
        "stage_max_users": 40,
        "epoch_start": "2026-09-22T08:00:00+00:00",
        "rollout_manifest_sha256": "b" * 64,
        "reasons": [],
    }
    value = qualify(
        capacity_plan=dynamic_plan,
        progression=progression_value,
        simulated=report("simulated"),
        live=report("live_provider"),
        operator_status=status(),
        now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
    )
    assert value["rollout_manifest_sha256"] == "b" * 64


@pytest.mark.parametrize("kind,generated_at", [
    ("simulated", "2026-09-22T07:59:00+00:00"),
    ("live_provider", "2026-09-22T08:05:00+00:00"),
])
def test_dynamic_capacity_requires_load_window_after_activation_epoch(kind, generated_at):
    dynamic_plan = plan()
    dynamic_plan["final_stage"] = "cohort-40"
    dynamic_progression = {
        "decision": "ELIGIBLE_FOR_REQUALIFICATION",
        "release_id": "coworker-cohort-001",
        "current_stage": "cohort-40",
        "next_stage": None,
        "stage_max_users": 40,
        "epoch_start": "2026-09-22T08:00:00+00:00",
        "reasons": [],
    }
    simulated, live = report("simulated"), report("live_provider")
    (simulated if kind == "simulated" else live)["generated_at"] = generated_at
    with pytest.raises(CapacityQualificationError, match="activation epoch"):
        qualify(
            capacity_plan=dynamic_plan,
            progression=dynamic_progression,
            simulated=simulated,
            live=live,
            operator_status=status(),
            now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
        )


def test_capacity_gate_rejects_future_post_load_health():
    operator = status()
    operator["generated_at"] = "2026-09-22T08:46:00+00:00"
    with pytest.raises(CapacityQualificationError, match="future"):
        qualify(
            capacity_plan=plan(),
            progression=progression(),
            simulated=report("simulated"),
            live=report("live_provider"),
            operator_status=operator,
            now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc),
        )


def _capacity_measurements():
    def t(second):
        return f"2026-09-22T08:00:{second:02d}Z"

    def provider(key, state, latency, tokens):
        return dict(attempt_sha256=key * 64, state=state, latency_ms=latency, charged_tokens=tokens)

    def task(key, account, start, response, terminal, outcome, queue_age, attempts):
        return dict(task_sha256=key * 64, account_sha256=account * 64, offered_at=t(start),
                    submit_finished_at=t(response) if response is not None else None,
                    terminal_at=t(terminal) if terminal is not None else None, outcome=outcome,
                    max_queue_age_ms=queue_age, provider_attempts=attempts)

    return {
        "schema_version": 1, "release_id": "coworker-cohort-001", "kind": "live_provider",
        "window_start": t(0), "window_end": "2026-09-22T08:01:00Z",
        "tasks": [
            task("1", "a", 0, 1, 10, "completed", 2000, [provider("5", "completed", 1000, 100)]),
            task("2", "b", 5, 7, 15, "completed", 3000,
                 [provider("6", "failed", 500, 50), provider("7", "completed", 2000, 150)]),
            task("3", "a", 10, 11, 11, "rejected", None, []),
            task("4", "b", 20, 21, None, "pending", 39000, [provider("8", "reserved", None, 70)]),
        ],
    }


def test_capacity_report_derives_from_original_measurements():
    from scripts.cohort_capacity_qualification import derive_report, REPORT_KEYS

    result = derive_report(_capacity_measurements())
    assert set(result) == REPORT_KEYS
    assert result == {
        "schema_version": 1, "release_id": "coworker-cohort-001", "kind": "live_provider",
        "generated_at": "2026-09-22T08:01:00+00:00", "duration_seconds": 60,
        "accounts": 2, "offered_concurrency": 2, "submitted": 4, "completed": 2,
        "failed": 0, "rejected": 1, "submit_p95_ms": 2000, "submit_p99_ms": 2000,
        "completion_p95_ms": 10000, "completion_p99_ms": 10000,
        "max_queue_age_seconds": 39, "provider_samples": 3, "provider_failed": 1,
        "provider_p95_latency_ms": 2000, "total_tokens": 370,
    }
    # Pending and rejected submissions remain in the success denominator, and
    # a reserved retry is conservatively charged without counting it as a sample.
    failures = evaluate_report(result, plan()["live_provider"], kind="live_provider", plan=plan())
    assert "success_rate" in {row["metric"] for row in failures}
    assert "provider_failure_rate" in {row["metric"] for row in failures}


@pytest.mark.parametrize("mutation", ["duplicate-task", "duplicate-provider", "out-of-window",
                                      "reversed-terminal", "rejected-provider", "missing-tokens",
                                      "negative-queue", "invalid-account", "simulated-provider",
                                      "future-window", "invalid-status", "invalid-provider-state"])
def test_capacity_measurement_receipts_reject_invalid_source(mutation):
    from scripts.cohort_capacity_qualification import derive_report

    value = _capacity_measurements()
    tasks = value["tasks"]
    if mutation == "duplicate-task":
        tasks[1]["task_sha256"] = tasks[0]["task_sha256"]
    elif mutation == "duplicate-provider":
        tasks[1]["provider_attempts"][0]["attempt_sha256"] = tasks[0]["provider_attempts"][0]["attempt_sha256"]
    elif mutation == "out-of-window":
        tasks[0]["offered_at"] = "2026-09-22T07:59:59Z"
    elif mutation == "reversed-terminal":
        tasks[0]["terminal_at"] = tasks[0]["offered_at"]
    elif mutation == "rejected-provider":
        tasks[2]["provider_attempts"] = tasks[0]["provider_attempts"]
    elif mutation == "missing-tokens":
        tasks[0]["provider_attempts"][0]["charged_tokens"] = None
    elif mutation == "negative-queue":
        tasks[0]["max_queue_age_ms"] = -1
    elif mutation == "invalid-account":
        tasks[0]["account_sha256"] = "private-account-id"
    elif mutation == "simulated-provider":
        value["kind"] = "simulated"
    elif mutation == "future-window":
        value["window_end"] = "2999-01-01T00:00:00Z"
    elif mutation == "invalid-status":
        tasks[0]["outcome"] = "apparently-completed"
    elif mutation == "invalid-provider-state":
        tasks[0]["provider_attempts"][0]["state"] = "invalid"
    with pytest.raises(CapacityQualificationError):
        derive_report(value)


def test_capacity_report_does_not_infer_missing_latency_or_queue_age():
    from scripts.cohort_capacity_qualification import derive_report
    value = _capacity_measurements()
    value["tasks"][3].update(outcome="unknown", submit_finished_at=None, max_queue_age_ms=None)
    value["tasks"][1]["provider_attempts"][0]["latency_ms"] = None
    result = derive_report(value)
    assert result["submitted"] == 4 and result["completed"] == 2
    assert result["submit_p95_ms"] is None and result["submit_p99_ms"] is None
    assert result["max_queue_age_seconds"] is None
    assert result["provider_p95_latency_ms"] is None
    assert result["total_tokens"] == 370


def test_capacity_measurement_cli_binds_actual_bytes_and_preserves_report(tmp_path, monkeypatch, capsys):
    import hashlib
    import json
    import sys
    from scripts import cohort_capacity_qualification as capacity

    source = tmp_path / "original-private-load.json"
    target = tmp_path / "derived-report.json"
    source.write_text(json.dumps(_capacity_measurements()), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["capacity", "--measurements", str(source), "--output", str(target)])
    capacity.main()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "REPORT_ONLY"
    assert receipt["measurement_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert receipt["report_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    original = target.read_bytes()
    assert capacity.load_report(target, "live_provider", "coworker-cohort-001")["submitted"] == 4
    assert b"account_sha256" not in original and b"task_sha256" not in original
    with pytest.raises(SystemExit):
        capacity.main()
    assert target.read_bytes() == original


def test_capacity_derived_simulated_report_uses_no_live_provider_evidence():
    from scripts.cohort_capacity_qualification import derive_report
    value = _capacity_measurements()
    value["kind"] = "simulated"
    for row in value["tasks"]:
        row["provider_attempts"] = []
    value["tasks"][0]["outcome"] = "cancelled"
    value["tasks"][1]["outcome"] = "failed"
    result = derive_report(value)
    assert result["submitted"] == 4 and result["completed"] == 0 and result["failed"] == 1
    assert result["rejected"] == 1 and result["provider_samples"] == 0 and result["total_tokens"] == 0
    assert result["completion_p95_ms"] is None and result["provider_p95_latency_ms"] is None


def test_capacity_measurement_mode_cannot_be_combined_with_qualification(tmp_path, monkeypatch):
    import sys
    from scripts import cohort_capacity_qualification as capacity
    target = tmp_path / "unused.json"
    monkeypatch.setattr(sys, "argv", ["capacity", "--measurements", str(tmp_path / "input.json"),
                                     "--plan", str(tmp_path / "plan.json"), "--output", str(target)])
    with pytest.raises(SystemExit):
        capacity.main()
    assert not target.exists()


def _capacity_cli_inputs(tmp_path, monkeypatch):
    import hashlib
    import json
    import sys
    from datetime import timedelta
    from scripts import cohort_capacity_qualification as capacity

    now = datetime.now(timezone.utc)
    simulated, live, operator = report("simulated"), report("live_provider"), status()
    simulated["generated_at"] = live["generated_at"] = (now - timedelta(minutes=10)).isoformat()
    operator["generated_at"] = (now - timedelta(minutes=5)).isoformat()
    rollout = {"release_id": plan()["release_id"]}
    values = {"plan": plan(), "rollout": rollout, "progression": progression(),
              "simulated-report": simulated, "live-report": live, "operator-status": operator}
    paths = {key: tmp_path / f"{key}.json" for key in values}
    for key, path in paths.items():
        path.write_text(json.dumps(values[key]) + "\n", encoding="utf-8")
    hashes = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in paths.items()}
    args = ["capacity"]
    for key, path in paths.items():
        args.extend([f"--{key}", str(path)])
    output = tmp_path / "qualification.json"
    monkeypatch.setattr(sys, "argv", [*args, "--output", str(output)])
    return capacity, paths, hashes, args, output


@pytest.mark.parametrize("destination", ["existing", "input", "hardlink", "symlink"])
def test_capacity_cli_preserves_existing_evidence(tmp_path, monkeypatch, destination):
    import os
    import sys

    capacity, paths, _, args, output = _capacity_cli_inputs(tmp_path, monkeypatch)
    original = paths["simulated-report"]
    if destination == "existing":
        output.write_text("previous qualification\n", encoding="utf-8")
        original = output
    elif destination == "input":
        output = original
    elif destination == "hardlink":
        os.link(original, output)
    else:
        output.symlink_to(original)
    before = original.read_bytes()
    monkeypatch.setattr(sys, "argv", [*args, "--output", str(output)])
    with pytest.raises(SystemExit) as exc:
        capacity.main()
    assert exc.value.code == 1
    assert original.read_bytes() == before


def test_capacity_cli_binds_digests_of_actual_validated_input_snapshots(tmp_path, monkeypatch):
    import json
    import stat

    capacity, paths, hashes, _, output = _capacity_cli_inputs(tmp_path, monkeypatch)
    original_qualify = capacity.qualify

    def validate_then_later_receipts(**kwargs):
        result = original_qualify(**kwargs)
        # New synthetic snapshots may arrive while the report is compiled.
        # The evidence digest must describe what was validated, not new bytes.
        for path in paths.values():
            path.write_text("{}\n", encoding="utf-8")
        return result

    monkeypatch.setattr(capacity, "qualify", validate_then_later_receipts)
    capacity.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["decision"] == "ELIGIBLE_FOR_CAPACITY_REVIEW"
    assert result["artifact_sha256"] == {
        "capacity_plan": hashes["plan"], "rollout_manifest": hashes["rollout"],
        "progression": hashes["progression"], "simulated_report": hashes["simulated-report"],
        "live_report": hashes["live-report"], "operator_status": hashes["operator-status"],
    }
    assert stat.S_IMODE(output.stat().st_mode) == 0o600


@pytest.mark.parametrize("key", ["plan", "progression", "simulated-report", "live-report", "operator-status"])
def test_capacity_cli_rejects_ambiguous_duplicate_fields(tmp_path, monkeypatch, key):
    capacity, paths, _, _, output = _capacity_cli_inputs(tmp_path, monkeypatch)
    original = paths[key].read_text(encoding="utf-8")
    paths[key].write_text('{"release_id":"old",' + original.lstrip()[1:], encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        capacity.main()
    assert exc.value.code == 1
    assert not output.exists()


def test_capacity_cli_retains_negative_qualification_report(tmp_path, monkeypatch):
    import json

    capacity, paths, _, _, output = _capacity_cli_inputs(tmp_path, monkeypatch)
    simulated = json.loads(paths["simulated-report"].read_text(encoding="utf-8"))
    simulated["offered_concurrency"] = 14
    paths["simulated-report"].write_text(json.dumps(simulated), encoding="utf-8")
    with pytest.raises(SystemExit, match="Capacity qualification failed"):
        capacity.main()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["decision"] == "CAPACITY_NOT_QUALIFIED"
    assert any(row["metric"] == "offered_concurrency" for row in result["failures"])


@pytest.mark.parametrize("kind", ["simulated", "live_provider"])
@pytest.mark.parametrize("field", ["accounts", "offered_concurrency", "submit_p99_ms", "completion_p99_ms"])
def test_capacity_rejects_impossible_measurements_at_both_entrypoints(tmp_path, kind, field):
    import json
    from scripts.cohort_capacity_qualification import load_report

    malformed = report(kind)
    if field in ("accounts", "offered_concurrency"):
        malformed[field] = malformed["submitted"] + 1
        reason = f"{field}.*submitted"
    else:
        prefix = field.split("_")[0]
        malformed[field] = malformed[f"{prefix}_p95_ms"] - 1
        reason = f"{prefix}_p99_ms.*{prefix}_p95_ms"
    path = tmp_path / "report.json"
    path.write_text(json.dumps(malformed), encoding="utf-8")
    with pytest.raises(CapacityQualificationError, match=reason):
        load_report(path, kind, plan()["release_id"])
    with pytest.raises(CapacityQualificationError, match=reason):
        qualify(capacity_plan=plan(), progression=progression(),
                simulated=malformed if kind == "simulated" else report("simulated"),
                live=malformed if kind == "live_provider" else report("live_provider"),
                operator_status=status(), now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc))


def test_capacity_allows_equal_percentiles_and_concurrency_equal_to_submitted():
    simulated, live = report("simulated"), report("live_provider")
    for value in (simulated, live):
        value["offered_concurrency"] = value["submitted"]
        value["accounts"] = value["submitted"]
        value["submit_p99_ms"] = value["submit_p95_ms"]
        value["completion_p99_ms"] = value["completion_p95_ms"]
    result = qualify(capacity_plan=plan(), progression=progression(), simulated=simulated,
                     live=live, operator_status=status(),
                     now=datetime(2026, 9, 22, 8, 45, tzinfo=timezone.utc))
    assert result["decision"] == "ELIGIBLE_FOR_CAPACITY_REVIEW"


def _pilot_cli_inputs(tmp_path, monkeypatch, *, raw=False):
    import hashlib
    import json
    import sys
    from datetime import timedelta
    from test_ruke_pilot_eval import manifest

    capacity, paths, _, _, output = _capacity_cli_inputs(tmp_path, monkeypatch)
    def read(key):
        return json.loads(paths[key].read_text())
    def write(key, value):
        paths.setdefault(key, tmp_path / (key + ".json"))
        paths[key].write_text(json.dumps(value) + "\n", encoding="utf-8")
    def sha(key):
        return hashlib.sha256(paths[key].read_bytes()).hexdigest()

    candidate = manifest()
    rollout = {
        "release_id": plan()["release_id"],
        "environment": "production",
        "cohort": {"reference": "pilot", "max_users": 5},
        "capabilities": candidate["candidate_identity"]["runtime_capabilities"],
    }
    write("rollout", rollout)
    candidate.update(release_id=rollout["release_id"], rollout_manifest_sha256=sha("rollout"))
    write("pilot-manifest", candidate)
    approved = plan()
    approved["final_stage"] = "pilot-preflight"
    write("plan", approved)
    if raw:
        for kind, prefix in (("simulated", "simulated"), ("live_provider", "live")):
            original = read(prefix + "-report")
            end = datetime.fromisoformat(original["generated_at"])
            start = end - timedelta(seconds=600)
            def stamp(seconds):
                return (start + timedelta(seconds=seconds)).isoformat()
            rows = []
            for i in range(original["submitted"]):
                opened = (i // 15) * 10
                rows.append({
                    "task_sha256": hashlib.sha256(f"{prefix}-task-{i}".encode()).hexdigest(),
                    "account_sha256": hashlib.sha256(f"{prefix}-account-{i % original['accounts']}".encode()).hexdigest(),
                    "offered_at": stamp(opened), "submit_finished_at": stamp(opened + 0.1),
                    "terminal_at": stamp(opened + 5), "outcome": "completed", "max_queue_age_ms": 100,
                    "provider_attempts": [] if kind == "simulated" else [{
                        "attempt_sha256": hashlib.sha256(f"provider-{i}".encode()).hexdigest(),
                        "state": "completed", "latency_ms": 1000, "charged_tokens": 100,
                    }],
                })
            source = {"schema_version": 1, "release_id": original["release_id"], "kind": kind,
                      "window_start": start.isoformat(), "window_end": end.isoformat(), "tasks": rows}
            write(prefix + "-measurements", source)
            write(prefix + "-report", capacity.derive_report(source))
    operator = read("operator-status")
    operator.update(decision="STAGING_HEALTHY", environment="staging")
    write("operator-status", reviewed_pilot_health(operator, candidate, sha("rollout")))
    now = datetime.now(timezone.utc)
    frozen = now - timedelta(minutes=30)
    binding = {
        "schema_version": 1,
        "release_id": rollout["release_id"],
        "source_revision": candidate["candidate_revision"],
        "environment": "staging",
        "frozen_at": frozen.isoformat(),
        "verified_at": now.isoformat(),
        "candidate_runtime_verified": True,
        "synthetic_accounts_only": True,
        "budget_approved": True,
        "evidence_ref": "review:synthetic-capacity",
        "artifact_sha256": {
            "capacity_plan": sha("plan"),
            "rollout_manifest": sha("rollout"),
            "candidate_manifest": sha("pilot-manifest"),
            "simulated_report": sha("simulated-report"),
            "live_report": sha("live-report"),
            "operator_status": sha("operator-status"),
        },
    }
    if raw:
        binding["artifact_sha256"].update(
            simulated_measurements=sha("simulated-measurements"), live_measurements=sha("live-measurements"),
        )
    write("pilot-binding", binding)
    args = ["capacity"]
    for key, path in paths.items():
        if key != "progression":
            args.extend([f"--{key}", str(path)])
    monkeypatch.setattr(sys, "argv", [*args, "--output", str(output)])
    return capacity, paths, output


def test_pre_pilot_capacity_qualifies_without_completed_canary(tmp_path, monkeypatch):
    import json
    capacity, paths, output = _pilot_cli_inputs(tmp_path, monkeypatch)
    capacity.main()
    value = json.loads(output.read_text())
    assert value["decision"] == "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"
    assert value["source_revision"] == "a" * 40
    assert value["final_stage"] == "pilot-preflight"
    assert value["failures"] == []
    assert value["artifact_sha256"]["candidate_manifest"]


@pytest.mark.parametrize("tamper", ["original-missing", "original-rewritten", "aggregate-mismatch"])
def test_pilot_capacity_reconciles_sources_before_review(tmp_path, monkeypatch, tamper):
    import hashlib
    import json

    capacity, paths, output = _pilot_cli_inputs(tmp_path, monkeypatch, raw=True)
    source = paths["live-measurements"]
    if tamper == "original-missing":
        source.unlink()
    elif tamper == "original-rewritten":
        # Identical parsed measurements but different bytes are not the reviewed snapshot.
        source.write_text(json.dumps(json.loads(source.read_text()), indent=2))
    else:
        # Even a reviewed digest for a changed source cannot stand in for the
        # original aggregate if its measured token count now differs.
        value = json.loads(source.read_text())
        value["tasks"][0]["provider_attempts"][0]["charged_tokens"] += 100
        source.write_text(json.dumps(value))
        binding = json.loads(paths["pilot-binding"].read_text())
        binding["artifact_sha256"]["live_measurements"] = hashlib.sha256(source.read_bytes()).hexdigest()
        paths["pilot-binding"].write_text(json.dumps(binding))
    with pytest.raises(SystemExit) as exc:
        capacity.main()
    assert exc.value.code == 1
    assert not output.exists()


@pytest.mark.parametrize("mutation", [
    lambda row: row.update(candidate_runtime_verified=False),
    lambda row: row.update(synthetic_accounts_only=False),
    lambda row: row.update(budget_approved=False),
    lambda row: row.update(environment="production"),
    lambda row: row.update(source_revision="b" * 40),
    lambda row: row["artifact_sha256"].update(live_report="0" * 64),
    lambda row: row.update(frozen_at=row["verified_at"]),
], ids=["identity", "synthetic", "budget", "environment", "revision", "report", "window"])
def test_pre_pilot_capacity_rejects_unbound_or_unapproved_evidence(tmp_path, monkeypatch, mutation):
    import json
    capacity, paths, output = _pilot_cli_inputs(tmp_path, monkeypatch)
    receipt = json.loads(paths["pilot-binding"].read_text())
    mutation(receipt)
    paths["pilot-binding"].write_text(json.dumps(receipt))
    with pytest.raises(SystemExit) as exc:
        capacity.main()
    assert exc.value.code == 1
    assert not output.exists()


def test_pre_pilot_capacity_preserves_a_failed_threshold_report(tmp_path, monkeypatch):
    import hashlib
    import json
    capacity, paths, output = _pilot_cli_inputs(tmp_path, monkeypatch)
    live = json.loads(paths["live-report"].read_text())
    live["offered_concurrency"] = 14
    paths["live-report"].write_text(json.dumps(live))
    receipt = json.loads(paths["pilot-binding"].read_text())
    receipt["artifact_sha256"]["live_report"] = hashlib.sha256(paths["live-report"].read_bytes()).hexdigest()
    paths["pilot-binding"].write_text(json.dumps(receipt))
    with pytest.raises(SystemExit, match="Capacity qualification failed"):
        capacity.main()
    value = json.loads(output.read_text())
    assert value["decision"] == "CAPACITY_NOT_QUALIFIED"
    assert value["mode"] == "pre_pilot_staging"
    assert any(item["metric"] == "offered_concurrency" for item in value["failures"])
    original = output.read_bytes()
    with pytest.raises(SystemExit) as err:
        capacity.main()
    assert err.value.code == 1
    assert output.read_bytes() == original


def test_capacity_report_rejects_boolean_schema_version(tmp_path):
    import json
    from scripts.cohort_capacity_qualification import load_report
    value = report("simulated")
    value["schema_version"] = True
    p = tmp_path / "report.json"
    p.write_text(json.dumps(value))
    with pytest.raises(CapacityQualificationError, match="schema_version"):
        load_report(p, "simulated", plan()["release_id"])


def reviewed_pilot_health(operator, candidate, rollout_hash):
    """Only synthetic fixtures; real receipts must preserve operated aggregates."""
    from scripts.ruke_pilot_eval import canonical_sha256
    from test_cohort_health_gate import snapshot, thresholds
    observed = snapshot()
    observed.update(generated_at=operator["generated_at"], cohort_members_configured=5,
                    window_minutes=30)
    observed["actions"]["unresolved_outcome_unknown"] = 0
    limits = thresholds()
    limits["window_minutes"] = 30
    return {
        **operator, "schema_version": 2, "source_revision": candidate["candidate_revision"],
        "rollout_manifest_sha256": rollout_hash,
        "candidate_identity_sha256": canonical_sha256(candidate["candidate_identity"]),
        "snapshot": observed, "thresholds": limits,
    }


@pytest.mark.parametrize("variant", [
    "label-only", "wrong-revision", "wrong-identity", "wrong-rollout",
    "breach", "negative-count", "wrong-rate", "missing-threshold", "wrong-window",
    "no-provider-samples", "unknown-latency", "no-task-samples",
])
def test_pre_pilot_health_recomputes_original_candidate_snapshot(tmp_path, monkeypatch, variant):
    import hashlib
    import json
    capacity, paths, output = _pilot_cli_inputs(tmp_path, monkeypatch)
    candidate = json.loads(paths["pilot-manifest"].read_text())
    binding = json.loads(paths["pilot-binding"].read_text())
    original = json.loads(paths["operator-status"].read_text())
    if variant == "label-only":
        operator = {k: original[k] for k in ("release_id", "decision", "environment", "generated_at", "breaches")}
    else:
        operator = reviewed_pilot_health(original, candidate, binding["artifact_sha256"]["rollout_manifest"])
        if variant == "wrong-revision":
            operator["source_revision"] = "f" * 40
        elif variant == "wrong-identity":
            operator["candidate_identity_sha256"] = "f" * 64
        elif variant == "wrong-rollout":
            operator["rollout_manifest_sha256"] = "f" * 64
        elif variant == "breach":
            operator["snapshot"]["active"]["oldest_work_age_seconds"] = 99999
        elif variant == "negative-count":
            operator["snapshot"]["storage"]["total_bytes"] = -1
        elif variant == "wrong-rate":
            operator["snapshot"]["tasks"]["failure_rate"] = 0
        elif variant == "missing-threshold":
            operator["thresholds"].pop("min_task_samples")
        elif variant == "wrong-window":
            operator["snapshot"]["window_minutes"] = 1
        elif variant == "no-provider-samples":
            operator["snapshot"]["provider"].update(samples=0, failed_or_unknown=0, failure_rate=None, p95_latency_ms=None)
        elif variant == "unknown-latency":
            operator["snapshot"]["provider"]["p95_latency_ms"] = None
        elif variant == "no-task-samples":
            operator["snapshot"]["tasks"].update(samples=0, completed=0, failed=0, needs_input=0, failure_rate=None)
    paths["operator-status"].write_text(json.dumps(operator))
    binding["artifact_sha256"]["operator_status"] = hashlib.sha256(paths["operator-status"].read_bytes()).hexdigest()
    paths["pilot-binding"].write_text(json.dumps(binding))
    with pytest.raises(SystemExit) as err:
        capacity.main()
    assert err.value.code == 1
    assert not output.exists()
