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


def _pilot_cli_inputs(tmp_path, monkeypatch):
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
