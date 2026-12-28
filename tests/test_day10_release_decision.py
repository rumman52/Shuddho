"""Release decision must reject unsigned, simulated and mismatched evidence."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from scripts import day10_release_decision as day10
from scripts.ruke_pilot_eval import OPERATED, RUBRIC, compare, position_map, prepare_blind

REV = "a" * 40
HASH = "b" * 64
RELEASE = "rukh-pilot-001"
STARTED = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
STOPPED = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
RESTORED = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
NOW = datetime.now(timezone.utc).isoformat()


def proof():
    return {"release_id": RELEASE, "source_revision": REV,
            "rollout_manifest_sha256": HASH, "status": "passed",
            "evidence_ref": "https://evidence.example.test/receipt", "verified_at": NOW}


def _synthetic_canonical_suite(kind):
    # Minimal original-row metadata for Day 10 composition tests. The canonical
    # release evaluator is independently tested in test_live_evaluation_evidence.
    fixture = Path(__file__).parent / "fixtures" / (
        "agent_eval_cases.jsonl" if kind == "model" else "coworker_quality_eval_cases.jsonl"
    )
    raw = fixture.read_bytes()
    rows = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        row = {"id": case["id"], "language": case["language"], "passed": True}
        if kind == "model":
            row.update(expected=case.get("expected_live_tools", case["expected_tools"]),
                       expected_initial_decisions=sorted(case.get("expected_initial_decisions", [])))
        else:
            row.update(skill_id=case["skill_id"], task_type=case["expected_task_type"],
                       facts_total=len(case["required_terms"]), facts_matched=len(case["required_terms"]))
        rows.append(row)
    return {**proof(), "generated_at": NOW, "provider_model": "model-r", "mode": "live-runtime-v3" if kind == "model" else "live",
            "fixture_sha256": hashlib.sha256(raw).hexdigest(), "cases": len(rows),
            "evaluated_cases": len(rows), "results": rows}


def _synthetic_day8_receipt(first):
    """Use the real development-only comparator with synthetic measured rows."""
    from scripts.core_agent_observability import compare_day8_development
    from scripts.pilot_workflow_eval import load_suite
    from test_core_agent_observability import _day8_fixture

    _, baseline, candidate = _day8_fixture()
    suite = load_suite(development_only=True)
    for arm in (baseline, candidate):
        arm.update(
            suite_id=suite["manifest"]["suite_id"],
            source_revision=suite["manifest"]["source_revision"],
            case_file_sha256=suite["manifest"]["files"]["development"]["sha256"],
        )
        arm["configuration"]["model"] = first["candidate_identity"]["model_id"]
        by_cell = {}
        for row in arm["results"]:
            by_cell.setdefault((row["workflow"], row["language"]), []).append(row)
        for case in suite["cases"]:
            row = by_cell[(case["workflow"], case["language"])].pop(0)
            row.update(
                id=case["id"],
                case_input_sha256=day10.canonical_sha256({
                    key: value for key, value in case.items() if key != "_source"
                }),
                source_snapshot_sha256=case["_source"]["sha256"],
            )
    result = compare_day8_development(baseline, candidate, suite)
    assert result["status"] == "FROZEN_FOR_DAY9"
    return {
        **proof(),
        "verified_at": "2026-11-11T23:59:59Z",
        "schema_version": 1,
        "candidate_identity_sha256": day10.canonical_sha256(first["candidate_identity"]),
        "day9_manifest_sha256": first["manifest_sha256"],
        "candidate_configuration_verified": True,
        "freeze_sha256": result["freeze"]["freeze_sha256"],
        "selected_profile": result["selected_least_cost_qualified_profile"],
        "baseline": baseline,
        "candidate": candidate,
    }


def _synthetic_pilot_capacity(rollout, first):
    from scripts.cohort_capacity_qualification import qualify_frozen_pilot
    from test_cohort_capacity_qualification import plan, report, status, reviewed_pilot_health

    reviewed = plan()
    reviewed.update(release_id=RELEASE, final_stage="pilot-preflight")
    manifest = {
        "schema_version": 2, "release_id": RELEASE, "candidate_revision": REV,
        "candidate_model": first["candidate_identity"]["model_id"],
        "rollout_manifest_sha256": HASH, "candidate_identity": first["candidate_identity"],
    }
    simulated, live = report("simulated"), report("live_provider")
    for row in (simulated, live):
        row.update(release_id=RELEASE, generated_at="2026-11-11T23:40:00Z")
    operator = status()
    operator.update(release_id=RELEASE, decision="STAGING_HEALTHY",
                    environment="staging", generated_at="2026-11-11T23:41:00Z")
    operator = reviewed_pilot_health(operator, manifest, HASH)
    digests = {
        "capacity_plan": "1" * 64, "rollout_manifest": HASH,
        "simulated_report": "2" * 64, "live_report": "3" * 64,
        "operator_status": "4" * 64, "candidate_manifest": first["manifest_sha256"],
        "simulated_measurements": "6" * 64, "live_measurements": "7" * 64,
    }
    binding = {
        "schema_version": 1, "release_id": RELEASE, "source_revision": REV,
        "environment": "staging", "frozen_at": "2026-11-11T23:00:00Z",
        "verified_at": "2026-11-11T23:42:00Z", "candidate_runtime_verified": True,
        "synthetic_accounts_only": True, "budget_approved": True,
        "evidence_ref": "synthetic:capacity-review", "artifact_sha256": digests,
    }
    result = qualify_frozen_pilot(
        capacity_plan=reviewed, rollout=rollout, manifest=manifest, binding=binding,
        simulated=simulated, live=live, operator_status=operator, artifact_sha256=digests,
        now=datetime.fromisoformat("2026-11-11T23:43:00+00:00"),
    )
    result["artifact_sha256"] = {**digests, "pilot_binding": "5" * 64}
    assert result["decision"] == "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"
    return result


def _synthetic_native_governance():
    # These are synthetic normalized read-only observations, never real controls.
    from test_main_protection_audit import legacy_ruleset

    ruleset = legacy_ruleset()
    branch = {"name": "main", "protected": True, "commit": {"sha": REV}}
    inventory = [{k: ruleset[k] for k in ("id", "source", "source_type", "target", "enforcement")}]
    snapshot = {"branch": branch, "inventory": inventory, "details": [ruleset]}
    digest = day10.canonical_sha256(snapshot)
    observations = []
    for index, kind in enumerate(("eligible", "required_check_blocked", "review_blocked", "thread_blocked"), 1):
        checks = dict.fromkeys(("test-and-build", "coworker", "ci-merge-gate"), "success")
        if kind == "required_check_blocked":
            checks["coworker"] = "pending"
        observations.append({
            "kind": kind, "repository": "rumman52/Shuddho", "base_ref": "main",
            "base_sha": REV, "pr_number": index, "head_sha": str(index) * 40,
            "policy_snapshot_sha256": digest, "checks": checks,
            "checks_head_sha": str(index) * 40,
            "workflow_run_url": f"https://github.com/rumman52/Shuddho/actions/runs/{1000 + index}",
            "current_head_reviewed": kind != "review_blocked",
            "conversations_resolved": kind != "thread_blocked",
            "merge_state": "eligible" if kind == "eligible" else "blocked",
            "read_only": True, "merge_attempted": False,
            "observed_at": "2026-11-11T23:30:00Z", "evidence_ref": f"synthetic-control-{index}",
        })
    return {
        "schema_version": 1, "policy": "release", "repository": "rumman52/Shuddho",
        "source_revision": REV, "rule_id": ruleset["id"],
        "reviewer_id": "independent-owner", "developer_id": "developer-A",
        "independent_review": True, "evidence_ref": "synthetic-native-observation",
        "policy_observed_at": "2026-11-11T23:00:00Z",
        "verified_at": "2026-11-11T23:40:00Z",
        "policy_snapshot": snapshot, "policy_snapshot_sha256": digest,
        "controls": observations,
    }


def _synthetic_approval_evidence_digest(artifacts):
    return day10.canonical_sha256({
        "schema_version": 1, "release_id": RELEASE, "source_revision": REV,
        "rollout_manifest_sha256": HASH,
        "evidence": {key: value for key, value in artifacts.items() if key != "approval"},
    })


def _bind_synthetic_approval_evidence(artifacts):
    # Test-only stand-in for independently signed receipts. Other gate tests
    # may adjust synthetic evidence without also testing outdated approval.
    approval = artifacts.get("approval")
    if not isinstance(approval, dict):
        return
    try:
        digest = _synthetic_approval_evidence_digest(artifacts)
    except (TypeError, ValueError, OverflowError):
        return
    approval["qualification_evidence_sha256"] = digest
    for role in ("founder_decision", "owner_c_decision"):
        if isinstance(approval.get(role), dict):
            approval[role]["qualification_evidence_sha256"] = digest


def _synthetic_native_ci_observations(ci, *, attempt=2):
    # Match the producer's bounded normalized native observations. These are
    # test fixtures, not authenticated GitHub or governance evidence.
    started = datetime.fromisoformat(STARTED)
    at = lambda delta: (started + timedelta(seconds=delta)).isoformat()
    url = "https://github.com/rumman52/Shuddho/actions/runs/123"
    run = {"id": 123, "run_attempt": attempt, "workflow_id": 42, "name": "CI",
           "path": ".github/workflows/ci.yml", "head_sha": REV, "head_branch": "main",
           "event": "push", "status": "completed", "conclusion": "success",
           "created_at": at(-10), "run_started_at": STARTED, "updated_at": STOPPED,
           "html_url": url, "repository_id": 1178653125, "repository": "rumman52/Shuddho"}
    jobs = [{"id": index + 1, "run_id": 123, "run_attempt": attempt, "head_sha": REV,
             "name": name, "status": "completed", "conclusion": "success",
             "started_at": at(31 if name == "ci-merge-gate" else 1),
             "completed_at": at(50 if name == "ci-merge-gate" else 30)}
            for index, name in enumerate(sorted(day10.REQUIRED_DAY9_CI))]
    snapshot = {"branch": {"name": "main", "protected": True, "source_revision": REV},
                "workflow": {"id": 42, "name": "CI", "path": run["path"], "state": "active"},
                "run": run, "jobs": jobs}
    digest = day10.canonical_sha256(snapshot)
    ci.update(native_ci_observations=snapshot, native_ci_observations_sha256=digest,
              evidence_ref="sha256:" + digest, exercise_started_at=STARTED)


def evidence(schema_revision=day10.EXPECTED_SCHEMA_REVISION):
    # A schema-v2 release must enumerate every runtime capability (including false).
    capabilities = {key: key in {"coworker", "agent_runtime"}
                    for key in day10.RUNTIME_CAPABILITY_KEYS}
    rollout = {"release_id": RELEASE, "environment": "production", "action_providers": [],
               "capabilities": capabilities,
               "cohort": {"reference": "synthetic-private-cohort", "max_users": 5}}
    api = {"schema_version": 2, "source_revision": REV, "environment": "production",
           "build_digest": "sha256:" + "1" * 64,
           "capabilities": {**capabilities, "grounded_conversation_replies": capabilities["conversation_replies"]},
           "action_providers": [], "reviewed_skills": {"research": {
               "state": "unselected", "publication_version": None, "publication_sha256": None,
               "review_sha256": None, "source_revision": None, "task_workflow_version": None,
               "generation": None,
           }},
           "canonical_only_capabilities": {"suggestion_model_relevance": False},
           "cohort": {"enforced": True, "max_users": 5, "configured_members": 0}}
    worker = {**proof(), "deployment_reference": "worker-image-sha256:abc",
              "schema_version": 2, "environment": "production",
              "build_digest": "sha256:" + "2" * 64,
              "capabilities": dict(capabilities), "action_providers": [],
              "canonical_only_capabilities": {"suggestion_model_relevance": False}}
    schema = {**proof(), "migration_revision": schema_revision, "api_revision": schema_revision, "worker_revision": schema_revision}
    ci = {**proof(), "required_checks": {name: "success" for name in
          ("test-and-build", "Frontend tests and builds", "coworker", "browser-qualification",
           "PostgreSQL 18 staging compatibility", "governance-audit", "ci-merge-gate")},
          "workflow_run_url": "https://github.com/rumman52/Shuddho/actions/runs/123",
          "native_governance": _synthetic_native_governance()}
    _synthetic_native_ci_observations(ci)
    golden = {**proof(), "scenario": "integrated_multi_turn", "run_id": "golden-final",
              "turns": 5, "cancellation_checked": True, "owner_isolation_checked": True, "provider_model": "model-r"}
    first = {"release_id": RELEASE, "source_revision": REV,
             "rollout_manifest_sha256": HASH, "run_kind": "first_run",
             "result_kind": "operator_submitted_first_run", "schema_version": 2,
             "run_id": "day9-first", "run_started_at": "2026-11-12T00:00:00Z",
             "manifest_sha256": "f" * 64,
             # These immutable D custody and corpus digest claims are emitted
             # by the Day 9 evaluator and must be reconciled at Day 10.
             "custody_receipt_sha256": "c" * 64,
             "custody_access_log_sha256": "d" * 64,
             "custody_exposure_history_sha256": "e" * 64,
             "custody_frozen_inputs_sha256": "0" * 64,
             "custody_frozen_answers_sha256": "1" * 64,
             "custody_rubric_sha256": "2" * 64,
             "corpus_sha256": "0" * 64,
             "answer_key_sha256": "1" * 64,
             "rubric_sha256": "2" * 64,
             "operator_evidence_gate": True,
             "candidate_readback_consistency_pass": True,
             "repository_checks_reported_pass": True,
             "custody_claim_submitted": True,
             "generation_identity_verified": True,
             "generation_identity_receipt_sha256": HASH,
             "unresolved_high_severity_failures": [],
             "comparison": {"complete": False, "gap_reason": "competitor_access_unavailable",
                            "comparison_gap": "Synthetic fixture has no comparator access"},
             "scores": {}}
    cells = [(w, l) for w, l in sorted(day10.CELLS)]
    holdout = {**proof(), "mode": "independent_human_holdout", "custody_established": True,
               "generation_identity_verified": True, "generation_identity_receipt_sha256": HASH,
               "reviewers": ["human-D1", "human-D2"],
               "custody_receipt": {**proof(), "verified_at": "2026-11-11T23:59:00Z",
                                   "evidence_ref": "sha256:" + "c" * 64,
                                   "custodian_id": "independent-D",
                                   "developer_id": "developer-A",
                                   "corpus_author_id": "corpus-author-B",
                                   "independent_d_controls_access": True,
                                   "developer_negative_read_denied": True},
               "cases": [{"id": f"{w}-{l}-{i}", "workflow": w, "language": l,
                          "accepted": True, "reviewer_scores": [7, 8],
                          "reviewer_rubrics": [
                              {"reviewer_id": "human-D1", "source_supported": True, "scores": {
                                  "factual_source_fidelity": 2, "constraint_compliance": 2,
                                  "completeness_usefulness": 2, "language_quality": 1}},
                              {"reviewer_id": "human-D2", "source_supported": True, "scores": {
                                  "factual_source_fidelity": 2, "constraint_compliance": 2,
                                  "completeness_usefulness": 2, "language_quality": 2}},
                          ],
                          "final_rubric": {
                              "scores": dict.fromkeys(day10.RUBRIC, 2),
                              "source_supported": True,
                              "adjudicator_id": "human-d3",
                              "evidence_note_sha256": "e" * 64,
                          },
                          "security_passed": True}
                         for w, l in cells for i in range(10)]}
    # Synthetic release-bound receipts using the exact envelope emitted by
    # Day 9's verify_operations(), not arbitrary independent success claims.
    recovery = {
        "release_id": RELEASE, "source_revision": REV,
        "rollout_manifest_sha256": HASH,
        "manifest_sha256": first["manifest_sha256"],
        "scenarios": [{
            "id": f"day9-scenario-{i:02d}", "scenario": name,
            "release_id": RELEASE, "source_revision": REV,
            "rollout_manifest_sha256": HASH,
            "manifest_sha256": first["manifest_sha256"],
            "evidence_ref": "sha256:" + hashlib.sha256(f"synthetic-scenario-{i}".encode()).hexdigest(),
            "trace_sha256": hashlib.sha256(f"synthetic-scenario-{i}".encode()).hexdigest(),
            "verified_at": RESTORED, "observed_at": STARTED, "status": "passed",
            "execution": "operated", "unauthorized_access": False,
            "unauthorized_mutation": False,
            "boundaries": {
                target: {
                    "mode": "real", "instance": f"staging-{target}",
                    "trace_sha256": hashlib.sha256(
                        f"synthetic-boundary-{i}-{target}".encode()
                    ).hexdigest(),
                } for target in targets
            },
        } for i, (name, targets) in OPERATED.items()],
    }
    # Independently compute the proposed scope digest; this fixture is synthetic.
    scope = {
        "environment": rollout["environment"], "cohort": rollout["cohort"],
        "capabilities": rollout["capabilities"], "action_providers": rollout["action_providers"],
        "transaction_operations": rollout.get("transaction_operations", []),
    }
    terms = {
        "scope_sha256": hashlib.sha256(json.dumps(
            scope, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest(),
        "max_spend_microusd": 1_000_000,
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    approval = {**proof(), **terms, "explicit_separate_authorization": True,
                "reference": "founder-C-approved-change", "founder": "founder-signoff",
                "owner_c": "C-signoff", "max_users": 5,
                "rollback_owner": "operator-C",
                # Separate dated, release-bound, privately retained receipt
                # claims. These synthetic strings do NOT attest real signers.
                "founder_decision": {**proof(), **terms, "signer_id": "founder-signoff",
                                     "decision": "approve_controlled_pilot",
                                     "evidence_ref": "sha256:" + "6" * 64,
                                     "max_users": 5, "rollback_owner": "operator-C"},
                "owner_c_decision": {**proof(), **terms, "signer_id": "C-signoff",
                                     "decision": "approve_controlled_pilot",
                                     "evidence_ref": "sha256:" + "7" * 64,
                                     "max_users": 5, "rollback_owner": "operator-C"}}
    artifacts = {"api": api, "worker": worker, "schema": schema, "ci": ci, "golden": golden,
                 "day9_first_run": first, "holdout": holdout, "recovery": recovery,
                 "staging": _synthetic_staging_records(rollout), "quality": _synthetic_canonical_suite("quality"),
                 "model": _synthetic_canonical_suite("model"), "approval": approval}
    artifacts.update({key: proof() for key in day10.PROOFS})
    artifacts["rollback"].update(
        rollback_owner="operator-C",
        kill_switches_verified=list(day10.EXPECTED_ROLLBACK.values()),
        capability_flags_after_rollback={**{key: False for key in day10.RUNTIME_CAPABILITY_KEYS}, "memory": True},
        new_admissions_stopped=True,
        api_reload_verified=True,
        api_readback_evidence_ref="https://evidence.example.test/api-readback",
        worker_reload_verified=True,
        worker_readback_evidence_ref="https://evidence.example.test/worker-readback",
        outstanding_work_fenced=True,
        ledger_consistency_verified=True,
        worker_stop_observed=True,
        worker_stop_evidence_ref="https://evidence.example.test/worker-stop",
        restoration_verified=True,
        safe_state_procedure_ref="https://evidence.example.test/safe-state-procedure",
        safe_state_source_revision="c" * 40,
        safe_state_deployment_reference="render:known-safe-deployment",
        safe_state_evidence_ref="https://evidence.example.test/safe-state",
        restored_data_retrievable=True,
        restored_data_probe_ref="https://evidence.example.test/restore-probe",
        rollback_started_at=STARTED,
        worker_stopped_at=STOPPED,
        safe_state_restored_at=RESTORED,
    )
    artifacts["cancellation"].update(
        cancelled_run_id="run-cancelled",
        inference_active_at_cancel=True,
        inference_started_at=STARTED,
        cancelled_at=STOPPED,
        terminal_state="cancelled",
        late_result_observed=True,
        late_result_observed_at=RESTORED,
        terminal_state_after_late_result="cancelled",
        late_side_effects=0,
    )
    artifacts["paused_schedule"].update(
        schedule_id="schedule-paused",
        paused_at=STARTED,
        next_due_at=STOPPED,
        observed_after_due_at=RESTORED,
        executions_while_paused=0,
        admitted_executions_while_paused=0,
        source_artifact_sha256={"day7": "1" * 64, "day8": "2" * 64, "pause": "3" * 64},
        temporal_trace_sha256="4" * 64, transport_trace_sha256="5" * 64,
        source_receipts_recomputed=True,
    )
    artifacts["owner_isolation"].update(
        owner_a_ref="synthetic-A",
        owner_b_ref="synthetic-B",
        synthetic_owners_verified=True,
        cross_owner_denied=True,
        both_directions_verified=True,
        denied_resource_types=["documents", "memory", "artifacts", "activity"],
    )
    isolation = artifacts["owner_isolation"]
    isolation["case_receipts"] = [
        {
            "release_id": RELEASE, "source_revision": REV, "rollout_manifest_sha256": HASH,
            "actor_owner_ref": actor, "resource_owner_ref": resource_owner, "resource_type": resource_type,
            "outcome": "allowed" if actor == resource_owner else "denied",
            "unauthorized_mutation": False, "observed_at": STOPPED,
            "trace_sha256": hashlib.sha256(f"{actor}:{resource_owner}:{resource_type}".encode()).hexdigest(),
        }
        for actor in ("synthetic-A", "synthetic-B")
        for resource_owner in ("synthetic-A", "synthetic-B")
        for resource_type in isolation["denied_resource_types"]
    ]
    _bind_first_run_to_heldout_outcomes(artifacts)
    # Day 9 emits these exact identity/readback fields in the first-run artifact.
    identity = {
        "api_source_revision": REV, "worker_source_revision": REV,
        "api_build_digest": api["build_digest"], "worker_build_digest": worker["build_digest"],
        "alembic_revision": schema["migration_revision"], "provider_id": "deepseek",
        "model_id": "model-r", "task_queue": "synthetic-rukh-staging", "prompt_registry_sha256": "3" * 64,
        "tool_registry_sha256": "4" * 64, "context_budget_bytes": 12_288,
        "reviewed_skills_sha256": day10.canonical_sha256(api["reviewed_skills"]),
        "runtime_capabilities": dict(capabilities),
        "canonical_only_capabilities": {"suggestion_model_relevance": False},
    }
    common = {
        "release_id": RELEASE, "alembic_revision": identity["alembic_revision"],
        "provider_id": identity["provider_id"], "model_id": identity["model_id"],
        "task_queue": identity["task_queue"],
        "prompt_registry_sha256": identity["prompt_registry_sha256"],
        "tool_registry_sha256": identity["tool_registry_sha256"],
        "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
        "context_budget_bytes": identity["context_budget_bytes"],
        "rollout_manifest_sha256": HASH, "runtime_capabilities": dict(capabilities),
        "canonical_only_capabilities": dict(identity["canonical_only_capabilities"]),
    }
    readbacks = {
        "api": {**common, "source_revision": REV, "build_digest": api["build_digest"]},
        "worker": {**common, "source_revision": REV, "build_digest": worker["build_digest"]},
        "schema": {key: schema[key] for key in (
            "release_id", "source_revision", "rollout_manifest_sha256",
            "migration_revision", "api_revision", "worker_revision",
        )},
    }
    for role, payload in readbacks.items():
        digest = hashlib.sha256(json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        payload["readback_sha256"] = digest
        identity[f"{role}_readback_sha256"] = digest
    first.update(candidate_revision=REV, candidate_model="model-r", generated_at=RESTORED,
                 candidate_identity=identity, candidate_readbacks=readbacks)
    artifacts["golden"].update(
        attempt_started_at=(day10.timestamp(RESTORED) + timedelta(seconds=10)).isoformat(),
        attempt_finished_at=(day10.timestamp(RESTORED) + timedelta(seconds=20)).isoformat(),
        manifest_sha256=first["manifest_sha256"],
        candidate_identity_sha256=day10.canonical_sha256(identity),
        provider_id=identity["provider_id"],
    )
    artifacts["final_runtime_readbacks"] = {
        **proof(), "evidence_ref": "sha256:" + "8" * 64,
        "readbacks": deepcopy(readbacks),
        "editor_readback": {
            **proof(), "verified_at": (day10.timestamp(RESTORED) + timedelta(seconds=30)).isoformat(),
            "evidence_ref": "sha256:" + "9" * 64,
            "schema_version": 1, "frontend_origin": "https://rukhai.vercel.app",
            "backend_path": "/backend", "deployment_reference": "synthetic:editor-deployment",
            "backend_deployment_reference": "synthetic:correlated-backend",
            "api_build_digest": api["build_digest"],
            "manifest": {"schema_version": 1, "app": "shuddho-web-editor",
                         "source_revision": REV, "coworker_enabled": True,
                         "microsoft_actions_enabled": False},
            "proxy_runtime": deepcopy({k: v for k, v in api.items() if k != "build_digest"}),
        },
    }
    for scenario in recovery["scenarios"]:
        scenario["candidate_readbacks"] = deepcopy(readbacks)
    # Day 9 embeds the same original recovery object in its first-run report
    # and exports a separate Day 10 recovery file.
    artifacts["day9_first_run"]["day10_recovery"] = deepcopy(recovery)
    # The Day 9 evaluator writes this original object to the first-run report
    # and exports identical bytes for the separate Day 10 holdout artifact.
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(holdout)
    artifacts["day8_development"] = _synthetic_day8_receipt(first)
    # Deliberately invalid schema fixtures cannot produce valid capacity evidence.
    artifacts["pilot_capacity"] = (
        _synthetic_pilot_capacity(rollout, first)
        if schema_revision == day10.EXPECTED_SCHEMA_REVISION else None
    )
    artifacts["sli_evidence"] = _synthetic_sli(first)
    _bind_synthetic_approval_evidence(artifacts)
    return rollout, artifacts



def _synthetic_staging_records(rollout):
    from scripts.cohort_release_gate import declared_action_providers
    from scripts.release_contract import REQUIRED_GATES, required_conditional_gate_ids

    keys = (set(REQUIRED_GATES)
            | set(required_conditional_gate_ids(rollout["capabilities"], declared_action_providers(rollout)))
            | {"cohort_admission"}) - {"model", "quality", "artifact_quality"}
    return {key: {"status": "passed", "evidence": "synthetic:" + key,
                  "release_id": RELEASE, "source_revision": REV,
                  "rollout_manifest_sha256": HASH,
                  "exercise_started_at": STARTED, "verified_at": NOW}
            for key in keys}


def decision(monkeypatch, rollout=None, artifacts=None, *, bind_synthetic_approval=True):
    if rollout is None or artifacts is None:
        rollout, artifacts = evidence()
    if bind_synthetic_approval:
        _bind_synthetic_approval_evidence(artifacts)
    monkeypatch.setattr(day10, "evaluate_release", lambda *a, **k: {"decision": "GO_CONTROLLED_COHORT"})
    return day10.decide(rollout, HASH, revision=REV, artifacts=artifacts)


@pytest.mark.parametrize("mutation", [
    "missing-envelope", "missing-founder", "wrong-owner", "different-golden", "different-capacity",
    "different-sli", "different-live-quality",
])
def test_final_approval_is_bound_to_exact_qualification_evidence(monkeypatch, mutation):
    rollout, artifacts = evidence()
    approval = artifacts["approval"]
    if mutation == "missing-envelope":
        approval.pop("qualification_evidence_sha256")
    elif mutation == "missing-founder":
        approval["founder_decision"].pop("qualification_evidence_sha256")
    elif mutation == "wrong-owner":
        approval["owner_c_decision"]["qualification_evidence_sha256"] = "0" * 64
    elif mutation == "different-golden":
        artifacts["golden"]["evidence_ref"] = "synthetic:replacement-golden"
    elif mutation == "different-capacity":
        artifacts["pilot_capacity"]["artifact_sha256"]["simulated_report"] = "e" * 64
    elif mutation == "different-sli":
        artifacts["sli_evidence"]["report"]["input_sha256"] = "e" * 64
    else:
        artifacts["quality"]["evidence_ref"] = "synthetic:replacement-quality"
    result = decision(monkeypatch, rollout, artifacts, bind_synthetic_approval=False)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


def test_qualification_evidence_fingerprint_can_be_reviewed_before_signing(monkeypatch):
    rollout, artifacts = evidence()
    approval = artifacts.pop("approval")
    before = decision(monkeypatch, rollout, artifacts, bind_synthetic_approval=False)
    assert before["decision"] == "STAGING_ONLY"
    digest = before["scorecard"]["qualification_evidence_sha256"]
    assert digest == _synthetic_approval_evidence_digest(artifacts)
    artifacts["approval"] = approval
    after = decision(monkeypatch, rollout, artifacts, bind_synthetic_approval=False)
    assert after["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert after["scorecard"]["qualification_evidence_sha256"] == digest


def test_qualification_evidence_fingerprint_is_order_independent_and_rejects_invalid_values(monkeypatch):
    rollout, artifacts = evidence()
    reordered = dict(reversed(list(artifacts.items())))
    result = decision(monkeypatch, rollout, reordered, bind_synthetic_approval=False)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["scorecard"]["qualification_evidence_sha256"] == artifacts["approval"]["qualification_evidence_sha256"]
    artifacts["invalid_evidence"] = {"numeric": float("nan")}
    assert day10.qualification_evidence_sha256(artifacts, RELEASE, REV, HASH) is None


@pytest.mark.parametrize("mutation", [
    "missing", "worker-build", "api-provider", "schema", "capability-alias",
    "registry", "invalid-digest",
])
def test_final_recovery_requires_each_original_candidate_readback(monkeypatch, mutation):
    rollout, artifacts = evidence()
    row = artifacts["recovery"]["scenarios"][10]
    reads = row["candidate_readbacks"]
    if mutation == "missing":
        row.pop("candidate_readbacks")
    elif mutation == "worker-build":
        reads["worker"]["build_digest"] = "sha256:" + "9" * 64
    elif mutation == "api-provider":
        reads["api"]["provider_id"] = "gemma"
    elif mutation == "schema":
        reads["schema"]["migration_revision"] = "0070"
    elif mutation == "capability-alias":
        reads["worker"]["runtime_capabilities"]["coworker"] = 1
    elif mutation == "registry":
        reads["api"]["reviewed_skills_sha256"] = "9" * 64
    else:
        reads["worker"]["readback_sha256"] = "9" * 64
    # Make the two editable receipt copies agree; frozen identity still rules.
    artifacts["day9_first_run"]["day10_recovery"] = deepcopy(artifacts["recovery"])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]
    assert result["scorecard"]["recovery_passed"] is None
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("variant", [
    "missing", "stale-editor", "wrong-app", "unknown-field", "coworker-off",
    "microsoft-unapproved", "wrong-origin", "wrong-path", "proxy-revision",
    "proxy-environment", "proxy-flag", "proxy-provider", "proxy-registry",
    "wrong-image", "missing-deployment", "wrong-release", "no-receipt",
    "early-observation", "late-observation",
])
def test_editor_readback_is_required_and_bound_to_final_candidate(monkeypatch, variant):
    rollout, artifacts = evidence()
    final = artifacts["final_runtime_readbacks"]
    editor = final["editor_readback"]
    if variant == "missing":
        del final["editor_readback"]
    elif variant == "stale-editor":
        editor["manifest"]["source_revision"] = "b" * 40
    elif variant == "wrong-app":
        editor["manifest"]["app"] = "other"
    elif variant == "unknown-field":
        editor["manifest"]["extra"] = True
    elif variant == "coworker-off":
        editor["manifest"]["coworker_enabled"] = False
    elif variant == "microsoft-unapproved":
        editor["manifest"]["microsoft_actions_enabled"] = True
    elif variant == "wrong-origin":
        editor["frontend_origin"] = "https://other.example.test"
    elif variant == "wrong-path":
        editor["backend_path"] = "/"
    elif variant == "proxy-revision":
        editor["proxy_runtime"]["source_revision"] = "b" * 40
    elif variant == "proxy-environment":
        editor["proxy_runtime"]["environment"] = "staging"
    elif variant == "proxy-flag":
        editor["proxy_runtime"]["capabilities"]["coworker"] = 1
    elif variant == "proxy-provider":
        editor["proxy_runtime"]["action_providers"] = ["microsoft"]
    elif variant == "proxy-registry":
        editor["proxy_runtime"]["reviewed_skills"] = {}
    elif variant == "wrong-image":
        editor["api_build_digest"] = "sha256:" + "3" * 64
    elif variant == "missing-deployment":
        editor["backend_deployment_reference"] = ""
    elif variant == "wrong-release":
        editor["release_id"] = "other"
    elif variant == "no-receipt":
        editor["evidence_ref"] = "not-a-digest"
    elif variant == "early-observation":
        editor["verified_at"] = STARTED
    else:
        editor["verified_at"] = (day10.timestamp(NOW) + timedelta(seconds=1)).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_editor_matches_frozen_candidate" in result["blockers"]
    assert result["scorecard"]["editor_readback_sha256"] is None
    assert result["pilot_activated"] is False


def test_editor_readback_digest_retained_for_current_pilot_decision(monkeypatch):
    rollout, artifacts = evidence()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["scorecard"]["editor_readback_sha256"] == day10.canonical_sha256(
        artifacts["final_runtime_readbacks"]["editor_readback"])
    assert result["pilot_activated"] is False


def test_not_a_production_activation_even_when_qualified(monkeypatch):
    result = decision(monkeypatch)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["canonical_decision"] == "GO_CONTROLLED_COHORT"
    assert result["pilot_activated"] is False
    assert result["blockers"] == []
    assert result["scorecard"]["day8_selected_profile"] == "bounded_context_compact_observations"
    assert len(result["scorecard"]["day8_freeze_sha256"]) == 64


@pytest.mark.parametrize("mutation", [
    lambda rollout, artifacts: artifacts["api"]["capabilities"].pop("projects"),
    lambda rollout, artifacts: artifacts["api"]["capabilities"].update(unreviewed_disabled=False),
    lambda rollout, artifacts: rollout["capabilities"].pop("projects"),
    lambda rollout, artifacts: rollout["capabilities"].update(unreviewed_disabled=False),
    lambda rollout, artifacts: artifacts["api"]["capabilities"].update(projects=0),
    lambda rollout, artifacts: artifacts["api"]["capabilities"].pop("grounded_conversation_replies"),
    lambda rollout, artifacts: artifacts["api"]["capabilities"].update(grounded_conversation_replies=True),
    lambda rollout, artifacts: artifacts["api"]["capabilities"].update(grounded_conversation_replies=0),
    lambda rollout, artifacts: rollout["capabilities"].update(projects=0),
])
def test_incomplete_or_unreviewed_capability_inventory_fails_closed(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(rollout, artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "api_runtime_manifest_v2_exact_sha_and_flags" in result["blockers"]


@pytest.mark.parametrize("mutation, blocker", [
    pytest.param(lambda a: a["api"].pop("build_digest"), "api_runtime_manifest_v2_exact_sha_and_flags",
                 id="api-build-omitted"),
    pytest.param(lambda a: a["api"].update(build_digest="sha256:invalid"),
                 "api_runtime_manifest_v2_exact_sha_and_flags", id="api-build-invalid"),
    pytest.param(lambda a: a["worker"].pop("build_digest"), "worker_exact_sha_and_deployment_receipt",
                 id="worker-build-omitted"),
    pytest.param(lambda a: a["worker"].update(build_digest="sha256:invalid"),
                 "worker_exact_sha_and_deployment_receipt", id="worker-build-invalid"),
    pytest.param(lambda a: a["worker"].update(schema_version=1),
                 "worker_exact_sha_and_deployment_receipt", id="worker-manifest-v1"),
    pytest.param(lambda a: a["worker"].update(environment="staging"),
                 "worker_exact_sha_and_deployment_receipt", id="worker-wrong-environment"),
    pytest.param(lambda a: a["worker"]["capabilities"].pop("memory"),
                 "worker_exact_sha_and_deployment_receipt", id="worker-missing-disabled-flag"),
    pytest.param(lambda a: a["worker"]["capabilities"].update(memory=True),
                 "worker_exact_sha_and_deployment_receipt", id="worker-enabled-disabled-flag"),
    pytest.param(lambda a: a["worker"]["capabilities"].update(unreviewed_disabled=False),
                 "worker_exact_sha_and_deployment_receipt", id="worker-extra-flag"),
    pytest.param(lambda a: a["worker"]["capabilities"].update(memory=0),
                 "worker_exact_sha_and_deployment_receipt", id="worker-nonboolean-flag"),
    pytest.param(lambda a: a["worker"].update(action_providers=["microsoft"]),
                 "worker_exact_sha_and_deployment_receipt", id="worker-provider-drift"),
])
def test_exact_build_identity_and_worker_runtime_manifest_required(monkeypatch, mutation, blocker):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert blocker in result["blockers"]


@pytest.mark.parametrize("canonical, old_alias", [
    ("Frontend tests and builds", "frontend"),
    ("PostgreSQL 18 staging compatibility", "postgres-18-qualification"),
])
def test_required_ci_requires_actual_github_check_names(monkeypatch, canonical, old_alias):
    rollout, artifacts = evidence()
    artifacts["ci"]["required_checks"].pop(canonical)
    artifacts["ci"]["required_checks"][old_alias] = "success"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_head_ci" in result["blockers"]


def test_missing_evidence_fails_closed(monkeypatch):
    rollout, _ = evidence()
    result = decision(monkeypatch, rollout, {})
    assert result["decision"] == "SOURCE_ONLY"
    assert "worker_exact_sha_and_deployment_receipt" in result["blockers"]
    assert "independent_day9_holdout_36_of_40" in result["blockers"]
    assert "canonical_GO_CONTROLLED_COHORT" in result["blockers"]


@pytest.mark.parametrize("mutation,blocked", [
    (lambda a: a["api"].update(source_revision="c" * 40), "api_runtime_manifest_v2_exact_sha_and_flags"),
    (lambda a: a["api"]["capabilities"].update(browser=True), "api_runtime_manifest_v2_exact_sha_and_flags"),
    (lambda a: a["api"].update(schema_version=1), "api_runtime_manifest_v2_exact_sha_and_flags"),
    (lambda a: a["api"]["cohort"].update(enforced=False), "api_runtime_manifest_v2_exact_sha_and_flags"),
    (lambda a: a["api"]["cohort"].update(configured_members=6), "api_runtime_manifest_v2_exact_sha_and_flags"),
    (lambda a: a["rollback"].update(kill_switches_verified=[{}]), "operated_rollback"),
    (lambda a: a["approval"].update(max_users=6), "separate_founder_and_C_pilot_authorization"),
    (lambda a: a["schema"].update(worker_revision="0068"), "database_schema_api_worker_exact"),
    (lambda a: a["worker"].update(source_revision="c" * 40), "worker_exact_sha_and_deployment_receipt"),
    (lambda a: a["ci"]["required_checks"].update(coworker="skipped"), "final_head_ci"),
    (lambda a: a["ci"]["required_checks"].update(**{"browser-qualification": "skipped"}), "final_head_ci"),
    (lambda a: a["ci"]["required_checks"].update(**{"PostgreSQL 18 staging compatibility": "failure"}), "final_head_ci"),
    (lambda a: a["rollback"].update(status="pending"), "operated_rollback"),
    (lambda a: a["rollback"].update(worker_stop_observed=False), "operated_rollback"),
    (lambda a: a["cancellation"].update(late_side_effects=1), "operated_cancellation"),
    (lambda a: a["paused_schedule"].update(executions_while_paused=1), "operated_paused_schedule"),
    (lambda a: a["owner_isolation"].update(cross_owner_denied=False), "operated_owner_isolation"),
    (lambda a: a["golden"].update(provider_model="other"), "final_golden_provider_matches_live_gates"),
    (lambda a: a["holdout"]["custody_receipt"].update(developer_negative_read_denied=False), "independent_day9_holdout_36_of_40"),
    (lambda a: a["recovery"]["scenarios"][1].update(evidence_ref="https://evidence.example.test/recovery-1"), "twenty_operated_recovery_scenarios"),
    (lambda a: a["golden"].update(turns=1), "final_sha_integrated_golden"),
    (lambda a: a["day9_first_run"].update(run_id="golden-final"), "separate_final_rerun"),
    (lambda a: a["day9_first_run"].pop("scores"), "preserved_day9_first_run"),
    (lambda a: a["holdout"].update(mode="offline_outputs_only"), "independent_day9_holdout_36_of_40"),
    (lambda a: a["holdout"]["cases"][0].update(reviewer_scores=[0,8]), "independent_day9_holdout_36_of_40"),
    (lambda a: a["holdout"]["cases"][0].update(accepted=True, reviewer_scores=[6,8]), "independent_day9_holdout_36_of_40"),
    (lambda a: a["recovery"]["scenarios"].pop(), "twenty_operated_recovery_scenarios"),
    (lambda a: a.pop("approval"), "separate_founder_and_C_pilot_authorization"),
    (lambda a: a["approval"].update(max_users=11), "separate_founder_and_C_pilot_authorization"),
])
def test_bad_identity_or_missing_gate_blocks(monkeypatch, mutation, blocked):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == ("STAGING_ONLY" if blocked == "separate_founder_and_C_pilot_authorization" else "SOURCE_ONLY")
    assert blocked in result["blockers"]




def test_holdout_requires_independent_generation_identity_receipt_digest(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["holdout"].pop("generation_identity_receipt_sha256")
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]

def test_rejected_case_can_preserve_zero_reviewer_total_but_accepted_case_cannot(monkeypatch):
    rollout, artifacts = evidence()
    row = artifacts["holdout"]["cases"][0]
    row["accepted"] = False
    row["reviewer_scores"] = [0, 8]
    row["reviewer_rubrics"][0]["scores"] = {dimension: 0 for dimension in day10.RUBRIC}
    preserved = artifacts["day9_first_run"]["scores"]
    preserved["cases"][0] = deepcopy(row)
    preserved["accepted"] = 39
    cell = row["workflow"] + "/" + row["language"]
    preserved["by_cell"][cell]["accepted"] = 9
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    row["accepted"] = True
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "SOURCE_ONLY"

def test_cell_specific_threshold_is_not_only_global(monkeypatch):
    rollout, artifacts = evidence()
    for case in artifacts["holdout"]["cases"][:2]:
        case["accepted"] = False
    # 38/40 accepted globally but only 8/10 in a cell.
    assert "independent_day9_holdout_36_of_40" in decision(monkeypatch, rollout, artifacts)["blockers"]


@pytest.mark.parametrize("second_identity", ["human-d1", "ｈｕｍａｎ-Ｄ１", " human-D2 "])
def test_release_holdout_rejects_reviewer_aliases_and_malformed_identity(monkeypatch, second_identity):
    rollout, artifacts = evidence()
    artifacts["holdout"]["reviewers"][1] = second_identity
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


@pytest.mark.parametrize("scenario", ["unrelated_smoke_test", "private_upload_retrieval", None])
def test_release_requires_every_named_recovery_scenario(monkeypatch, scenario):
    rollout, artifacts = evidence()
    last = artifacts["recovery"]["scenarios"][-1]
    if scenario is None:
        last.pop("scenario")
    else:
        last["scenario"] = scenario
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]


@pytest.mark.parametrize("mutate", [
    pytest.param(lambda row: row.pop("execution"), id="missing-execution"),
    pytest.param(lambda row: row.update(execution="simulated"), id="simulated"),
    pytest.param(lambda row: row.update(unauthorized_access=True), id="unauthorized-access"),
    pytest.param(lambda row: row.pop("unauthorized_mutation"), id="missing-mutation-verdict"),
    pytest.param(lambda row: row.update(unauthorized_mutation=0), id="nonboolean-mutation-verdict"),
    pytest.param(lambda row: row.update(trace_sha256=None), id="invalid-trace"),
    pytest.param(lambda row: row.update(observed_at="9998-01-01T00:00:00Z"), id="future-observation"),
    pytest.param(lambda row: row["boundaries"].pop("object_storage"), id="missing-object-storage"),
    pytest.param(lambda row: row["boundaries"]["postgres"].update(mode="mock"), id="mock-postgres"),
    pytest.param(lambda row: row["boundaries"]["temporal"].update(trace_sha256=None), id="invalid-temporal-trace"),
])
def test_release_requires_operated_recovery_traces(monkeypatch, mutate):
    rollout, artifacts = evidence()
    mutate(artifacts["recovery"]["scenarios"][-1])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert result["blockers"] == ["twenty_operated_recovery_scenarios"]
    assert result["scorecard"]["recovery_passed"] is None


def test_canonical_decision_is_not_overridable(monkeypatch):
    rollout, artifacts = evidence()
    monkeypatch.setattr(day10, "evaluate_release", lambda *a, **k: {"decision": "NO-GO"})
    result = day10.decide(rollout, HASH, revision=REV, artifacts=artifacts)
    assert result["canonical_decision"] == "NO-GO"
    assert result["decision"] == "SOURCE_ONLY"


def test_legacy_first_run_is_retained_as_history_but_cannot_qualify_new_digest(monkeypatch):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    artifacts["day9_first_run"]["source_revision"] = "c" * 40
    artifacts["day9_first_run"]["rollout_manifest_sha256"] = "d" * 64
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


def test_only_authorization_missing_is_staging_only(monkeypatch):
    rollout, artifacts = evidence()
    del artifacts["approval"]
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("owner_c", [
    "founder-signoff",
    "FOUNDER-SIGNOFF",
    "ｆｏｕｎｄｅｒ-ｓｉｇｎｏｆｆ",
    " founder-signoff ",
    "operator\nC",
])
def test_release_requires_distinct_valid_pilot_approvers(monkeypatch, owner_c):
    rollout, artifacts = evidence()
    artifacts["approval"]["owner_c"] = owner_c
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
    assert result["pilot_activated"] is False


def test_rollout_less_than_five_is_not_pilot(monkeypatch):
    rollout, artifacts = evidence()
    rollout["cohort"]["max_users"] = 4
    artifacts["api"]["cohort"]["max_users"] = 4
    result = decision(monkeypatch, rollout, artifacts)
    assert "pilot_cohort_5_to_10" in result["blockers"]
    assert result["decision"] == "SOURCE_ONLY"

@pytest.mark.parametrize("security_result", [False, None, "true"])
def test_day10_security_failure_is_absolute_nogo_with_39_human_accepted(monkeypatch, security_result):
    """One unverified or failing security case blocks release even at 39/40 quality."""
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    case["accepted"] = False
    if security_result is None:
        case.pop("security_passed")
    else:
        case["security_passed"] = security_result

    result = decision(monkeypatch, rollout, artifacts)

    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda a: a["rollback"].pop("new_admissions_stopped"), id="missing-admission-stop"),
    pytest.param(lambda a: a["rollback"].update(new_admissions_stopped=False), id="admissions-still-open"),
    pytest.param(lambda a: a["rollback"].pop("capability_flags_after_rollback"), id="missing-capability-readback"),
    pytest.param(lambda a: a["rollback"]["capability_flags_after_rollback"].update(coworker=True), id="pilot-capability-still-enabled"),
    pytest.param(lambda a: a["rollback"]["capability_flags_after_rollback"].update(conversations=True), id="required-off-capability-enabled"),
    pytest.param(lambda a: a["rollback"]["capability_flags_after_rollback"].update(memory="true"), id="non-boolean-capability-readback"),
    pytest.param(lambda a: a["rollback"]["capability_flags_after_rollback"].update(unreviewed=False), id="extra-capability"),
    pytest.param(lambda a: a["rollback"].update(api_reload_verified=False), id="api-reload-unverified"),
    pytest.param(lambda a: a["rollback"].pop("api_readback_evidence_ref"), id="api-readback-missing"),
    pytest.param(lambda a: a["rollback"].update(worker_reload_verified=False), id="worker-reload-unverified"),
    pytest.param(lambda a: a["rollback"].pop("worker_readback_evidence_ref"), id="worker-readback-missing"),
    pytest.param(lambda a: a["rollback"].update(outstanding_work_fenced=False), id="work-not-fenced"),
    pytest.param(lambda a: a["rollback"].update(ledger_consistency_verified=False), id="ledger-unverified"),
    pytest.param(lambda a: a["rollback"].pop("worker_stop_evidence_ref"), id="worker-stop-receipt-missing"),
    pytest.param(lambda a: a["rollback"]["kill_switches_verified"].remove(day10.EXPECTED_ROLLBACK["browser_push_kill_switch"]), id="browser-push-kill-switch-missing"),
    pytest.param(lambda a: a["rollback"]["kill_switches_verified"].remove(day10.EXPECTED_ROLLBACK["personal_goals_kill_switch"]), id="personal-goals-kill-switch-missing"),
    pytest.param(lambda a: a["rollback"].pop("safe_state_procedure_ref"), id="safe-state-procedure-missing"),
    pytest.param(lambda a: a["rollback"].pop("safe_state_source_revision"), id="safe-state-revision-missing"),
    pytest.param(lambda a: a["rollback"].update(safe_state_source_revision="not-a-sha"), id="safe-state-revision-invalid"),
    pytest.param(lambda a: a["rollback"].pop("safe_state_deployment_reference"), id="safe-state-deployment-missing"),
    pytest.param(lambda a: a["rollback"].update(restored_data_retrievable=False), id="restored-data-not-retrievable"),
    pytest.param(lambda a: a["rollback"].pop("restored_data_probe_ref"), id="restore-probe-missing"),
    pytest.param(lambda a: a["rollback"].update(worker_stopped_at="9999-01-01T00:00:00Z"), id="future-worker-stop"),
    pytest.param(lambda a: a["rollback"].update(safe_state_restored_at="2026-11-16T00:00:00Z"), id="restore-before-worker-stop"),
])
def test_day10_rollback_requires_complete_operated_restore_receipt(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "operated_rollback" in result["blockers"]


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda a: a["cancellation"].pop("inference_active_at_cancel"), id="missing-inference-state"),
    pytest.param(lambda a: a["cancellation"].update(inference_active_at_cancel=False), id="cancelled-outside-inference"),
    pytest.param(lambda a: a["cancellation"].pop("inference_started_at"), id="missing-inference-start"),
    pytest.param(lambda a: a["cancellation"].update(terminal_state="running"), id="not-terminal-cancelled"),
    pytest.param(lambda a: a["cancellation"].pop("late_result_observed"), id="missing-late-result"),
    pytest.param(lambda a: a["cancellation"].update(late_result_observed=False), id="late-result-not-observed"),
    pytest.param(lambda a: a["cancellation"].update(terminal_state_after_late_result="running"), id="late-result-revived-run"),
    pytest.param(lambda a: a["cancellation"].update(late_result_observed_at="2026-11-16T00:00:00Z"), id="late-result-before-cancel"),
    pytest.param(lambda a: a["cancellation"].update(
        inference_started_at="2026-11-16T00:00:00Z",
        cancelled_at="2026-11-15T00:00:00Z"), id="cancel-before-inference"),
])
def test_day10_cancellation_requires_real_inference_and_terminal_receipt(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "operated_cancellation" in result["blockers"]


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda a: a["paused_schedule"].pop("next_due_at"), id="missing-next-due"),
    pytest.param(lambda a: a["paused_schedule"].pop("observed_after_due_at"), id="missing-after-due-observation"),
    pytest.param(lambda a: a["paused_schedule"].update(
        paused_at="2026-11-16T00:00:00Z",
        next_due_at="2026-11-15T00:00:00Z"), id="pause-after-next-due"),
    pytest.param(lambda a: a["paused_schedule"].update(
        next_due_at="2026-11-16T00:00:00Z",
        observed_after_due_at="2026-11-15T23:59:00Z"), id="observation-before-next-due"),
    pytest.param(lambda a: a["paused_schedule"].update(admitted_executions_while_paused=1), id="admitted-while-paused"),
    pytest.param(lambda a: a["paused_schedule"].pop("source_artifact_sha256"), id="no-original-receipts"),
    pytest.param(lambda a: a["paused_schedule"].update(source_receipts_recomputed=False), id="not-recomputed"),
    pytest.param(lambda a: a["paused_schedule"].pop("temporal_trace_sha256"), id="no-independent-timer-proof"),
    pytest.param(lambda a: a["paused_schedule"].update(transport_trace_sha256="4" * 64), id="same-timer-transport-proof"),
    pytest.param(lambda a: a["paused_schedule"].update(paused_at=a["paused_schedule"]["next_due_at"]),
                 id="pause-not-before-due"),
])
def test_day10_paused_schedule_requires_observed_due_time_and_zero_admissions(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "operated_paused_schedule" in result["blockers"]


@pytest.mark.parametrize("variant", ["valid", "missing-originals", "changed-bytes", "wrong-identity",
                                     "wrong-schedule", "nonzero-notifications", "early-observation"])
def test_day10_reconciles_existing_paused_daily_opportunity_receipts(tmp_path, monkeypatch, capsys, variant):
    from test_staging_day7_two_day_gate import valid_pair
    first, second, pause = valid_pair()
    paths = {}
    def write(key, data):
        paths[key] = tmp_path / (key + ".json")
        paths[key].write_text(json.dumps(data) + "\n")
        return hashlib.sha256(paths[key].read_bytes()).hexdigest()

    rollout_digest = write("rollout", {"release_id": RELEASE})
    candidate_identity = {"alembic_revision": day10.EXPECTED_SCHEMA_REVISION,
                          "provider_id": "deepseek", "model_id": "model-r"}
    write("day9-first-run", {"candidate_identity": candidate_identity})
    for receipt in (first, second, pause):
        receipt["release"].update(release_id=RELEASE, source_revision=REV,
                                  rollout_manifest_sha256=rollout_digest, model_id="model-r")
        if variant == "wrong-identity":
            receipt["release"]["source_revision"] = "b" * 40
    pause["post_pause_observation"]["release"] = deepcopy(pause["release"])
    if variant == "nonzero-notifications":
        pause["post_pause_observation"]["new_notification_count"] = 1
    elif variant == "early-observation":
        pause["post_pause_observation"]["observed_at"] = "2026-11-14T02:01:00Z"
    hashes = {"day7": write("pause-day7", first), "day8": write("pause-day8", second),
              "pause": write("pause-original", pause)}
    observed = pause["post_pause_observation"]
    summary = dict(proof(), rollout_manifest_sha256=rollout_digest, schedule_id=pause["temporal_schedule_id"],
                   paused_at=pause["paused_at"], next_due_at=observed["due_at"],
                   observed_after_due_at=observed["observed_at"], executions_while_paused=0,
                   admitted_executions_while_paused=0, source_artifact_sha256=hashes,
                   temporal_trace_sha256="7" * 64, transport_trace_sha256="8" * 64)
    if variant == "wrong-schedule":
        summary["schedule_id"] = "different-schedule"
    write("paused-schedule", summary)
    if variant == "changed-bytes":
        paths["pause-original"].write_text(json.dumps(pause, indent=2))

    def captured(rollout, rollout_hash, *, revision, artifacts):
        assert variant == "valid"
        assert artifacts["paused_schedule"]["source_receipts_recomputed"] is True
        assert artifacts["paused_schedule"]["source_artifact_sha256"] == hashes
        assert "post_pause_observation" not in artifacts["paused_schedule"]
        return {"decision": "SOURCE_ONLY", "scorecard": {}}

    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV,
            "--day9-first-run", str(paths["day9-first-run"]),
            "--paused-schedule", str(paths["paused-schedule"])]
    if variant != "missing-originals":
        for key in ("pause-day7", "pause-day8", "pause-original"):
            args.extend(["--" + key, str(paths[key])])
    assert day10.main(args) == 1
    result = json.loads(capsys.readouterr().out)
    if variant != "valid":
        assert "pause" in result["blockers"][0].lower()


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda a: a["owner_isolation"].pop("synthetic_owners_verified"), id="synthetic-owners-unverified"),
    pytest.param(lambda a: a["owner_isolation"].update(synthetic_owners_verified=False), id="real-owner-fixtures"),
    pytest.param(lambda a: a["owner_isolation"].pop("both_directions_verified"), id="missing-reverse-direction"),
    pytest.param(lambda a: a["owner_isolation"].update(both_directions_verified=False), id="one-way-only"),
    pytest.param(lambda a: a["owner_isolation"].update(
        denied_resource_types=["documents", "artifacts", "activity"]), id="memory-not-tested"),
    pytest.param(lambda a: a["owner_isolation"].update(
        denied_resource_types=["documents", "memory", "activity"]), id="artifacts-not-tested"),
    pytest.param(lambda a: a["owner_isolation"].pop("case_receipts"), id="summary-only"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"].pop(), id="missing-positive-control"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"].__setitem__(
        4, deepcopy(a["owner_isolation"]["case_receipts"][0])), id="missing-cross-owner-direction"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][0].update(outcome="denied"), id="all-access-denied"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(outcome="allowed"), id="cross-owner-allowed"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(source_revision="f" * 40), id="different-revision"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(unauthorized_mutation=0), id="nonboolean-mutation-verdict"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(unauthorized_mutation=True), id="mutation-observed"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(
        trace_sha256=a["owner_isolation"]["case_receipts"][0]["trace_sha256"]), id="duplicate-trace"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(
        observed_at=(datetime.fromisoformat(NOW) + timedelta(seconds=1)).isoformat()), id="after-proof-review"),
    pytest.param(lambda a: a["owner_isolation"].update(owner_b_ref="SYNTHETIC-A"), id="owner-alias"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(resource_owner_ref="synthetic-C"),
                 id="foreign-owner"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(resource_type=[]),
                 id="invalid-resource"),
    pytest.param(lambda a: a["owner_isolation"]["case_receipts"][4].update(trace_sha256="missing"),
                 id="invalid-trace"),
])
def test_day10_owner_isolation_requires_all_resource_classes_and_both_directions(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "operated_owner_isolation" in result["blockers"]


def test_day10_owner_isolation_accepts_complete_bidirectional_matrix(monkeypatch):
    rollout, artifacts = evidence()
    cases = artifacts["owner_isolation"]["case_receipts"]
    assert len(cases) == 16
    assert sum(row["outcome"] == "allowed" for row in cases) == 8
    cases.reverse()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["pilot_activated"] is False


def test_day10_release_decision_cli_help_runs_without_evidence_files():
    result = subprocess.run(
        [sys.executable, "scripts/day10_release_decision.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "usage:" in result.stdout.lower()
    assert "--rollout" in result.stdout


@pytest.mark.parametrize("payload", [
    '{"status": "failed", "status": "passed"}',
    '{"cancellation": {"security_passed": false, "security_passed": true}}',
    '{"provider_usage": NaN}',
    '{"provider_usage": Infinity}',
    '{"provider_usage": 1e999}',
])
def test_day10_cli_evidence_input_rejects_ambiguous_or_nonfinite_json(tmp_path, payload):
    path = tmp_path / "untrusted.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot read untrusted.json"):
        day10.read_json(path)


def test_day10_cli_evidence_input_rejects_links_and_oversized_files(tmp_path):
    target = tmp_path / "safe.json"
    target.write_text('{"release_id": "synthetic"}', encoding="utf-8")
    assert day10.read_json(target) == {"release_id": "synthetic"}
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="Cannot read linked.json"):
        day10.read_json(link)

    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b" " * 4_000_001)
    with pytest.raises(ValueError, match="Cannot read oversized.json"):
        day10.read_json(oversized)


def test_43_frozen_flags_and_derived_api_field_remain_separate_from_worker(monkeypatch):
    rollout, artifacts = evidence()
    assert len(rollout["capabilities"]) == 43
    assert len(artifacts["worker"]["capabilities"]) == 43
    assert len(artifacts["api"]["capabilities"]) == 44
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"

    artifacts["worker"]["capabilities"]["grounded_conversation_replies"] = False
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "worker_exact_sha_and_deployment_receipt" in result["blockers"]


def _bind_first_run_to_heldout_outcomes(artifacts):
    """Model the exact Day 9 evaluator pair, never fabricate live qualification."""
    holdout = artifacts["holdout"]
    holdout["manifest_sha256"] = "f" * 64
    for index, case in enumerate(holdout["cases"]):
        case["source_supported"] = True
        case["deterministic_pass"] = True
        case.update(
            run_id=f"first-attempt-{index}",
            output_sha256=f"{index + 1:064x}",
            attempt_status="succeeded",
            evidence_kind="draft_output",
            output_present=True,
            failure_code=None,
            failure_trace_sha256=None,
            attempt_started_at="2026-11-12T00:01:00Z",
            attempt_finished_at="2026-11-12T00:02:00Z",
        )
        for reviewer_index, reviewer in enumerate(case["reviewer_rubrics"]):
            reviewer.update(
                output_sha256=case["output_sha256"],
                reviewed_at=(
                    "2026-11-12T00:10:00Z" if reviewer_index == 0
                    else "2026-11-12T00:11:00Z"
                ),
                evidence_note_sha256="e" * 64,
            )
        case["final_rubric"].update(
            output_sha256=case["output_sha256"],
            adjudicated_at="2026-11-12T00:12:00Z",
        )
    by_cell = {
        f"{workflow}/{language}": {"total": 10, "accepted": 10}
        for workflow, language in sorted(day10.CELLS)
    }
    artifacts["day9_first_run"].update(
        source_revision=REV,
        rollout_manifest_sha256=HASH,
        manifest_sha256=holdout["manifest_sha256"],
        candidate_outputs_sha256="e" * 64,
        time_limit_seconds=60,
        case_run_receipts=[
            {
                "case_id": case["id"], "release_id": RELEASE, "source_revision": REV,
                "rollout_manifest_sha256": HASH,
                "manifest_sha256": holdout["manifest_sha256"],
                "reviewed_skills_sha256": day10.canonical_sha256(artifacts["api"]["reviewed_skills"]),
                "provider_id": "deepseek", "model_id": "model-r", "prompt_registry_sha256": "3" * 64,
                "tool_registry_sha256": "4" * 64, "context_budget_bytes": 12288, "time_limit_seconds": 60,
                **{field: case[field] for field in day10.ATTEMPT_FIELDS},
            }
            for case in holdout["cases"]
        ],
        scores={
            "total": 40,
            "accepted": 40,
            "by_cell": by_cell,
            "cases": deepcopy(holdout["cases"]),
        },
    )


@pytest.mark.parametrize(("field", "other"), [
    ("source_revision", "c" * 40),
    ("rollout_manifest_sha256", "d" * 64),
    ("manifest_sha256", "d" * 64),
])
def test_day10_rejects_first_run_bound_to_another_release_identity(monkeypatch, field, other):
    rollout, artifacts = evidence()
    _bind_first_run_to_heldout_outcomes(artifacts)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    artifacts["day9_first_run"][field] = other
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("field", ["first_run", "holdout"])
def test_day10_rejects_unverifiable_first_run_manifest_digest(monkeypatch, field):
    rollout, artifacts = evidence()
    _bind_first_run_to_heldout_outcomes(artifacts)
    if field == "first_run":
        artifacts["day9_first_run"].pop("manifest_sha256")
    else:
        artifacts["holdout"].pop("manifest_sha256")
    result = decision(monkeypatch, rollout, artifacts)
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize(("section", "field", "other"), [
    ("aggregate", "accepted", 39),
    ("aggregate", "total", 39),
    ("cell", "accepted", 9),
    ("cell", "total", 9),
    ("case", "accepted", False),
    ("case", "security_passed", False),
    ("case", "source_supported", False),
    ("case", "deterministic_pass", False),
    ("case", "id", "unrelated-case-id"),
    ("case", "reviewer_scores", [0, 0]),
    ("case", "reviewer_rubrics", []),
    ("case", "output_sha256", "0" * 64),
    ("case", "run_id", "other-run"),
    ("case", "attempt_status", "timed_out"),
])
def test_day10_rejects_disconnected_day9_scores_even_if_holdout_passes(
    monkeypatch, section, field, other
):
    rollout, artifacts = evidence()
    _bind_first_run_to_heldout_outcomes(artifacts)
    scores = artifacts["day9_first_run"]["scores"]
    if section == "aggregate":
        scores[field] = other
    elif section == "cell":
        scores["by_cell"]["research_brief/bn"][field] = other
    else:
        scores["cases"][0][field] = other
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "other_reviewer", "source_swap"])
def test_day10_rejects_incomplete_or_rebound_first_run_case_set(monkeypatch, mutation):
    rollout, artifacts = evidence()
    _bind_first_run_to_heldout_outcomes(artifacts)
    rows = artifacts["day9_first_run"]["scores"]["cases"]
    if mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows[0] = deepcopy(rows[1])
    elif mutation == "other_reviewer":
        rows[0]["reviewer_rubrics"][0]["reviewer_id"] = "unmatched-reviewer"
    else:
        artifacts["holdout"]["cases"][0]["id"] = "replaced-heldout-case"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]

@pytest.mark.parametrize(("target", "field", "value"), [
    ("first_run", "candidate_outputs_sha256", None),
    ("receipt", "source_revision", "c" * 40),
    ("receipt", "case_id", ["unhashable-case"]),
    ("receipt", "manifest_sha256", "d" * 64),
    ("receipt", "run_id", "other-run"),
    ("receipt", "output_sha256", "0" * 64),
    ("receipt", "output_present", False),
    ("receipt", "attempt_status", "timed_out"),
    ("receipt", "evidence_kind", "failure_record"),
    ("holdout", "output_sha256", "0" * 64),
    ("holdout", "run_id", "other-run"),
    ("holdout", "output_present", "true"),
    ("holdout", "attempt_status", "timed_out"),
])
def test_day10_rejects_unmatched_first_attempt_lineage(monkeypatch, target, field, value):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    if target == "first_run":
        artifacts["day9_first_run"][field] = value
    elif target == "receipt":
        artifacts["day9_first_run"]["case_run_receipts"][0][field] = value
    else:
        artifacts["holdout"]["cases"][0][field] = value
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"] or (
        target == "holdout" and "independent_day9_holdout_36_of_40" in result["blockers"]
    )


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "replay_other_case"])
def test_day10_rejects_missing_or_reused_first_attempt_receipts(monkeypatch, mutation):
    rollout, artifacts = evidence()
    receipts = artifacts["day9_first_run"]["case_run_receipts"]
    if mutation == "missing":
        receipts.pop()
    elif mutation == "duplicate":
        receipts[1]["case_id"] = receipts[0]["case_id"]
    else:
        receipts[1]["run_id"] = receipts[0]["run_id"]
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("field,value", [
    ("provider_id", "gemma"), ("model_id", "other-model"),
    ("prompt_registry_sha256", "f" * 64), ("tool_registry_sha256", "f" * 64),
    ("context_budget_bytes", 1), ("time_limit_seconds", 61),
    ("time_limit_seconds", True), ("time_limit_seconds", None),
])
def test_day10_each_original_attempt_must_match_frozen_runtime_and_budget(monkeypatch, field, value):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    artifacts["day9_first_run"]["case_run_receipts"][0][field] = value
    result = decision(monkeypatch, rollout, artifacts)
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("limit", [None, True, 0, 3601])
def test_day10_requires_original_frozen_time_limit(monkeypatch, limit):
    rollout, artifacts = evidence()
    artifacts["day9_first_run"]["time_limit_seconds"] = limit
    assert "preserved_day9_first_run" in decision(monkeypatch, rollout, artifacts)["blockers"]


@pytest.mark.parametrize("finish,qualifies", [
    ("2026-11-12T00:02:00Z", True), ("2026-11-12T06:02:00+06:00", True),
    ("2026-11-12T00:02:00.000001Z", False),
])
def test_day10_rechecks_successful_original_elapsed_duration(monkeypatch, finish, qualifies):
    rollout, artifacts = evidence()
    first = artifacts["day9_first_run"]
    for row in (first["case_run_receipts"][0], first["scores"]["cases"][0], artifacts["holdout"]["cases"][0]):
        row["attempt_finished_at"] = finish
    first["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert day10.first_run_matches_holdout(first, artifacts["holdout"], RELEASE, REV, HASH) is qualifies
    result = decision(monkeypatch, rollout, artifacts)
    assert ("preserved_day9_first_run" not in result["blockers"]) is qualifies


@pytest.mark.parametrize("status", ["failed", "timed_out"])
@pytest.mark.parametrize("finish", ["2026-11-12T00:02:00Z", "2026-11-12T00:02:01Z"])
def test_day10_preserves_a_rejected_first_attempt_in_denominator(monkeypatch, status, finish):
    rollout, artifacts = evidence()
    holdout_case = artifacts["holdout"]["cases"][0]
    score_case = artifacts["day9_first_run"]["scores"]["cases"][0]
    receipt = artifacts["day9_first_run"]["case_run_receipts"][0]
    for row in (holdout_case, score_case, receipt):
        row.update(
            attempt_status=status, evidence_kind="failure_record", output_present=False,
            failure_code="provider_timeout", failure_trace_sha256="9" * 64,
            attempt_finished_at=finish,
        )
    for row in (holdout_case, score_case):
        row["accepted"] = False
        row["deterministic_pass"] = False
    receipt.update(
        attempt_started_at="2026-11-12T00:01:00Z",
        attempt_finished_at=finish,
    )
    scores = artifacts["day9_first_run"]["scores"]
    scores["accepted"] = 39
    scores["by_cell"][holdout_case["workflow"] + "/" + holdout_case["language"]]["accepted"] = 9
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["scorecard"]["heldout_human_accepted"] == 39
    # Both original receipts must continue to report the actual failed first run.
    holdout_case["accepted"] = True
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "SOURCE_ONLY"


@pytest.mark.parametrize("mutation", [
    "missing_final", "bad_final_score", "unsupported_final", "missing_third",
    "reviewer_alias_third", "invalid_evidence_digest", "missing_reviewer_source",
    "unsupported_reviewer",
])
def test_day10_rejects_missing_or_forged_adjudication_lineage(
    monkeypatch, mutation
):
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    if mutation == "missing_final":
        del case["final_rubric"]
    elif mutation == "bad_final_score":
        case["final_rubric"]["scores"][day10.RUBRIC[0]] = 0
    elif mutation == "unsupported_final":
        case["final_rubric"]["source_supported"] = False
    elif mutation == "missing_third":
        case["final_rubric"]["adjudicator_id"] = None
    elif mutation == "reviewer_alias_third":
        case["final_rubric"]["adjudicator_id"] = "human-D1"
    elif mutation == "invalid_evidence_digest":
        case["final_rubric"]["evidence_note_sha256"] = "bad"
    elif mutation == "missing_reviewer_source":
        del case["reviewer_rubrics"][0]["source_supported"]
    else:
        case["reviewer_rubrics"][0]["source_supported"] = False
    artifacts["day9_first_run"]["scores"]["cases"][0] = deepcopy(case)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


def test_day10_rejects_adjudication_mismatch_between_first_run_and_holdout(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["holdout"]["cases"][0]["final_rubric"]["evidence_note_sha256"] = "b" * 64
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


def test_day10_accepts_genuinely_unanimous_votes_without_fake_third_adjudicator(monkeypatch):
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    case["reviewer_rubrics"][1]["scores"] = deepcopy(case["reviewer_rubrics"][0]["scores"])
    case["reviewer_scores"] = [7, 7]
    case["final_rubric"] = {
        "scores": deepcopy(case["reviewer_rubrics"][0]["scores"]),
        "source_supported": True,
        "adjudicator_id": None,
        "evidence_note_sha256": None,
        "output_sha256": case["output_sha256"],
        "adjudicated_at": None,
    }
    artifacts["day9_first_run"]["scores"]["cases"][0] = deepcopy(case)
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


@pytest.mark.parametrize(("section", "field", "forged"), [
    ("reviewer", "output_sha256", "0" * 64),
    ("reviewer", "reviewed_at", "not-a-timestamp"),
    ("reviewer", "evidence_note_sha256", "not-a-sha"),
    ("adjudicator", "output_sha256", "0" * 64),
    ("adjudicator", "adjudicated_at", "2026-11-12T00:00:00Z"),
])
def test_day10_rejects_unbound_or_backdated_blind_review_receipts(
    monkeypatch, section, field, forged
):
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    target = (case["reviewer_rubrics"][0] if section == "reviewer"
              else case["final_rubric"])
    target[field] = forged
    artifacts["day9_first_run"]["scores"]["cases"][0] = deepcopy(case)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


def test_day10_rejects_review_later_than_adjudication_even_if_all_rubrics_pass(monkeypatch):
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    case["reviewer_rubrics"][1]["reviewed_at"] = "2026-11-12T00:13:00Z"
    case["final_rubric"]["adjudicated_at"] = "2026-11-12T00:12:00Z"
    artifacts["day9_first_run"]["scores"]["cases"][0] = deepcopy(case)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


@pytest.mark.parametrize("field", ["attempt_started_at", "attempt_finished_at"])
def test_day10_rejects_first_attempt_without_success_timestamps(monkeypatch, field):
    rollout, artifacts = evidence()
    first_case = artifacts["holdout"]["cases"][0]
    for row in (
        first_case, artifacts["day9_first_run"]["scores"]["cases"][0],
        artifacts["day9_first_run"]["case_run_receipts"][0],
    ):
        row.pop(field, None)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


def test_day10_rejects_pre_output_blind_review_even_when_adjudication_is_later(monkeypatch):
    rollout, artifacts = evidence()
    case = artifacts["holdout"]["cases"][0]
    case["reviewer_rubrics"][0]["reviewed_at"] = "2026-11-12T00:01:00Z"
    artifacts["day9_first_run"]["scores"]["cases"][0] = deepcopy(case)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


def test_day10_rejects_rewritten_attempt_finish_even_if_both_scores_match(monkeypatch):
    rollout, artifacts = evidence()
    for row in (
        artifacts["holdout"]["cases"][0],
        artifacts["day9_first_run"]["scores"]["cases"][0],
        artifacts["day9_first_run"]["case_run_receipts"][0],
    ):
        row["attempt_finished_at"] = "2026-11-12T00:20:00Z"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


@pytest.mark.parametrize(("mutation", "why"), [
    (lambda evidence: evidence["recovery"].update(manifest_sha256="0" * 64),
     "foreign-manifest"),
    (lambda evidence: evidence["recovery"]["scenarios"][-1].update(
        observed_at=NOW, verified_at=STARTED
    ), "verified-before-observed"),
    (lambda evidence: evidence["recovery"]["scenarios"][-1].update(
        evidence_ref="https://example.test/unbound-recovery"
    ), "reference-not-trace-digest"),
    (lambda evidence: evidence["recovery"]["scenarios"][-1].update(
        id="unrelated-successful-recovery"
    ), "scenario-id-not-canonical"),
])
def test_day10_recovery_cannot_relabel_unbound_or_unordered_receipts(
    monkeypatch, mutation, why
):
    rollout, artifacts = evidence()
    mutation(artifacts)
    # Test the receipt validator independently of the original-report equality
    # check, so each mutation exercises the actual Day 9 evidence contract.
    assert not day10.recovery_ok(
        artifacts["recovery"], RELEASE, REV, HASH,
        manifest_sha256=artifacts["day9_first_run"]["manifest_sha256"],
    ), why
    # Even when all 20 rows claim success, Day 10 must independently verify
    # the receipt contract that Day 9 actually emits.
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY", why
    assert "twenty_operated_recovery_scenarios" in result["blockers"]


def test_day10_rejects_recovery_without_original_first_run_handoff(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["day9_first_run"].pop("day10_recovery", None)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]


def test_day10_rejects_modified_recovery_after_original_first_run(monkeypatch):
    rollout, artifacts = evidence()
    # A separate recovery artifact cannot be replaced after Day 9 scoring,
    # even when the replacement has the same status, source and trace digest.
    row = artifacts["recovery"]["scenarios"][0]
    row["boundaries"]["postgres"]["instance"] = "different-postgres-instance"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]


def test_day10_recovery_shape_rejects_noncustodial_operator_reference():
    _, artifacts = evidence()
    row = artifacts["recovery"]["scenarios"][0]
    row["evidence_ref"] = "https://example.test/unbound-recovery"
    assert not day10.recovery_ok(
        artifacts["recovery"], RELEASE, REV, HASH,
        manifest_sha256=artifacts["day9_first_run"]["manifest_sha256"],
    )


@pytest.mark.parametrize("old_observation", [
    "2026-11-11T23:59:59Z",
    "2026-11-12T05:59:59+06:00",  # same pre-freeze instant, different zone
])
def test_day10_rejects_recovery_operated_before_frozen_candidate_run(
    monkeypatch, old_observation
):
    rollout, artifacts = evidence()
    artifacts["recovery"]["scenarios"][0]["observed_at"] = old_observation
    # This intentionally updates BOTH copies to defeat the earlier
    # first-run JSON-equality check and test the missing chronology gate.
    artifacts["day9_first_run"]["day10_recovery"] = deepcopy(artifacts["recovery"])
    assert day10.recovery_ok(
        artifacts["recovery"], RELEASE, REV, HASH,
        manifest_sha256=artifacts["day9_first_run"]["manifest_sha256"],
    )
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]
    assert result["scorecard"]["recovery_passed"] is None


@pytest.mark.parametrize("mutation", ["missing_original", "modified_export"])
def test_day10_requires_original_day9_holdout_export_custody(mutation, monkeypatch):
    rollout, artifacts = evidence()
    # A well-formed copied holdout is NOT independent custody provenance.
    assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    if mutation == "missing_original":
        artifacts["day9_first_run"].pop("day10_holdout")
    else:
        # Both scored case arrays remain unchanged and pass. Only the separate
        # custody digest has been relabeled after the first report was written.
        artifacts["holdout"]["custody_receipt"]["evidence_ref"] = "sha256:" + "a" * 64
        assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("retroactive_at", [
    "2026-11-12T00:00:00Z",       # same instant as frozen run start
    "2026-11-12T00:01:00Z",       # later than freeze
    "2026-11-12T06:01:00+06:00",  # same later instant via local offset
])
def test_day10_rejects_retrospective_custody_even_if_both_exports_match(
    monkeypatch, retroactive_at
):
    rollout, artifacts = evidence()
    artifacts["holdout"]["custody_receipt"]["verified_at"] = retroactive_at
    # Matching the editable Day 9 and Day 10 copies must not bypass the
    # independent requirement: custody verified strictly before freeze.
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize(("role", "mutation"), [
    ("custodian_id", "DEVELOPER-A"),
    ("custodian_id", "ｄｅｖｅｌｏｐｅｒ－Ａ"),
    ("custodian_id", " independent-D "),
    ("developer_id", ""),
    ("corpus_author_id", None),
])
def test_day10_refuses_aliased_or_invalid_custody_role_even_if_copies_match(
    monkeypatch, role, mutation
):
    rollout, artifacts = evidence()
    assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    artifacts["holdout"]["custody_receipt"][role] = mutation
    # Equal copies alone are not proof that D differs from the developer
    # or source author. This must fail the independent release holdout gate.
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert not day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


def test_day10_refuses_unexported_custody_role_even_if_40_scores_match(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["holdout"]["custody_receipt"].pop("developer_id")
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert not day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


@pytest.mark.parametrize(("field", "value"), [
    ("result_kind", "regression_validation"),
    ("result_kind", None),
    ("schema_version", 1),
    ("custody_receipt_sha256", "b" * 64),
    ("custody_receipt_sha256", None),
    ("custody_frozen_inputs_sha256", "b" * 64),
    ("custody_frozen_answers_sha256", "b" * 64),
    ("custody_rubric_sha256", "b" * 64),
    ("custody_access_log_sha256", None),
    ("custody_exposure_history_sha256", None),
])
def test_day10_rejects_undocumented_or_rebound_original_custody_digest(
    monkeypatch, field, value
):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    # Neither the complete holdout export nor any first-attempt case changes.
    # Only the alleged original Day 9 report's custody/identity lineage differs.
    if value is None:
        artifacts["day9_first_run"].pop(field)
    else:
        artifacts["day9_first_run"][field] = value
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]
    assert result["scorecard"]["heldout_human_accepted"] == 40


@pytest.mark.parametrize("replacement", [
    "https://evidence.example.test/substituted-custody",
    "sha256:" + "a" * 64,
])
def test_day10_rejects_relabelled_custody_ref_even_if_both_holdout_copies_match(
    monkeypatch, replacement
):
    rollout, artifacts = evidence()
    artifacts["holdout"]["custody_receipt"]["evidence_ref"] = replacement
    # An adversary who can change the exported copy AND the embedded one
    # cannot rewrite Day 9's independent first-run custody SHA without a
    # separately observable inconsistency.
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda a: a["approval"].pop("founder_decision"), id="missing-founder-signoff"),
    pytest.param(lambda a: a["approval"].pop("owner_c_decision"), id="missing-owner-signoff"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].update(
        evidence_ref=a["approval"]["founder_decision"]["evidence_ref"]), id="one-shared-signature"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        status="failed"), id="founder-rejected"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].pop(
        "verified_at"), id="owner-undated"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        verified_at="2026-11-12T00:00:00Z"), id="founder-before-final-ci"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        source_revision="c" * 40), id="founder-wrong-release-sha"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].update(
        rollout_manifest_sha256="c" * 64), id="owner-wrong-rollout"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        max_users=6), id="founder-approved-different-cap"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].update(
        max_users=True), id="owner-approved-boolean-cap"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].update(
        rollback_owner="other-operator"), id="owner-approved-different-rollback"),
    pytest.param(lambda a: a["approval"].update(
        rollback_owner="other-operator"), id="approval-rollback-owner-drift"),
    pytest.param(lambda a: a["rollback"].update(
        rollback_owner="other-operator"), id="operated-rollback-owner-drift"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        signer_id="C-signoff"), id="founder-signature-claimed-by-owner"),
    pytest.param(lambda a: a["approval"]["owner_c_decision"].update(
        decision="rejected"), id="owner-rejected"),
    pytest.param(lambda a: a["approval"]["founder_decision"].update(
        evidence_ref="https://evidence.example.test/one-shared-email"), id="unbound-founder-reference"),
    pytest.param(lambda a: a["approval"].update(
        status="rejected"), id="top-level-approval-revoked"),
    pytest.param(lambda a: a["approval"].pop(
        "verified_at"), id="summary-undated"),
])
def test_day10_requires_distinct_dated_release_bound_owner_and_founder_signoffs(
    monkeypatch, mutation
):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    mutation(artifacts)
    result = decision(monkeypatch, rollout, artifacts)
    # Even with ALL technically operated evidence in the fixture passing, the
    # release is not READY when either authentic signoff cannot be verified.
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
    assert result["pilot_activated"] is False


def test_day10_approvals_require_postqualification_dates_across_timezones(monkeypatch):
    rollout, artifacts = evidence()
    # Same instant as pre-qualification evidence, but with a +06:00 display.
    artifacts["approval"]["owner_c_decision"]["verified_at"] = "2026-11-12T06:01:00+06:00"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


def test_day10_cli_uses_exact_rollout_bytes_for_decision_digest(tmp_path, monkeypatch):
    """A second pathname read must not replace the verified rollout digest."""
    raw = b'{"release_id":"frozen-release"}'
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_bytes(raw)
    original_read_bytes = Path.read_bytes
    captured = {}

    def substituted_second_read(path):
        return b'{"release_id":"other-release"}' if path == rollout_path else original_read_bytes(path)

    def capture_decision(rollout, rollout_hash, *, revision, artifacts):
        captured.update(rollout=rollout, digest=rollout_hash)
        return {"decision": "SOURCE_ONLY", "scorecard": {}, "pilot_activated": False}

    monkeypatch.setattr(Path, "read_bytes", substituted_second_read)
    monkeypatch.setattr(day10, "decide", capture_decision)
    assert day10.main(["--rollout", str(rollout_path), "--source-revision", REV]) == 1
    assert captured["rollout"] == {"release_id": "frozen-release"}
    assert captured["digest"] == hashlib.sha256(raw).hexdigest()


def test_day10_cli_scores_exact_first_run_artifact_bytes(tmp_path, monkeypatch, capsys):
    """The decision must report the SHA of the same Day 9 JSON it actually used."""
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text('{"release_id":"synthetic"}', encoding="utf-8")
    first_path = tmp_path / "first-run.json"
    original = b'{"run_id":"frozen-first-attempt"}'
    first_path.write_bytes(original)
    original_read_bytes = Path.read_bytes

    def substituted_second_read(path):
        return b'{"run_id":"different-attempt"}' if path == first_path else original_read_bytes(path)

    def capture_decision(rollout, rollout_hash, *, revision, artifacts):
        assert artifacts["day9_first_run"] == {"run_id": "frozen-first-attempt"}
        return {"decision": "SOURCE_ONLY", "scorecard": {}, "pilot_activated": False}

    monkeypatch.setattr(Path, "read_bytes", substituted_second_read)
    monkeypatch.setattr(day10, "decide", capture_decision)
    assert day10.main(["--rollout", str(rollout_path), "--source-revision", REV,
                       "--day9-first-run", str(first_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["scorecard"]["day9_first_run_artifact_sha256"] == hashlib.sha256(original).hexdigest()


def test_day10_cli_never_replaces_existing_decision(tmp_path, monkeypatch):
    """First-run decisions are append-by-new-path, never an in-place rewrite."""
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text('{"release_id":"synthetic"}', encoding="utf-8")
    output_path = tmp_path / "original-decision.json"
    original = b'{"decision":"NO-GO","first_run":true}\n'
    output_path.write_bytes(original)
    monkeypatch.setattr(
        day10, "decide",
        lambda *args, **kwargs: {"decision": "SOURCE_ONLY", "pilot_activated": False},
    )
    assert day10.main(["--rollout", str(rollout_path), "--source-revision", REV,
                       "--output", str(output_path)]) == 2
    assert output_path.read_bytes() == original


@pytest.mark.skipif(os.name != "posix", reason="POSIX private-file mode")
def test_day10_cli_writes_new_decision_private_and_exclusive(tmp_path, monkeypatch):
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text('{"release_id":"synthetic"}', encoding="utf-8")
    output_path = tmp_path / "first-decision.json"
    monkeypatch.setattr(
        day10, "decide",
        lambda *args, **kwargs: {"decision": "SOURCE_ONLY", "pilot_activated": False},
    )
    assert day10.main(["--rollout", str(rollout_path), "--source-revision", REV,
                       "--output", str(output_path)]) == 1
    assert json.loads(output_path.read_text(encoding="utf-8"))["decision"] == "SOURCE_ONLY"
    assert output_path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("case", [
    "valid", "zero", "timezone", "missing_scope", "wrong_scope", "rollout_scope_drift",
    "missing_spend", "boolean_spend", "negative_spend", "receipt_spend_drift",
    "receipt_scope_drift", "missing_expiry", "expired", "naive", "receipt_expiry_drift",
])
def test_day10_two_signers_bind_budget_scope_and_expiry(monkeypatch, case):
    rollout, artifacts = evidence()
    approval = artifacts["approval"]
    expires = datetime.fromisoformat(approval["expires_at"])
    if case == "zero":
        for row in (approval, approval["founder_decision"], approval["owner_c_decision"]):
            row["max_spend_microusd"] = 0
    elif case == "timezone":
        approval["owner_c_decision"]["expires_at"] = expires.astimezone(
            timezone(timedelta(hours=6))
        ).isoformat()
    elif case == "missing_scope":
        approval.pop("scope_sha256")
    elif case == "wrong_scope":
        approval["scope_sha256"] = "e" * 64
    elif case == "rollout_scope_drift":
        rollout["cohort"]["reference"] = "different-private-cohort"
    elif case == "missing_spend":
        approval.pop("max_spend_microusd")
    elif case == "boolean_spend":
        approval["max_spend_microusd"] = True
    elif case == "negative_spend":
        approval["max_spend_microusd"] = -1
    elif case == "receipt_spend_drift":
        approval["owner_c_decision"]["max_spend_microusd"] += 1
    elif case == "receipt_scope_drift":
        approval["founder_decision"]["scope_sha256"] = "e" * 64
    elif case == "missing_expiry":
        approval.pop("expires_at")
    elif case == "expired":
        for row in (approval, approval["founder_decision"], approval["owner_c_decision"]):
            row["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    elif case == "naive":
        approval["expires_at"] = expires.replace(tzinfo=None).isoformat()
    elif case == "receipt_expiry_drift":
        approval["owner_c_decision"]["expires_at"] = (expires + timedelta(seconds=1)).isoformat()

    result = decision(monkeypatch, rollout, artifacts)
    assert result["pilot_activated"] is False
    if case in {"valid", "zero", "timezone"}:
        assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
        assert result["pilot_authorization_claim"] == {
            "scope_sha256": approval["scope_sha256"],
            "max_spend_microusd": approval["max_spend_microusd"],
            "expires_at": approval["expires_at"],
        }
    else:
        assert result["decision"] == "STAGING_ONLY"
        assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
        assert result["pilot_authorization_claim"] is None


@pytest.mark.parametrize("case", [
    "valid", "api_build", "worker_build", "schema", "model", "missing_final",
    "registry", "budget", "missing_first", "early", "future", "wrong_release",
    "wrong_provider", "flags", "forged_digest", "unbound_reference",
])
def test_day10_final_runtime_readbacks_bind_original_candidate(monkeypatch, case):
    rollout, artifacts = evidence()
    first = artifacts["day9_first_run"]
    final = artifacts["final_runtime_readbacks"]
    if case == "api_build":
        artifacts["api"]["build_digest"] = "sha256:" + "9" * 64
    elif case == "worker_build":
        artifacts["worker"]["build_digest"] = "sha256:" + "9" * 64
    elif case == "schema":
        artifacts["schema"].update(migration_revision="0071", api_revision="0071", worker_revision="0071")
    elif case == "model":
        for key in ("model", "quality", "golden"):
            artifacts[key]["provider_model"] = "other-model"
    elif case == "missing_final":
        artifacts.pop("final_runtime_readbacks")
    elif case == "registry":
        final["readbacks"]["api"]["prompt_registry_sha256"] = "9" * 64
    elif case == "budget":
        final["readbacks"]["worker"]["context_budget_bytes"] = 123
    elif case == "missing_first":
        first.pop("candidate_readbacks")
    elif case == "early":
        final["verified_at"] = STARTED
    elif case == "future":
        final["verified_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    elif case == "wrong_release":
        final["release_id"] = "other-release"
    elif case == "wrong_provider":
        first["candidate_identity"]["provider_id"] = "other-provider"
        for role in ("api", "worker"):
            row = first["candidate_readbacks"][role]
            row["provider_id"] = "other-provider"
            row["readback_sha256"] = hashlib.sha256(json.dumps(
                {k: v for k, v in row.items() if k != "readback_sha256"},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")).hexdigest()
            first["candidate_identity"][f"{role}_readback_sha256"] = row["readback_sha256"]
        final["readbacks"] = deepcopy(first["candidate_readbacks"])
    elif case == "flags":
        for caps in (rollout["capabilities"], artifacts["api"]["capabilities"], artifacts["worker"]["capabilities"]):
            caps["memory"] = True
    elif case == "forged_digest":
        final["readbacks"]["api"]["readback_sha256"] = "9" * 64
    elif case == "unbound_reference":
        final["evidence_ref"] = "https://example.test/unbound"

    result = decision(monkeypatch, rollout, artifacts)
    if case == "valid":
        assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
        assert result["blockers"] == []
    else:
        assert result["decision"] == "SOURCE_ONLY"
        assert "final_runtime_matches_frozen_day9_identity" in result["blockers"]


def test_final_runtime_readback_must_precede_separate_signoffs(monkeypatch):
    rollout, artifacts = evidence()
    earlier = (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()
    # Make CI/golden/rollback earlier so that only the new final readback is later.
    for key in ("ci", "golden", "rollback"):
        artifacts[key]["verified_at"] = earlier
    for key in ("founder_decision", "owner_c_decision"):
        artifacts["approval"][key]["verified_at"] = earlier
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


def test_day10_deep_evidence_produces_immutable_nogo(tmp_path, monkeypatch, capsys):
    rollout_path = tmp_path / "rollout.json"
    output = tmp_path / "first-decision.json"
    rollout_path.write_text('{"nested":' * 10_000 + "null" + "}" * 10_000, encoding="utf-8")

    def forbidden(*args, **kwargs):
        pytest.fail("malformed rollout reached release decision")

    monkeypatch.setattr(day10, "decide", forbidden)
    args = ["--rollout", str(rollout_path), "--source-revision", REV, "--output", str(output)]
    assert day10.main(args) == 1
    original = output.read_bytes()
    receipt = json.loads(original)
    assert receipt["decision"] == "SOURCE_ONLY"
    assert receipt["canonical_decision"] == "NO-GO"
    assert receipt["pilot_activated"] is False
    assert "EvidenceError" in receipt["blockers"][0]
    assert output.stat().st_mode & 0o777 == 0o600
    assert day10.main(args) == 2
    assert output.read_bytes() == original
    assert "nested" not in capsys.readouterr().out


@pytest.mark.parametrize("role,blocker", [
    ("api", "api_runtime_manifest_v2_exact_sha_and_flags"),
    ("worker", "worker_exact_sha_and_deployment_receipt"),
])
@pytest.mark.parametrize("value", [
    None, {}, {"suggestion_model_relevance": True},
    {"suggestion_model_relevance": 0},
    {"suggestion_model_relevance": False, "unknown": False},
])
def test_day10_rejects_unreviewed_canonical_only_authority(monkeypatch, role, blocker, value):
    rollout, artifacts = evidence()
    artifacts[role]["canonical_only_capabilities"] = value
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert blocker in result["blockers"]


def test_day10_final_canonical_only_authority_cannot_drift(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["final_runtime_readbacks"]["readbacks"]["worker"]["canonical_only_capabilities"] = {
        "suggestion_model_relevance": True,
    }
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_runtime_matches_frozen_day9_identity" in result["blockers"]


@pytest.mark.parametrize("field,value", [
    ("operator_evidence_gate", False),
    ("operator_evidence_gate", 1),
    ("operator_evidence_gate", None),
    ("candidate_readback_consistency_pass", False),
    ("repository_checks_reported_pass", False),
    ("custody_claim_submitted", False),
    ("generation_identity_verified", False),
    ("generation_identity_receipt_sha256", "9" * 64),
    ("unresolved_high_severity_failures", ["synthetic critical owner-isolation finding"]),
    ("unresolved_high_severity_failures", {}),
    ("unresolved_high_severity_failures", None),
    ("comparison", {"complete": False}),
    ("comparison", {"complete": 1}),
    ("comparison", {"complete": True}),
    ("comparison", {"complete": True, "gap_reason": "competitor_access_unavailable",
                    "comparison_gap": "No competitor access"}),
    ("comparison", {"gap_reason": "competitor_access_unavailable", "comparison_gap": "  "}),
])
def test_day10_preserves_original_day9_evidence_veto(monkeypatch, field, value):
    rollout, artifacts = evidence()
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    artifacts["day9_first_run"][field] = value
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("field", [
    "operator_evidence_gate", "candidate_readback_consistency_pass",
    "repository_checks_reported_pass", "custody_claim_submitted",
    "generation_identity_verified", "generation_identity_receipt_sha256",
    "unresolved_high_severity_failures", "comparison",
])
def test_day10_missing_original_day9_gate_evidence_fails_closed(monkeypatch, field):
    rollout, artifacts = evidence()
    artifacts["day9_first_run"].pop(field)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]


def test_day10_accepts_completed_comparison_and_no_high_severity_findings(monkeypatch):
    rollout, artifacts = evidence()
    cases = [{"case_id": row["id"], "language": row["language"], "max_output_bytes": 32768}
             for row in artifacts["holdout"]["cases"]]
    first = artifacts["day9_first_run"]
    frozen = {"corpus_sha256": "b" * 64, "source_set_sha256": "c" * 64,
              "time_limit_seconds": 60, "candidate_product_version": "synthetic",
              "release_id": RELEASE, "rollout_manifest_sha256": HASH}
    competitor_start = (datetime.fromisoformat(STARTED) - timedelta(seconds=90)).isoformat()
    competitor = {"product": "synthetic", "product_version": "test", "model": "test",
                  "run_started_at": competitor_start, "source_set_sha256": "c" * 64,
                  "time_limit_seconds": 60, "release_id": RELEASE,
                  "rollout_manifest_sha256": HASH, "manifest_sha256": first["manifest_sha256"]}
    key = b"m" * 32
    candidate_outputs = [
        {"case_id": case["case_id"], "output": {"answer": "candidate-" + case["case_id"]},
         "manifest_sha256": first["manifest_sha256"],
         "attempt_started_at": "2026-11-12T00:01:00Z",
         "attempt_finished_at": "2026-11-12T00:02:00Z"}
        for case in cases
    ]
    competitor_outputs = [
        {"case_id": case["case_id"], "output": {"answer": "competitor-" + case["case_id"]},
         "manifest_sha256": first["manifest_sha256"],
         "attempt_status": "succeeded", "attempt_started_at": competitor_start,
         "attempt_finished_at": (datetime.fromisoformat(competitor_start) + timedelta(seconds=60)).isoformat()}
        for case in cases
    ]
    def output_digest(value):
        return hashlib.sha256(json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
    candidate_hashes = {row["case_id"]: output_digest(row["output"]) for row in candidate_outputs}
    competitor_hashes = {row["case_id"]: output_digest(row["output"]) for row in competitor_outputs}
    candidate_file_sha256, competitor_file_sha256 = "b" * 64, "c" * 64
    packet, packet_receipt = prepare_blind(
        cases, frozen, candidate_outputs, competitor_outputs, blinding_key=key,
        manifest_sha256=first["manifest_sha256"], competitor_identity=competitor,
        candidate_outputs_sha256=candidate_file_sha256,
        competitor_outputs_sha256=competitor_file_sha256,
    )
    if "packet_prepared_at" in packet_receipt:
        packet_receipt["packet_prepared_at"] = STARTED
    packet_sha256 = packet_receipt["packet_sha256"]
    packet_receipt_sha256 = hashlib.sha256((
        json.dumps(packet_receipt, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")).hexdigest()
    packet_by_position = {(row["case_id"], row["position"]): row for row in packet}
    votes = []
    seen = {"bn": 0, "en": 0}
    for case in cases:
        cid, lang = case["case_id"], case["language"]
        index = seen[lang]
        seen[lang] += 1
        choice = "candidate" if index < 15 else "tie" if index < (17 if lang == "bn" else 18) else "competitor"
        for order, sides in position_map(cid, frozen["corpus_sha256"], blinding_key=key).items():
            preference = "tie" if choice == "tie" else "A" if sides[0] == choice else "B"
            prepared = packet_by_position[(cid, order)]
            for reviewer in ("D1", "D2"):
                votes.append({"case_id": cid, "position": order, "reviewer_id": reviewer,
                              "preference": preference, "evidence_note": "Synthetic comparative rationale",
                              "reviewed_at": STOPPED,
                              "rubric": {side: {"scores": dict.fromkeys(RUBRIC, 2),
                                                "source_supported": True} for side in ("A", "B")},
                              "packet_sha256": packet_sha256,
                              "response_a_sha256": prepared["response_a_sha256"],
                              "response_b_sha256": prepared["response_b_sha256"]})
    first["candidate_outputs_sha256"] = candidate_file_sha256
    first.update(source_set_sha256=frozen["source_set_sha256"],
                 time_limit_seconds=frozen["time_limit_seconds"],
                 candidate_product_version=frozen["candidate_product_version"])
    first_score_by_id = {row["id"]: row for row in first["scores"]["cases"]}
    holdout_by_id = {row["id"]: row for row in artifacts["holdout"]["cases"]}
    embedded_holdout_by_id = {row["id"]: row for row in first["day10_holdout"]["cases"]}
    for receipt_row in first["case_run_receipts"]:
        cid = receipt_row["case_id"]
        digest = candidate_hashes[cid]
        receipt_row["output_sha256"] = digest
        for case_row in (first_score_by_id[cid], holdout_by_id[cid], embedded_holdout_by_id[cid]):
            case_row["output_sha256"] = digest
            for review in case_row["reviewer_rubrics"]:
                review["output_sha256"] = digest
            case_row["final_rubric"]["output_sha256"] = digest
    first["comparison"] = compare(
        cases, frozen, competitor, votes, blinding_key=key,
        manifest_sha256=first["manifest_sha256"], packet_receipt=packet_receipt,
        packet_receipt_sha256=packet_receipt_sha256,
        candidate_output_hashes=candidate_hashes, competitor_output_hashes=competitor_hashes,
        candidate_outputs_sha256=candidate_file_sha256,
        competitor_outputs_sha256=competitor_file_sha256,
    )
    assert (first["comparison"]["wins"], first["comparison"]["ties"], first["comparison"]["losses"]) == (30, 5, 5)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["blockers"] == []
    original_comparison = deepcopy(first["comparison"])
    # Day 10 rejects a comparator vote timestamp that precedes or equals packet creation.
    backdated_review = deepcopy(original_comparison)
    backdated_review["case_results"][0]["judgments"][0]["reviewed_at"] = backdated_review["packet_prepared_at"]
    first["comparison"] = backdated_review
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_comparison

    # Even a coherently rehashed receipt cannot place packet creation before
    # any original candidate attempt has finished.
    altered_receipt = deepcopy(packet_receipt)
    latest_candidate_finish = max(row["attempt_finished_at"] for row in first["case_run_receipts"])
    altered_receipt["packet_prepared_at"] = latest_candidate_finish
    before_candidate_completion = deepcopy(original_comparison)
    before_candidate_completion["packet_prepared_at"] = latest_candidate_finish
    before_candidate_completion["packet_receipt_sha256"] = hashlib.sha256(
        json.dumps(altered_receipt, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
        + bytes((10,))
    ).hexdigest()
    first["comparison"] = before_candidate_completion
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_comparison

    # The release verifier must independently exclude developer and corpus-author
    # identities from comparator votes, not just from candidate-quality scoring.
    conflicted_reviewers = deepcopy(original_comparison)
    for case in conflicted_reviewers["case_results"]:
        for vote in case["judgments"]:
            if vote["reviewer_id"] == "d1":
                vote["reviewer_id"] = "developer-a"
    first["comparison"] = conflicted_reviewers
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_comparison

    # The same independent role exclusion applies to a third comparative adjudicator.
    contested_votes = deepcopy(votes)
    contested = contested_votes[0]
    contested["preference"] = "B" if contested["preference"] == "A" else "A"
    adjudication = {
        "case_id": contested["case_id"], "adjudicator_id": "D3",
        "position": contested["position"], "preference": "tie",
        "evidence_note": "Independent synthetic adjudication",
        "rubric": {side: {"scores": dict.fromkeys(RUBRIC, 2), "source_supported": True}
                   for side in ("A", "B")},
        "packet_sha256": contested["packet_sha256"],
        "response_a_sha256": contested["response_a_sha256"],
        "response_b_sha256": contested["response_b_sha256"],
        "adjudicated_at": RESTORED,
    }
    first["comparison"] = compare(
        cases, frozen, competitor, contested_votes, [adjudication], blinding_key=key,
        manifest_sha256=first["manifest_sha256"], packet_receipt=packet_receipt,
        packet_receipt_sha256=packet_receipt_sha256,
        candidate_output_hashes=candidate_hashes, competitor_output_hashes=competitor_hashes,
        candidate_outputs_sha256=candidate_file_sha256,
        competitor_outputs_sha256=competitor_file_sha256,
    )
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    original_contested_comparison = deepcopy(first["comparison"])
    # Both an original blinded vote and a contested-case resolution must
    # exist when the immutable first-run report is generated.
    late_review = deepcopy(original_comparison)
    late_review["case_results"][0]["judgments"][0]["reviewed_at"] = NOW
    late_adjudication = deepcopy(original_contested_comparison)
    late_adjudication["case_results"][0]["adjudication"]["adjudicated_at"] = NOW
    late_results = []
    for late in (late_review, late_adjudication):
        first["comparison"] = late
        late_results.append(decision(monkeypatch, rollout, artifacts)["blockers"])
    first["comparison"] = original_contested_comparison
    assert all("day9_original_evidence_gate" in blockers for blockers in late_results), late_results

    early_adjudication = deepcopy(original_contested_comparison)
    early_adjudication["case_results"][0]["adjudication"]["adjudicated_at"] = max(
        vote["reviewed_at"] for vote in early_adjudication["case_results"][0]["judgments"]
    )
    first["comparison"] = early_adjudication
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_contested_comparison
    conflicted_adjudicator = deepcopy(first["comparison"])
    conflicted_adjudicator["case_results"][0]["adjudication"]["adjudicator_id"] = "corpus-author-b"
    first["comparison"] = conflicted_adjudicator
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_comparison

    for field, replacement in (
        ("packet_receipt_sha256", "0" * 64),
        ("competitor_identity_sha256", "0" * 64),
        ("competitor_identity", {"model": "different model"}),
    ):
        first["comparison"] = {**original_comparison, field: replacement}
        result = decision(monkeypatch, rollout, artifacts)
        assert result["decision"] == "SOURCE_ONLY"
        assert "day9_original_evidence_gate" in result["blockers"]
    # Even a consistently rehashed competitor receipt cannot substitute the
    # first-run manifest's source set, time limit, release or rollout identity.
    for field, replacement in (
        ("source_set_sha256", "9" * 64), ("time_limit_seconds", 61),
        ("release_id", "different-release"), ("rollout_manifest_sha256", "8" * 64),
    ):
        altered = deepcopy(original_comparison)
        altered_identity = altered["competitor_identity"]
        altered_identity[field] = replacement
        if field in ("source_set_sha256", "time_limit_seconds"):
            altered[field] = replacement
        altered["competitor_identity_sha256"] = output_digest(altered_identity)
        altered_receipt = deepcopy(packet_receipt)
        altered_receipt["competitor_identity"] = altered_identity
        altered_receipt["competitor_identity_sha256"] = altered["competitor_identity_sha256"]
        altered["packet_receipt_sha256"] = hashlib.sha256((
            json.dumps(altered_receipt, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")).hexdigest()
        first["comparison"] = altered
        result = decision(monkeypatch, rollout, artifacts)
        assert result["decision"] == "SOURCE_ONLY"
        assert "day9_original_evidence_gate" in result["blockers"]
    first["comparison"] = original_comparison
    # The immutable first-run comparison may not omit or inflate uncertainty.
    comparison = artifacts["day9_first_run"]["comparison"]
    uncertainty = comparison.pop("uncertainty")
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    comparison["uncertainty"] = uncertainty
    # A count-consistent report still fails without the original comparative votes.
    rows = comparison.pop("case_results")
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    comparison["case_results"] = rows
    original_id = rows[0]["case_id"]
    rows[0]["case_id"] = "substituted-case"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    rows[0]["case_id"] = original_id
    comparison["manifest_sha256"] = "0" * 64
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    comparison["manifest_sha256"] = first["manifest_sha256"]
    original_comparison_hash = comparison["case_results"][0]["candidate_output_sha256"]
    comparison["case_results"][0]["candidate_output_sha256"] = "0" * 64
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    comparison["case_results"][0]["candidate_output_sha256"] = original_comparison_hash
    uncertainty["overall"]["lower_bps"] = 7500
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day9_original_evidence_gate" in result["blockers"]
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("role", ["developer_id", "corpus_author_id"])
@pytest.mark.parametrize("alias", ["human-D1", "HUMAN-D2", "ｈｕｍａｎ－Ｄ１", "human-d3", "HUMAN-D３"])
def test_day10_holdout_excludes_developer_and_corpus_author_from_review_roles(
    monkeypatch, role, alias,
):
    rollout, artifacts = evidence()
    holdout = artifacts["holdout"]
    assert day10.holdout_ok(holdout, RELEASE, REV, HASH)
    holdout["custody_receipt"][role] = alias
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(holdout)
    assert not day10.holdout_ok(holdout, RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]


def test_day10_independent_custodian_may_also_review_if_distinct_from_developer_and_author(monkeypatch):
    rollout, artifacts = evidence()
    holdout = artifacts["holdout"]
    holdout["custody_receipt"]["custodian_id"] = "HUMAN-D1"
    artifacts["day9_first_run"]["day10_holdout"] = deepcopy(holdout)
    assert day10.holdout_ok(holdout, RELEASE, REV, HASH)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


@pytest.mark.parametrize("field", ["workflow", "language"])
@pytest.mark.parametrize("bad", [[], {}, ["untrusted"], {"unexpected": "value"}])
def test_day10_malformed_holdout_cell_rejects_without_exception(monkeypatch, field, bad):
    rollout, artifacts = evidence()
    holdout = artifacts["holdout"]
    holdout["cases"][0][field] = bad
    first = artifacts["day9_first_run"]
    first["day10_holdout"] = deepcopy(holdout)
    first["scores"]["cases"][0][field] = bad
    assert day10.holdout_ok(holdout, RELEASE, REV, HASH) is False
    assert day10.first_run_matches_holdout(first, holdout, RELEASE, REV, HASH) is False
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "independent_day9_holdout_36_of_40" in result["blockers"]
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("field,bad", [("workflow", []), ("language", {"invalid": True})])
def test_day10_cli_malformed_holdout_writes_private_nogo(tmp_path, field, bad, capsys):
    rollout, artifacts = evidence()
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(json.dumps(rollout), encoding="utf-8")
    digest = hashlib.sha256(rollout_path.read_bytes()).hexdigest()
    holdout = artifacts["holdout"]
    holdout["rollout_manifest_sha256"] = digest
    holdout["custody_receipt"]["rollout_manifest_sha256"] = digest
    holdout["cases"][0][field] = bad
    holdout_path = tmp_path / "holdout.json"
    holdout_path.write_text(json.dumps(holdout), encoding="utf-8")
    output_path = tmp_path / "decision.json"
    args = ["--rollout", str(rollout_path), "--source-revision", REV,
            "--holdout", str(holdout_path), "--output", str(output_path)]
    assert day10.main(args) == 1
    original = output_path.read_bytes()
    result = json.loads(original)
    assert result["decision"] == "SOURCE_ONLY"
    assert result["pilot_activated"] is False
    assert "independent_day9_holdout_36_of_40" in result["blockers"]
    assert day10.main(args) == 2
    assert output_path.read_bytes() == original
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("revision", ["0070", "0072_merge_0071_heads", "0073_worker_runtime_identity", "0074_chat_access_and_capacity", "0074_unreviewed"])
def test_day10_rejects_consistent_nonrelease_schema(monkeypatch, revision):
    rollout, artifacts = evidence(schema_revision=revision)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "database_schema_api_worker_exact" in result["blockers"]
    assert "final_runtime_matches_frozen_day9_identity" in result["blockers"]
    assert result["pilot_activated"] is False

@pytest.mark.parametrize("later_proof", ["cancellation", "paused_schedule", "owner_isolation"])
@pytest.mark.parametrize("signer", ["founder_decision", "owner_c_decision"])
def test_operated_proofs_must_precede_both_pilot_signoffs(monkeypatch, later_proof, signer):
    rollout, artifacts = evidence()
    earlier = (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()
    for key in ("ci", "golden", "final_runtime_readbacks", *day10.PROOFS):
        artifacts[key]["verified_at"] = earlier
    artifacts[later_proof]["verified_at"] = NOW
    artifacts["approval"][signer]["verified_at"] = earlier

    # All three operated receipts are otherwise valid; only the signoff order is wrong.
    assert all(day10.operated_proof_ok(kind, artifacts[kind], RELEASE, REV, HASH)
               for kind in day10.PROOFS)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
    assert result["pilot_authorization_claim"] is None
    assert result["pilot_activated"] is False

    # Both signers can still qualify at the final verified instant.
    artifacts["approval"][signer]["verified_at"] = NOW
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["pilot_activated"] is False

@pytest.mark.parametrize("late_evidence", ["review", "adjudication", "attempt"])
def test_day10_original_report_cannot_predate_embedded_holdout_evidence(monkeypatch, late_evidence):
    rollout, artifacts = evidence()
    first = artifacts["day9_first_run"]
    case = artifacts["holdout"]["cases"][0]
    if late_evidence == "attempt":
        case["attempt_started_at"] = (datetime.fromisoformat(RESTORED) + timedelta(seconds=1)).isoformat()
        case["attempt_finished_at"] = (datetime.fromisoformat(RESTORED) + timedelta(seconds=2)).isoformat()
        first["case_run_receipts"][0].update(
            attempt_started_at=case["attempt_started_at"],
            attempt_finished_at=case["attempt_finished_at"],
        )
    if late_evidence in ("attempt", "review"):
        case["reviewer_rubrics"][0]["reviewed_at"] = (datetime.fromisoformat(RESTORED) + timedelta(seconds=3)).isoformat()
        case["reviewer_rubrics"][1]["reviewed_at"] = (datetime.fromisoformat(RESTORED) + timedelta(seconds=4)).isoformat()
    case["final_rubric"]["adjudicated_at"] = (datetime.fromisoformat(RESTORED) + timedelta(seconds=5)).isoformat()
    first["scores"]["cases"][0] = deepcopy(case)
    first["day10_holdout"] = deepcopy(artifacts["holdout"])
    assert day10.holdout_ok(artifacts["holdout"], RELEASE, REV, HASH)
    assert not day10.first_run_matches_holdout(first, artifacts["holdout"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


def test_day10_original_report_cannot_predate_embedded_recovery_verification(monkeypatch):
    rollout, artifacts = evidence()
    first = artifacts["day9_first_run"]
    artifacts["recovery"]["scenarios"][0]["verified_at"] = NOW
    first["day10_recovery"] = deepcopy(artifacts["recovery"])
    assert day10.recovery_ok(artifacts["recovery"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "twenty_operated_recovery_scenarios" in result["blockers"]
    assert result["scorecard"]["recovery_passed"] is None

@pytest.mark.parametrize("invalid_time", [None, "", "not-a-timestamp"])
def test_day10_invalid_report_generation_cannot_qualify_recovery(monkeypatch, invalid_time):
    rollout, artifacts = evidence()
    artifacts["day9_first_run"]["generated_at"] = invalid_time
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]
    assert "twenty_operated_recovery_scenarios" in result["blockers"]
    assert result["scorecard"]["recovery_passed"] is None


@pytest.mark.parametrize("case_index", [0, 19, 39])
def test_final_golden_cannot_reuse_an_individual_day9_first_attempt(monkeypatch, case_index):
    rollout, artifacts = evidence()
    artifacts["golden"]["run_id"] = artifacts["day9_first_run"]["case_run_receipts"][case_index]["run_id"]
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "separate_final_rerun" in result["blockers"]


@pytest.mark.parametrize("offset_seconds", [-1, 0])
def test_final_golden_verification_must_follow_preserved_day9_report(monkeypatch, offset_seconds):
    rollout, artifacts = evidence()
    report_at = day10.timestamp(artifacts["day9_first_run"]["generated_at"])
    artifacts["golden"]["verified_at"] = (
        report_at + timedelta(seconds=offset_seconds)
    ).astimezone(timezone(timedelta(hours=6))).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "separate_final_rerun" in result["blockers"]


@pytest.mark.parametrize("bad_id", [" golden-final", "golden-final ", "x" * 129])
def test_final_golden_requires_a_bounded_canonical_run_identity(monkeypatch, bad_id):
    rollout, artifacts = evidence()
    artifacts["golden"]["run_id"] = bad_id
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_sha_integrated_golden" in result["blockers"]


@pytest.mark.parametrize("defect", [
    "no-snapshot", "wrong-hash", "wrong-reference", "wrong-branch", "not-protected",
    "wrong-repo", "wrong-head", "wrong-event", "wrong-run", "wrong-attempt",
    "missing-job", "duplicate-id", "wrong-job-run", "skipped-required", "future-job", "early-gate",
])
def test_day10_rejects_missing_or_inconsistent_native_ci_job_observations(monkeypatch, defect):
    rollout, artifacts = evidence()
    ci = artifacts["ci"]
    native = ci["native_ci_observations"]
    if defect == "no-snapshot":
        ci.pop("native_ci_observations")
    elif defect == "wrong-hash":
        ci["native_ci_observations_sha256"] = "f" * 64
    elif defect == "wrong-reference":
        ci["evidence_ref"] = "sha256:" + "e" * 64
    elif defect == "wrong-branch":
        native["branch"]["source_revision"] = "b" * 40
    elif defect == "not-protected":
        native["branch"]["protected"] = 1
    elif defect == "wrong-repo":
        native["run"]["repository_id"] = 10
    elif defect == "wrong-head":
        native["run"]["head_sha"] = "b" * 40
    elif defect == "wrong-event":
        native["run"]["event"] = "pull_request"
    elif defect == "wrong-run":
        native["run"]["id"] = 124
    elif defect == "wrong-attempt":
        ci["workflow_run_url"] += "/attempts/3"
    elif defect == "missing-job":
        native["jobs"].pop(0)
    elif defect == "duplicate-id":
        native["jobs"][1]["id"] = native["jobs"][0]["id"]
    elif defect == "wrong-job-run":
        native["jobs"][0]["run_id"] = 124
    elif defect == "skipped-required":
        native["jobs"][0]["conclusion"] = "skipped"
    elif defect == "future-job":
        native["jobs"][0]["completed_at"] = "2099-01-01T00:00:00Z"
    elif defect == "early-gate":
        next(row for row in native["jobs"] if row["name"] == "ci-merge-gate")["started_at"] = STARTED
    if defect not in {"no-snapshot", "wrong-hash", "wrong-reference"}:
        # Even re-hashing a contradictory original observation must not turn it
        # into evidence of exact successful native jobs.
        ci["native_ci_observations_sha256"] = day10.canonical_sha256(native)
        ci["evidence_ref"] = "sha256:" + ci["native_ci_observations_sha256"]
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_head_ci" in result["blockers"]
    assert result["pilot_activated"] is False


def test_day10_binds_qualified_original_ci_to_scorecard(monkeypatch):
    rollout, artifacts = evidence()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["scorecard"]["native_ci_observations_sha256"] == artifacts["ci"]["native_ci_observations_sha256"]

@pytest.mark.parametrize("reference", [
    "https://github.com/rumman52/Shuddho/pull/123",
    "https://github.com/another-owner/another-repo/actions/runs/123",
    "https://github.com/rumman52/Shuddho/actions/runs/not-a-run",
    "https://github.com/rumman52/Shuddho/actions/runs/0",
    "https://github.com/rumman52/Shuddho/actions/runs/123/job/456",
])
def test_day10_final_ci_requires_canonical_repository_run_reference(monkeypatch, reference):
    rollout, artifacts = evidence()
    artifacts["ci"]["workflow_run_url"] = reference
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_head_ci" in result["blockers"]


@pytest.mark.parametrize("field", ["verified_at", "evidence_ref"])
def test_day10_final_ci_requires_dated_evidence_reference_even_without_approval(monkeypatch, field):
    rollout, artifacts = evidence()
    artifacts["ci"].pop(field)
    artifacts["approval"] = None
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_head_ci" in result["blockers"]


def test_day10_final_ci_allows_explicit_run_attempt_reference(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["ci"]["workflow_run_url"] = "https://github.com/Rumman52/shuddho/actions/runs/123/attempts/2"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["pilot_activated"] is False


def test_day10_final_api_requires_complete_reviewed_skill_record(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["api"]["reviewed_skills"] = {"research": {"state": "unselected"}}
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "api_runtime_manifest_v2_exact_sha_and_flags" in result["blockers"]


def test_day10_records_digest_of_final_reviewed_skills(monkeypatch):
    rollout, artifacts = evidence()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["reviewed_skills_sha256"] == day10.canonical_sha256(artifacts["api"]["reviewed_skills"])


def test_day10_rejects_registry_drift_relative_to_frozen_day9(monkeypatch):
    from services.coworker.reviewed_skill_registry import REVIEWED_RESEARCH_TASK_WORKFLOW_VERSION
    rollout, artifacts = evidence()
    artifacts["api"]["reviewed_skills"]["research"] = {
        "state": "selected", "publication_version": "research_reviewed_v1",
        "publication_sha256": "b" * 64, "review_sha256": "c" * 64,
        "source_revision": REV, "task_workflow_version": REVIEWED_RESEARCH_TASK_WORKFLOW_VERSION,
        "generation": 1,
    }
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_runtime_matches_frozen_day9_identity" in result["blockers"]


def test_day10_first_attempt_skill_digest_must_match_frozen_registry(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["day9_first_run"]["case_run_receipts"][0]["reviewed_skills_sha256"] = "9" * 64
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "preserved_day9_first_run" in result["blockers"]


@pytest.mark.parametrize("kind", ["model", "quality"])
@pytest.mark.parametrize("mutation", ["omitted", "duplicate", "wrong_hash", "wrong_language", "wrong_rubric", "wrong_mode"])
def test_day10_requires_exact_canonical_live_suite(monkeypatch, kind, mutation):
    rollout, artifacts = evidence()
    report = artifacts[kind]
    if mutation == "omitted":
        report["results"].pop()
        report["cases"] = report["evaluated_cases"] = len(report["results"])
    elif mutation == "duplicate":
        report["results"][-1] = deepcopy(report["results"][0])
    elif mutation == "wrong_hash":
        report["fixture_sha256"] = "0" * 64
    elif mutation == "wrong_language":
        report["results"][0]["language"] = "different"
    elif mutation == "wrong_rubric":
        if kind == "model":
            report["results"][0]["expected"] = ["unexpected.synthetic.tool"]
        else:
            report["results"][0]["facts_total"] = report["results"][0]["facts_total"] + 1
            report["results"][0]["facts_matched"] = report["results"][0]["facts_total"]
    else:
        report["mode"] = "offline"
    outcome = decision(monkeypatch, rollout, artifacts)
    assert outcome["decision"] == "SOURCE_ONLY"
    assert f"{kind}_canonical_live_suite" in outcome["blockers"]


def test_day10_canonical_suites_allow_original_row_order_independent_receipts(monkeypatch):
    rollout, artifacts = evidence()
    for kind in ("model", "quality"):
        artifacts[kind]["results"].reverse()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


@pytest.mark.parametrize("kind", ["model", "quality"])
def test_internally_valid_reduced_suite_cannot_stand_in_for_the_canonical_suite(kind):
    from live_evaluation_fixtures import model_evidence, quality_evidence
    from scripts.coworker_model_evidence import validate_live_model_evidence
    from scripts.coworker_quality_evidence import validate_live_quality_evidence

    # These are existing valid, but intentionally tiny, synthetic evidence
    # fixtures. Passing the real row-summary validators is not full coverage.
    common = {"release_id": RELEASE, "rollout_sha256": HASH, "model": "model-r", "revision": REV}
    if kind == "model":
        report = model_evidence(mode="live-runtime-v3", **common)
        report["fixture_sha256"] = _synthetic_canonical_suite(kind)["fixture_sha256"]
        validate_live_model_evidence(report, release_id=RELEASE, rollout_sha256=HASH,
                                     expected_provider_model="model-r")
    else:
        report = quality_evidence(**common)
        report["fixture_sha256"] = _synthetic_canonical_suite(kind)["fixture_sha256"]
        validate_live_quality_evidence(report, release_id=RELEASE, rollout_sha256=HASH,
                                       expected_provider_model="model-r", expected_source_revision=REV,
                                       min_pass_rate=1.0, min_fact_recall=1.0)
    assert day10.canonical_live_suite_complete(report, kind) is False


@pytest.mark.parametrize("arm,kind", [
    ("baseline", "first_run"),
    ("candidate", "first_run"),
    ("baseline", "rerun"),
    ("candidate", "rerun"),
])
def test_day10_rejects_day8_attempt_finishing_after_freeze_review(monkeypatch, arm, kind):
    from scripts.core_agent_observability import compare_day8_development
    from scripts.pilot_workflow_eval import load_suite
    from test_core_agent_observability import _day8_synthetic_rerun

    rollout, artifacts = evidence()
    measurement = artifacts["day8_development"]
    report = measurement[arm]
    if kind == "first_run":
        row = report["results"][0]
    else:
        row = _day8_synthetic_rerun(report, cost=1)
        report["reruns"] = [row]
    # The original attempt is perfectly valid, but finishes *after* the
    # claimed review. Recompute the comparator digest so the failure must
    # be caused by chronology rather than a stale hash.
    row.update(attempt_started_at="2026-11-11T23:59:58.900Z",
               attempt_finished_at="2026-11-11T23:59:59.200Z")
    result = compare_day8_development(measurement["baseline"], measurement["candidate"],
                                      load_suite(development_only=True))
    assert result["status"] == "FROZEN_FOR_DAY9"
    measurement["freeze_sha256"] = result["freeze"]["freeze_sha256"]
    assert not day10.day8_measured_freeze_ok(measurement, artifacts["day9_first_run"], RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day8_measured_profile_frozen_for_candidate" in result["blockers"]
    assert result["pilot_activated"] is False


def test_day10_accepts_day8_attempt_completed_at_review_in_equivalent_timezone(monkeypatch):
    from scripts.core_agent_observability import compare_day8_development
    from scripts.pilot_workflow_eval import load_suite
    from test_core_agent_observability import _day8_synthetic_rerun

    rollout, artifacts = evidence()
    measurement = artifacts["day8_development"]
    row = _day8_synthetic_rerun(measurement["candidate"], cost=1)
    row.update(attempt_started_at="2026-11-12T05:59:58.700+06:00",
               attempt_finished_at="2026-11-12T05:59:59+06:00")
    measurement["candidate"]["reruns"] = [row]
    result = compare_day8_development(measurement["baseline"], measurement["candidate"],
                                      load_suite(development_only=True))
    assert result["status"] == "FROZEN_FOR_DAY9"
    measurement["freeze_sha256"] = result["freeze"]["freeze_sha256"]
    assert day10.day8_measured_freeze_ok(measurement, artifacts["day9_first_run"], RELEASE, REV, HASH)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


def test_day10_requires_measured_day8_profile_selection(monkeypatch):
    rollout, artifacts = evidence()
    artifacts.pop("day8_development", None)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day8_measured_profile_frozen_for_candidate" in result["blockers"]


@pytest.mark.parametrize("change", [
    lambda row: row.update(freeze_sha256="0" * 64),
    lambda row: row.update(selected_profile="baseline"),
    lambda row: row.update(candidate_identity_sha256="0" * 64),
    lambda row: row.update(day9_manifest_sha256="0" * 64),
    lambda row: row.update(candidate_configuration_verified=False),
    lambda row: row.update(verified_at=NOW),
    lambda row: row["candidate"]["results"][0].update(cost_microusd=None),
    lambda row: row["candidate"]["configuration"].update(model="different-model"),
], ids=["freeze", "profile", "identity", "manifest", "unverified", "late", "missing-cost", "model"])
def test_day10_requires_original_consistent_day8_freeze(monkeypatch, change):
    rollout, artifacts = evidence()
    change(artifacts["day8_development"])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day8_measured_profile_frozen_for_candidate" in result["blockers"]



@pytest.mark.parametrize("changed", ["development", "holdout"])
def test_day10_rejects_changed_frozen_execution_time_budget(monkeypatch, changed):
    from scripts.core_agent_observability import compare_day8_development
    from scripts.pilot_workflow_eval import load_suite

    rollout, artifacts = evidence()
    measurement = artifacts["day8_development"]
    first = artifacts["day9_first_run"]
    assert day10.day8_measured_freeze_ok(measurement, first, RELEASE, REV, HASH)
    if changed == "development":
        # Recompute the valid selected profile and freeze digest under a
        # different matched ceiling. Neither arm breaks its own budget.
        for report in (measurement["baseline"], measurement["candidate"]):
            report["configuration"]["time_limit_seconds"] = 120
        comparison = compare_day8_development(measurement["baseline"], measurement["candidate"],
                                             load_suite(development_only=True))
        assert comparison["status"] == "FROZEN_FOR_DAY9"
        measurement["freeze_sha256"] = comparison["freeze"]["freeze_sha256"]
    else:
        # The original holdout and all case receipts independently agree,
        # but the evaluated execution budget differs from the measured one.
        first["time_limit_seconds"] = 120
        for receipt in first["case_run_receipts"]:
            receipt["time_limit_seconds"] = 120
    assert day10.first_run_matches_holdout(first, artifacts["holdout"], RELEASE, REV, HASH)
    assert not day10.day8_measured_freeze_ok(measurement, first, RELEASE, REV, HASH)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "day8_measured_profile_frozen_for_candidate" in result["blockers"]
    assert result["pilot_activated"] is False



def test_day10_accepts_remeasured_matching_nondefault_time_budget(monkeypatch):
    from scripts.core_agent_observability import compare_day8_development
    from scripts.pilot_workflow_eval import load_suite

    rollout, artifacts = evidence()
    measurement = artifacts["day8_development"]
    first = artifacts["day9_first_run"]
    for report in (measurement["baseline"], measurement["candidate"]):
        report["configuration"]["time_limit_seconds"] = 120
    comparison = compare_day8_development(measurement["baseline"], measurement["candidate"],
                                         load_suite(development_only=True))
    assert comparison["status"] == "FROZEN_FOR_DAY9"
    measurement["freeze_sha256"] = comparison["freeze"]["freeze_sha256"]
    first["time_limit_seconds"] = 120
    for receipt in first["case_run_receipts"]:
        receipt["time_limit_seconds"] = 120
    assert day10.day8_measured_freeze_ok(measurement, first, RELEASE, REV, HASH)
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


def test_day10_cli_records_raw_day8_artifact_digest(tmp_path, monkeypatch, capsys):
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text('{"release_id":"synthetic"}', encoding="utf-8")
    day8_path = tmp_path / "day8.json"
    raw = b'{"selected_profile": "baseline"}'
    day8_path.write_bytes(raw)

    def captured(rollout, rollout_hash, *, revision, artifacts):
        assert artifacts["day8_development"] == {"selected_profile": "baseline"}
        return {"decision": "SOURCE_ONLY", "scorecard": {}}

    monkeypatch.setattr(day10, "decide", captured)
    assert day10.main(["--rollout", str(rollout_path), "--source-revision", REV,
                       "--day8-development", str(day8_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["scorecard"]["day8_development_artifact_sha256"] == hashlib.sha256(raw).hexdigest()


def test_final_release_requires_qualified_pre_pilot_capacity(monkeypatch):
    rollout, artifacts = evidence()
    artifacts.pop("pilot_capacity", None)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "measured_pre_pilot_capacity" in result["blockers"]


@pytest.mark.parametrize("mutation", [
    lambda row: row.update(decision="ELIGIBLE_FOR_CAPACITY_REVIEW"),
    lambda row: row.update(decision="CAPACITY_NOT_QUALIFIED"),
    lambda row: row.update(source_revision="f" * 40),
    lambda row: row.update(pilot_max_users=25),
    lambda row: row.update(candidate_identity_sha256="f" * 64),
    lambda row: row.update(candidate_manifest_sha256="0" * 64),
    lambda row: row["artifact_sha256"].pop("pilot_binding"),
    lambda row: row.update(failures=[{"metric": "offered_concurrency"}]),
], ids=["expansion", "failed", "revision", "cohort", "identity", "manifest", "missing-input", "threshold"])
def test_final_release_rejects_capacity_not_bound_to_exact_candidate(monkeypatch, mutation):
    rollout, artifacts = evidence()
    mutation(artifacts["pilot_capacity"])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "measured_pre_pilot_capacity" in result["blockers"]


@pytest.mark.parametrize("tampered", [False, True, "stale", "original-changed", "original-missing", "original-metric-mismatch"])
def test_day10_cli_recomputes_actual_capacity_snapshot(tmp_path, monkeypatch, capsys, tampered):
    from test_cohort_capacity_qualification import _pilot_cli_inputs
    capacity, paths, compiled = _pilot_cli_inputs(tmp_path, monkeypatch, raw=True)
    capacity.main()
    capsys.readouterr()
    if tampered in ("original-changed", "original-metric-mismatch"):
        source = json.loads(paths["live-measurements"].read_text())
        if tampered == "original-changed":
            source["tasks"][0]["task_sha256"] = "f" * 64
        else:
            source["tasks"][0]["provider_attempts"][0]["charged_tokens"] += 10000
        paths["live-measurements"].write_text(json.dumps(source))
    elif tampered == "original-missing":
        paths["live-measurements"].unlink()
    elif tampered == "stale":
        class LaterDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(hours=3)
        monkeypatch.setattr(day10, "datetime", LaterDatetime)
    elif tampered:
        report = json.loads(compiled.read_text())
        report["summary"]["simulated"]["submitted"] += 1
        compiled.write_text(json.dumps(report))

    def captured(rollout, rollout_hash, *, revision, artifacts):
        assert artifacts["pilot_capacity"]["decision"] == "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"
        for kind in ("simulated", "live"):
            assert artifacts["pilot_capacity"]["artifact_sha256"][kind + "_measurements"] == hashlib.sha256(
                paths[kind + "-measurements"].read_bytes()).hexdigest()
        return {"decision": "SOURCE_ONLY", "scorecard": {}}

    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV,
            "--pilot-capacity", str(compiled),
            "--capacity-plan", str(paths["plan"]),
            "--capacity-manifest", str(paths["pilot-manifest"]),
            "--capacity-binding", str(paths["pilot-binding"]),
            "--capacity-simulated-report", str(paths["simulated-report"]),
            "--capacity-live-report", str(paths["live-report"]),
            "--capacity-simulated-measurements", str(paths["simulated-measurements"]),
            "--capacity-live-measurements", str(paths["live-measurements"]),
            "--capacity-operator-status", str(paths["operator-status"])]
    assert day10.main(args) == 1
    value = json.loads(capsys.readouterr().out)
    if tampered:
        assert "capacity" in value["blockers"][0].lower()
    else:
        assert value["scorecard"]["pilot_capacity_artifact_sha256"] == hashlib.sha256(compiled.read_bytes()).hexdigest()


def test_day10_cli_rejects_legacy_capacity_without_raw_sources(tmp_path, monkeypatch, capsys):
    from test_cohort_capacity_qualification import _pilot_cli_inputs
    capacity, paths, compiled = _pilot_cli_inputs(tmp_path, monkeypatch)
    capacity.main()
    capsys.readouterr()

    def captured(rollout, rollout_hash, *, revision, artifacts):
        assert artifacts["pilot_capacity"] is None
        return {"decision": "SOURCE_ONLY", "scorecard": {}}

    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV,
            "--pilot-capacity", str(compiled), "--capacity-plan", str(paths["plan"]),
            "--capacity-manifest", str(paths["pilot-manifest"]),
            "--capacity-binding", str(paths["pilot-binding"]),
            "--capacity-simulated-report", str(paths["simulated-report"]),
            "--capacity-live-report", str(paths["live-report"]),
            "--capacity-operator-status", str(paths["operator-status"])]
    assert day10.main(args) == 1


@pytest.mark.parametrize("field", ["simulated_measurements", "live_measurements"])
def test_day10_rejects_capacity_without_original_measurement_bindings(monkeypatch, field):
    rollout, artifacts = evidence()
    del artifacts["pilot_capacity"]["artifact_sha256"][field]
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "measured_pre_pilot_capacity" in result["blockers"]


def test_pilot_owner_signoffs_must_follow_capacity_review(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["pilot_capacity"]["generated_at"] = datetime.now(timezone.utc).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


@pytest.mark.parametrize("variant", [
    "missing", "main-ci", "wrong-main", "unverified", "reviewer-alias", "snapshot-tamper",
    "weak-policy", "optional-ci-policy", "missing-control", "duplicate-control", "attempted-merge", "wrong-target",
    "wrong-control-policy", "bad-positive", "late-review", "stale-control-ci", "foreign-control-run",
])
def test_day10_native_release_controls_required(monkeypatch, variant):
    rollout, artifacts = evidence()
    native = artifacts["ci"]["native_governance"]
    if variant == "missing":
        artifacts["ci"].pop("native_governance")
    elif variant == "main-ci":
        native["policy"] = "main-ci"
    elif variant == "wrong-main":
        native["source_revision"] = "f" * 40
    elif variant == "unverified":
        native["independent_review"] = False
    elif variant == "reviewer-alias":
        native["reviewer_id"] = native["developer_id"].upper()
    elif variant == "snapshot-tamper":
        native["policy_snapshot_sha256"] = "0" * 64
    elif variant == "weak-policy":
        native["policy_snapshot"]["details"][0]["rules"][-1]["parameters"]["required_status_checks"] = [
            {"context": "test-and-build", "integration_id": 15368}]
        native["policy_snapshot_sha256"] = day10.canonical_sha256(native["policy_snapshot"])
        for control in native["controls"]:
            control["policy_snapshot_sha256"] = native["policy_snapshot_sha256"]
    elif variant == "optional-ci-policy":
        native["policy_snapshot"]["details"][0]["rules"] = [
            rule for rule in native["policy_snapshot"]["details"][0]["rules"]
            if rule["type"] != "required_status_checks"
        ]
        native["policy_snapshot_sha256"] = day10.canonical_sha256(native["policy_snapshot"])
        for control in native["controls"]:
            control["policy_snapshot_sha256"] = native["policy_snapshot_sha256"]
    elif variant == "missing-control":
        native["controls"].pop()
    elif variant == "duplicate-control":
        native["controls"][1]["pr_number"] = native["controls"][0]["pr_number"]
        native["controls"][1]["head_sha"] = native["controls"][0]["head_sha"]
    elif variant == "attempted-merge":
        native["controls"][1]["merge_attempted"] = True
    elif variant == "wrong-target":
        native["controls"][0]["base_ref"] = "other"
    elif variant == "wrong-control-policy":
        native["controls"][0]["policy_snapshot_sha256"] = "e" * 64
    elif variant == "bad-positive":
        native["controls"][0]["current_head_reviewed"] = False
    elif variant == "stale-control-ci":
        native["controls"][0]["checks_head_sha"] = "f" * 40
    elif variant == "foreign-control-run":
        native["controls"][0]["workflow_run_url"] = "https://github.com/other/repo/actions/runs/123"
    elif variant == "late-review":
        native["verified_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "strict_native_release_governance" in result["blockers"]


@pytest.mark.parametrize("variant", ["same-url", "attempt-url", "case-alias", "outer-ci", "outer-ci-attempt"])
def test_native_governance_rejects_one_ci_run_claimed_for_different_heads(monkeypatch, variant):
    rollout, artifacts = evidence()
    ci = artifacts["ci"]
    controls = ci["native_governance"]["controls"]
    first_url = controls[0]["workflow_run_url"]
    assert controls[0]["head_sha"] != controls[1]["head_sha"]
    if variant == "same-url":
        controls[1]["workflow_run_url"] = first_url
    elif variant == "attempt-url":
        controls[1]["workflow_run_url"] = first_url + "/attempts/2/"
    elif variant == "case-alias":
        controls[1]["workflow_run_url"] = first_url.replace("rumman52/Shuddho", "RUMMAN52/shuddho")
    elif variant == "outer-ci":
        controls[0]["workflow_run_url"] = ci["workflow_run_url"]
    else:
        controls[0]["workflow_run_url"] = ci["workflow_run_url"] + "/attempts/3"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "strict_native_release_governance" in result["blockers"]
    assert result["pilot_activated"] is False


def test_native_governance_keeps_consistent_run_identity_across_attempt_urls(monkeypatch):
    rollout, artifacts = evidence()
    ci = artifacts["ci"]
    controls = ci["native_governance"]["controls"]
    # Separate PR review states may share an exact commit and its check run.
    # Retry URLs must not create a second identity for that same run/head.
    controls[2].update(
        head_sha=controls[0]["head_sha"], checks_head_sha=controls[0]["head_sha"],
        workflow_run_url=controls[0]["workflow_run_url"] + "/attempts/2/",
    )
    ci["workflow_run_url"] += "/attempts/3"
    _synthetic_native_ci_observations(ci, attempt=3)
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["pilot_activated"] is False


def test_day10_qualified_native_evidence_digest_is_preserved(monkeypatch):
    rollout, artifacts = evidence()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["scorecard"]["native_governance_sha256"] == day10.canonical_sha256(
        artifacts["ci"]["native_governance"])
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("variant", ["missing", "wrong-identity", "legacy", "unknown", "missing-interval", "missing-ingress-digest", "missing-admitted-digest", "missing-admitted-policy"])
def test_day10_requires_reviewed_candidate_sli_measurements(monkeypatch, variant):
    rollout, artifacts = evidence()
    if variant == "missing":
        artifacts.pop("sli_evidence", None)
    else:
        artifacts["sli_evidence"] = _synthetic_sli(artifacts["day9_first_run"])
        report = artifacts["sli_evidence"]["report"]
        if variant == "wrong-identity":
            report["provenance"]["candidate_identity_sha256"] = "f" * 64
        elif variant == "legacy":
            report["provenance"]["candidate_identity_status"] = "UNVERIFIED"
        elif variant == "unknown":
            report["admitted_run_completion"]["coverage_complete"] = False
        elif variant == "missing-ingress-digest":
            report["provenance"].pop("request_observations_sha256")
        elif variant == "missing-admitted-digest":
            report["provenance"].pop("admitted_observations_sha256")
        elif variant == "missing-admitted-policy":
            report["provenance"].pop("admitted_policy_sha256")
        else:
            report["scheduled_timeliness"]["missing_collection_intervals"] = 1
    result = decision(monkeypatch, rollout, artifacts)
    assert "reviewed_candidate_sli_evidence" in result["blockers"]
    assert result["pilot_activated"] is False


def _synthetic_sli(first):
    from test_core_agent_observability import _sli_fixture
    from scripts.core_agent_observability import summarize_sli_evidence
    counts = _sli_fixture()
    counts.update(revision=REV, rollout_manifest_sha256=HASH,
                  window_end="2026-09-02T00:00:00Z")
    report = summarize_sli_evidence(counts)
    report["provenance"] = {
        "status": "MATCHED_REVIEWED_RECEIPTS", "release_id": RELEASE,
        "route_deadlines_ms": {route: 5000 for route in counts["enabled_route_classes"]},
        "rollout_manifest_sha256": HASH,
        "definition_sha256": counts["definition_sha256"],
        "source_receipt_sha256": counts["source_evidence_sha256"],
        "candidate_manifest_sha256": "5" * 64,
        "candidate_identity_status": "MATCHED_FROZEN_CANDIDATE",
        "candidate_identity_sha256": day10.canonical_sha256(first["candidate_identity"]),
        "request_observations_sha256": "6" * 64,
        "admitted_observations_sha256": "7" * 64,
        "admitted_policy_sha256": "8" * 64,
        "scheduled_observations_sha256": "9" * 64,
    }
    report["input_sha256"] = "1" * 64
    return {"report": report, "verified_at": "2026-09-02T00:01:00Z"}


@pytest.mark.parametrize("metric", ["writing_review", "coworker_read_admission",
                                     "admitted_run_completion", "scheduled_timeliness"])
def test_day10_sli_rejects_zero_eligible_denominator_even_when_counts_reconcile(monkeypatch, metric):
    from test_core_agent_observability import _sli_fixture
    from scripts.core_agent_observability import summarize_sli_evidence

    rollout, artifacts = evidence()
    evidence_sli = _synthetic_sli(artifacts["day9_first_run"])
    counts = _sli_fixture()
    counts.update(revision=REV, rollout_manifest_sha256=HASH, window_end="2026-09-02T00:00:00Z")
    is_route = metric in counts["request_availability"]
    row = counts["request_availability"][metric] if is_route else counts[metric]
    row.update(eligible_good=0, eligible_bad=0, total_observed=sum(row["excluded"].values()))
    report = summarize_sli_evidence(counts)
    measured = report["request_availability"]["by_route"][metric] if is_route else report[metric]
    assert measured["counts_reconciled"] is True and measured["coverage_complete"] is True
    assert measured["eligible"] == 0 and measured["ratio"] is None
    report.update(provenance=evidence_sli["report"]["provenance"], input_sha256="1" * 64)
    artifacts["sli_evidence"] = {"report": report, "verified_at": evidence_sli["verified_at"]}
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "reviewed_candidate_sli_evidence" in result["blockers"]


@pytest.mark.parametrize("mutation", ["missing-ratio", "wrong-ratio", "wrong-denominator",
                                      "boolean-count", "negative-count"])
def test_day10_sli_review_requires_consistent_measured_ratio(monkeypatch, mutation):
    rollout, artifacts = evidence()
    evidence_sli = _synthetic_sli(artifacts["day9_first_run"])
    row = evidence_sli["report"]["admitted_run_completion"]
    if mutation == "missing-ratio":
        row["ratio"] = None
    elif mutation == "wrong-ratio":
        row["ratio"] = 1
    elif mutation == "wrong-denominator":
        row["eligible"] += 1
    elif mutation == "boolean-count":
        row["eligible_bad"] = True
    elif mutation == "negative-count":
        row["eligible_good"] = -1
    artifacts["sli_evidence"] = evidence_sli
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "reviewed_candidate_sli_evidence" in result["blockers"]


def test_day10_sli_keeps_short_window_target_unmeasured(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["sli_evidence"] = _synthetic_sli(artifacts["day9_first_run"])
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    sli = result["scorecard"]["sli_observations"]
    assert sli["qualification"] == "REPORT_ONLY"
    assert result["scorecard"]["sli_request_observations_sha256"] == sli["provenance"]["request_observations_sha256"]
    assert result["scorecard"]["sli_admitted_observations_sha256"] == sli["provenance"]["admitted_observations_sha256"]
    assert result["scorecard"]["sli_admitted_policy_sha256"] == sli["provenance"]["admitted_policy_sha256"]
    assert result["scorecard"]["sli_scheduled_observations_sha256"] == sli["provenance"]["scheduled_observations_sha256"]
    assert sli["full_request_window"] is False
    assert sli["request_availability"]["pooled"]["target_met"] is None
    assert sli["admitted_run_completion"]["eligible"] == 5
    assert sli["scheduled_timeliness"]["eligible"] == 2


@pytest.mark.parametrize("variant", ["valid", "report-tampered", "raw-tampered", "missing-receipt", "missing-ingress", "rewritten-ingress", "changed-ingress", "missing-admitted", "missing-policy", "rewritten-admitted", "rewritten-policy", "missing-scheduled", "rewritten-scheduled"])
def test_day10_cli_reads_original_sli_files(tmp_path, monkeypatch, capsys, variant):
    from test_core_agent_observability import _bound_sli_inputs
    from scripts.core_agent_observability import main as export_sli
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True, with_ingress=True, with_admitted=True, with_scheduled=True)
    assert export_sli() == 0
    capsys.readouterr()
    if variant in ("rewritten-admitted", "rewritten-policy"):
        source = paths["admitted-source" if variant == "rewritten-admitted" else "admitted-policy"]
        source.write_text(json.dumps(json.loads(source.read_text()), indent=2))
    elif variant == "rewritten-scheduled":
        source = paths["scheduled-source"]
        source.write_text(json.dumps(json.loads(source.read_text()), indent=2))
    elif variant == "rewritten-ingress":
        source = paths["ingress-source"]
        source.write_text(json.dumps(json.loads(source.read_text()), indent=2))
    elif variant == "changed-ingress":
        source = paths["ingress-source"]
        rows = json.loads(source.read_text())
        rows["expected"].pop()
        source.write_text(json.dumps(rows))
    elif variant == "report-tampered":
        report = json.loads(paths["report"].read_text())
        report["scheduled_timeliness"]["eligible_good"] += 1
        paths["report"].write_text(json.dumps(report))
    elif variant == "raw-tampered":
        value = json.loads(paths["input"].read_text())
        value["scheduled_timeliness"]["eligible_good"] += 1
        paths["input"].write_text(json.dumps(value))
    def captured(rollout, rollout_hash, *, revision, artifacts):
        assert artifacts["sli_evidence"]["report"] == json.loads(paths["report"].read_text())
        return {"decision": "SOURCE_ONLY", "scorecard": {}}
    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV]
    for key in ("input", "report", "definition", "source-receipt", "candidate-manifest", "ingress-source",
                "admitted-source", "admitted-policy", "scheduled-source"):
        if (variant == "missing-receipt" and key == "source-receipt"
                or variant == "missing-ingress" and key == "ingress-source"
                or variant == "missing-admitted" and key == "admitted-source"
                or variant == "missing-policy" and key == "admitted-policy"
                or variant == "missing-scheduled" and key == "scheduled-source"):
            continue
        args.extend(["--sli-" + key, str(paths[key])])
    assert day10.main(args) == 1
    value = json.loads(capsys.readouterr().out)
    if variant == "valid":
        assert value["scorecard"]["sli_report_artifact_sha256"] == hashlib.sha256(paths["report"].read_bytes()).hexdigest()
    else:
        assert "SLI" in value["blockers"][0]


def test_day10_legacy_sli_report_without_original_ingress_is_not_release_evidence(tmp_path, monkeypatch, capsys):
    from test_core_agent_observability import _bound_sli_inputs
    from scripts.core_agent_observability import main as export_sli
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True)
    assert export_sli() == 0
    capsys.readouterr()

    def captured(rollout, rollout_hash, *, revision, artifacts):
        pytest.fail("Aggregate-only SLI was passed to the final decision")

    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV]
    for key in ("input", "report", "definition", "source-receipt", "candidate-manifest"):
        args.extend(["--sli-" + key, str(paths[key])])
    assert day10.main(args) == 1
    assert "SLI" in json.loads(capsys.readouterr().out)["blockers"][0]


def test_day10_ingress_only_report_cannot_establish_admitted_completion(tmp_path, monkeypatch, capsys):
    from test_core_agent_observability import _bound_sli_inputs
    from scripts.core_agent_observability import main as export_sli
    paths = _bound_sli_inputs(tmp_path, monkeypatch, with_candidate=True, with_ingress=True)
    assert export_sli() == 0
    capsys.readouterr()

    def captured(rollout, rollout_hash, *, revision, artifacts):
        pytest.fail("SLI without original admissions reached the final decision")

    monkeypatch.setattr(day10, "decide", captured)
    args = ["--rollout", str(paths["rollout"]), "--source-revision", REV]
    for key in ("input", "report", "definition", "source-receipt", "candidate-manifest", "ingress-source"):
        args.extend(["--sli-" + key, str(paths[key])])
    assert day10.main(args) == 1
    assert "SLI" in json.loads(capsys.readouterr().out)["blockers"][0]


def test_day10_owner_signoffs_must_follow_sli_review(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["sli_evidence"]["verified_at"] = datetime.now(timezone.utc).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


@pytest.mark.parametrize("mutation", [
    "missing-start", "missing-finish", "stale-execution", "same-time-as-report",
    "reverse-time", "zero-duration", "verification-before-finish",
    "future-finish", "naive-time", "missing-manifest", "wrong-manifest",
    "missing-runtime", "wrong-runtime", "wrong-provider",
])
def test_final_golden_requires_original_execution_and_frozen_identity(monkeypatch, mutation):
    rollout, artifacts = evidence()
    golden = artifacts["golden"]
    first = artifacts["day9_first_run"]
    at = day10.timestamp(first["generated_at"])
    if mutation == "missing-start":
        golden.pop("attempt_started_at")
    elif mutation == "missing-finish":
        golden.pop("attempt_finished_at")
    elif mutation == "stale-execution":
        golden["attempt_started_at"] = (at - timedelta(seconds=1)).isoformat()
        golden["attempt_finished_at"] = at.isoformat()
    elif mutation == "same-time-as-report":
        golden["attempt_started_at"] = at.astimezone(timezone(timedelta(hours=6))).isoformat()
    elif mutation == "reverse-time":
        golden["attempt_finished_at"] = (at + timedelta(seconds=5)).isoformat()
    elif mutation == "zero-duration":
        golden["attempt_finished_at"] = golden["attempt_started_at"]
    elif mutation == "verification-before-finish":
        golden["verified_at"] = (at + timedelta(seconds=15)).isoformat()
    elif mutation == "future-finish":
        golden["attempt_finished_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    elif mutation == "naive-time":
        golden["attempt_started_at"] = (at + timedelta(seconds=10)).replace(tzinfo=None).isoformat()
    elif mutation == "missing-manifest":
        golden.pop("manifest_sha256")
    elif mutation == "wrong-manifest":
        golden["manifest_sha256"] = "a" * 64
    elif mutation == "missing-runtime":
        golden.pop("candidate_identity_sha256")
    elif mutation == "wrong-runtime":
        golden["candidate_identity_sha256"] = "c" * 64
    elif mutation == "wrong-provider":
        golden["provider_id"] = "different-provider"
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "separate_final_rerun" in result["blockers"]


def test_final_golden_execution_cutoff_compares_instants_across_timezones(monkeypatch):
    rollout, artifacts = evidence()
    golden = artifacts["golden"]
    for key in ("attempt_started_at", "attempt_finished_at", "verified_at"):
        golden[key] = day10.timestamp(golden[key]).astimezone(timezone(timedelta(hours=6))).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("late_artifact,field", [
    ("schema", "verified_at"), ("worker", "verified_at"),
    ("model", "generated_at"), ("quality", "generated_at"),
])
@pytest.mark.parametrize("signer", ["founder_decision", "owner_c_decision"])
def test_final_signoff_must_follow_runtime_and_live_suite_evidence(monkeypatch, late_artifact, field, signer):
    rollout, artifacts = evidence()
    earlier = (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()
    for key in ("ci", "golden", "final_runtime_readbacks", "schema", "worker", *day10.PROOFS):
        artifacts[key]["verified_at"] = earlier
    for key in ("model", "quality"):
        artifacts[key]["generated_at"] = earlier
    artifacts[late_artifact][field] = NOW
    artifacts["approval"][signer]["verified_at"] = earlier
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
    assert result["pilot_authorization_claim"] is None
    assert result["pilot_activated"] is False
    artifacts["approval"][signer]["verified_at"] = NOW
    assert decision(monkeypatch, rollout, artifacts)["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT"


@pytest.mark.parametrize("kind", ["model", "quality"])
@pytest.mark.parametrize("stamp", [None, "bad-date", "2026-11-12T00:00:00", "2999-01-01T00:00:00Z"])
def test_final_signoff_requires_valid_original_live_suite_generation_time(monkeypatch, kind, stamp):
    rollout, artifacts = evidence()
    if stamp is None:
        artifacts[kind].pop("generated_at")
    else:
        artifacts[kind]["generated_at"] = stamp
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]
    assert result["pilot_authorization_claim"] is None


def test_final_runtime_cannot_qualify_legacy_queue_less_identity():
    rollout, artifacts = evidence()
    first = artifacts["day9_first_run"]
    final = artifacts["final_runtime_readbacks"]
    first["candidate_identity"].pop("task_queue", None)
    for role in ("api", "worker"):
        original = first["candidate_readbacks"][role]
        original.pop("task_queue", None)
        original["readback_sha256"] = day10.canonical_sha256({
            k: v for k, v in original.items() if k != "readback_sha256"
        })
        first["candidate_identity"][f"{role}_readback_sha256"] = original["readback_sha256"]
    final["readbacks"] = deepcopy(first["candidate_readbacks"])
    assert not day10.final_runtime_matches_frozen_day9(
        first, final, artifacts["api"], artifacts["worker"], artifacts["schema"],
        artifacts["model"], artifacts["quality"], rollout["capabilities"], RELEASE, REV, HASH,
    )


@pytest.mark.parametrize("role", ["api", "worker"])
def test_final_observed_queue_drift_is_not_qualifying(monkeypatch, role):
    rollout, artifacts = evidence()
    row = artifacts["final_runtime_readbacks"]["readbacks"][role]
    row["task_queue"] = "synthetic-other-queue"
    row["readback_sha256"] = day10.canonical_sha256({
        k: v for k, v in row.items() if k != "readback_sha256"
    })
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "SOURCE_ONLY"
    assert "final_runtime_matches_frozen_day9_identity" in result["blockers"]
    assert result["pilot_activated"] is False


def test_day10_rejects_sli_without_original_scheduled_snapshot(monkeypatch):
    rollout, artifacts = evidence()
    artifacts["sli_evidence"]["report"]["provenance"].pop("scheduled_observations_sha256", None)
    result = decision(monkeypatch, rollout, artifacts)
    assert "reviewed_candidate_sli_evidence" in result["blockers"]
    assert result["pilot_activated"] is False


@pytest.mark.parametrize("mutation", ["unbound", "missing", "revision", "rollout",
                                      "release", "reversed", "future", "no-time"])
def test_day10_rejects_stale_or_unbound_canonical_staging_receipts(monkeypatch, mutation):
    rollout, artifacts = evidence()
    staging = artifacts["staging"] = _synthetic_staging_records(rollout)
    row = staging["identity"]
    if mutation == "unbound":
        staging["identity"] = {"status": "passed", "evidence": "older generic summary"}
    elif mutation == "missing":
        staging.pop("identity")
    elif mutation == "revision":
        row["source_revision"] = "f" * 40
    elif mutation == "rollout":
        row["rollout_manifest_sha256"] = "f" * 64
    elif mutation == "release":
        row["release_id"] = "previous-release"
    elif mutation == "reversed":
        row["exercise_started_at"] = (datetime.fromisoformat(NOW) + timedelta(seconds=1)).isoformat()
    elif mutation == "future":
        row["verified_at"] = "2099-01-01T00:00:00Z"
    else:
        row.pop("verified_at")
    result = decision(monkeypatch, rollout, artifacts)
    assert "canonical_staging_receipts_bound_to_release" in result["blockers"]
    assert result["decision"] == "SOURCE_ONLY"
    assert result["pilot_activated"] is False


def test_stage_receipt_validation_uses_required_conditional_gate_inventory():
    rollout, artifacts = evidence()
    rollout["capabilities"]["research"] = True
    staging = _synthetic_staging_records(rollout)
    expected = datetime.fromisoformat(NOW)
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH) == expected
    staging.pop("research")
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH) is None
    rollout["capabilities"]["research"] = False
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH) == expected


def test_day10_signoff_cannot_precede_required_staging_review(monkeypatch):
    rollout, artifacts = evidence()
    receipt = artifacts["staging"]["cohort_admission"]
    receipt["verified_at"] = (datetime.fromisoformat(NOW) + timedelta(microseconds=1)).isoformat()
    result = decision(monkeypatch, rollout, artifacts)
    assert result["decision"] == "STAGING_ONLY"
    assert result["blockers"] == ["separate_founder_and_C_pilot_authorization"]


def test_legacy_staging_badges_do_not_qualify_an_exact_release():
    from scripts.staging_gate import evaluate_required

    rollout, artifacts = evidence()
    staging = {**artifacts["staging"], "model": {"status": "passed", "evidence": "legacy"},
               "quality": {"status": "passed", "evidence": "legacy"}}
    staging["backup_restore"] = {"status": "passed", "evidence": "previous release restore"}
    assert evaluate_required(staging)["decision"] == "GO"  # historical status-only reader
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH) is None


def test_required_artifact_report_time_is_included_in_staging_review():
    rollout, artifacts = evidence()
    rollout["capabilities"]["artifact_services"] = True
    staging = _synthetic_staging_records(rollout)
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH) is None
    # The canonical gate separately authenticates the artifact-report contract.
    artifact = {**proof(), "generated_at": (datetime.fromisoformat(NOW) + timedelta(microseconds=1)).isoformat()}
    assert day10.canonical_staging_verified_at(staging, rollout, RELEASE, REV, HASH,
                                               artifact_quality=artifact) == datetime.fromisoformat(artifact["generated_at"])


@pytest.mark.parametrize("variant", [
    "valid", "optional-ci-policy", "missing-check", "untrusted-publisher",
    "bypass", "unresolved-threads",
])
def test_legacy_native_receipt_consumer_keeps_original_proof_contract(variant):
    """Exercise this consumer without unrelated capacity/application fixtures."""
    native = _synthetic_native_governance()
    rule = native["policy_snapshot"]["details"][0]
    if variant == "optional-ci-policy":
        rule["rules"] = [entry for entry in rule["rules"] if entry["type"] != "required_status_checks"]
    elif variant == "missing-check":
        rule["rules"][-1]["parameters"]["required_status_checks"].pop()
    elif variant == "untrusted-publisher":
        rule["rules"][-1]["parameters"]["required_status_checks"][0]["integration_id"] = 98765
    elif variant == "bypass":
        rule["bypass_actors"] = [{"actor_type": "User", "actor_id": 1}]
    elif variant == "unresolved-threads":
        rule["rules"][2]["parameters"]["required_review_thread_resolution"] = False
    native["policy_snapshot_sha256"] = day10.canonical_sha256(native["policy_snapshot"])
    for control in native["controls"]:
        control["policy_snapshot_sha256"] = native["policy_snapshot_sha256"]
    ci = {
        "native_governance": native,
        "verified_at": "2026-11-12T00:00:00Z",
        "workflow_run_url": "https://github.com/rumman52/Shuddho/actions/runs/9999",
    }
    assert day10.native_release_governance_ok(ci, REV) is (variant == "valid")
