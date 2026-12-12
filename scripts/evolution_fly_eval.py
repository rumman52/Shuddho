"""Read-only development comparison of Fly's persisted functional test evidence.

Only a trusted host may construct the evidence records from authorized storage.
This module checks consistency, not authenticity: it cannot authenticate a
worker, grant execution, approve a patch, or establish independent custody.
Keep it and the original case manifest outside the candidate workspace.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Collection, Sequence

from scripts.fly_stdio_profile import (
    EXECUTOR_CONTRACT, PROFILE, canonical_bytes, parse_stdio_plan, validate_stdio_receipt,
)


@dataclass(frozen=True)
class StdioRunEvidence:
    """Host-owned identity, execution policy and accepted sandbox result."""

    execution_id: str
    owner_id: str
    project_id: str
    snapshot_sha256: str
    attempt: int
    policy: dict
    result: dict


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _sha(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _validate_identity(run: StdioRunEvidence) -> None:
    _require(type(run) is StdioRunEvidence, "Trusted stored run evidence is required.")
    _require(all(type(value) is str and 0 < len(value) <= 128
                 for value in (run.execution_id, run.owner_id, run.project_id)),
             "Stored execution scope is invalid.")
    _require(_sha(run.snapshot_sha256) and type(run.attempt) is int and run.attempt >= 1,
             "Stored snapshot or attempt is invalid.")
    _require(type(run.policy) is dict and type(run.result) is dict,
             "Stored execution policy and result are required.")


def _validate_policy(policy: dict) -> dict:
    executor = policy.get("executor")
    limits = policy.get("resource_limits")
    _require(policy.get("version") == "sandbox-control-v1" and policy.get("network") == "none"
             and type(executor) is dict and executor.get("contract") == EXECUTOR_CONTRACT
             and type(limits) is dict, "A stored functional execution policy is required.")
    _require(all(type(limits.get(key)) is int and limits[key] > 0
                 for key in ("cpu_seconds", "wall_seconds", "output_bytes"))
             and limits["wall_seconds"] <= 120 and limits["cpu_seconds"] <= 120,
             "Stored functional execution limits are invalid.")
    return limits


def _validated_run(run: StdioRunEvidence, plan: dict, limits: dict) -> tuple[dict, dict]:
    result = run.result
    _require(result.get("execution_kind") == "repository_test" and result.get("test_profile") == PROFILE
             and result.get("executor_contract") == EXECUTOR_CONTRACT
             and result.get("policy_version") == run.policy["version"]
             and result.get("fly_project_id") == run.project_id
             and _sha(result.get("fly_manifest_sha256"))
             and type(result.get("fly_workspace_revision")) is int and result["fly_workspace_revision"] >= 1,
             "Stored result does not bind the functional execution scope.")
    _require(result.get("test_evidence_trust") == "trusted_stdio_supervisor"
             and result.get("output_trust") == "untrusted"
             and all(result.get(key) is True for key in ("test_result_verified", "sandbox_destroyed",
                     "network_isolated", "filesystem_isolated", "environment_sanitized")),
             "Only accepted functional supervisor evidence can be compared.")
    receipt = validate_stdio_receipt(result.get("repository_test"), plan, run.snapshot_sha256,
                                     run.attempt, limits["output_bytes"])
    exit_code, elapsed = result.get("exit_code"), result.get("elapsed_ms")
    _require(type(exit_code) is int and -255 <= exit_code <= 255
             and (exit_code == 0) == (receipt["outcome"] == "passed")
             and type(elapsed) is int and sum(row["elapsed_ms"] for row in receipt["cases"]) <= elapsed
             <= limits["wall_seconds"] * 1000, "Stored completion contradicts the functional receipt.")
    summary = {"execution_id": run.execution_id, "snapshot_sha256": run.snapshot_sha256,
               "attempt": run.attempt, "workspace_revision": result["fly_workspace_revision"],
               "workspace_manifest_sha256": result["fly_manifest_sha256"], "receipt_sha256": _digest(receipt),
               "passed_cases": sum(row["passed"] for row in receipt["cases"]),
               "failed_case_ids": [row["id"] for row in receipt["cases"] if not row["passed"]],
               "metrics": {"elapsed_ms": elapsed, "model_tokens": None, "measured_cost": None,
                           "tool_calls": None, "retries": None, "human_language_quality": None}}
    return receipt, summary


def compare_stdio_candidates(*, manifest: bytes | str, paths: Collection[str], manifest_path: str,
                             baseline: StdioRunEvidence, candidates: Sequence[StdioRunEvidence]) -> dict:
    """Compare one or two distinct candidates under the same original oracle.

    The trusted caller supplies the original manifest bytes and accepted run
    records; never derive either from candidate output. A functional improvement
    is development evidence only. Separate review, security and release checks
    remain mandatory. This function performs no I/O or state mutation.
    """
    _require(type(candidates) in (list, tuple) and 1 <= len(candidates) <= 2,
             "Compare one or two candidates per experiment.")
    for run in (baseline, *candidates):
        _validate_identity(run)
    limits = _validate_policy(baseline.policy)
    policy_bytes = canonical_bytes(baseline.policy)
    plan = parse_stdio_plan(manifest, paths, manifest_path, cpu_seconds=limits["cpu_seconds"])
    baseline_receipt, baseline_summary = _validated_run(baseline, plan, limits)
    execution_ids, snapshots = {baseline.execution_id}, {baseline.snapshot_sha256}
    comparisons = []
    for candidate in candidates:
        _require((candidate.owner_id, candidate.project_id) == (baseline.owner_id, baseline.project_id)
                 and canonical_bytes(candidate.policy) == policy_bytes,
                 "Candidate must use the same authorized project and execution policy.")
        _require(candidate.execution_id not in execution_ids and candidate.snapshot_sha256 not in snapshots,
                 "Baseline and candidates require distinct stored executions and snapshots.")
        execution_ids.add(candidate.execution_id)
        snapshots.add(candidate.snapshot_sha256)
        receipt, summary = _validated_run(candidate, plan, limits)
        improved, regressed = [], []
        for before, after in zip(baseline_receipt["cases"], receipt["cases"]):
            if before["passed"] and not after["passed"]:
                regressed.append(before["id"])
            elif not before["passed"] and after["passed"]:
                improved.append(before["id"])
        disposition = ("regression" if regressed else "no_improvement" if not improved else
                       "remaining_failures" if summary["failed_case_ids"] else "functional_improvement")
        comparisons.append({**summary, "improved_case_ids": improved, "regressed_case_ids": regressed,
                            "disposition": disposition})
    return {"version": 1, "scope": "development_only", "profile": PROFILE,
            "plan_sha256": plan["plan_sha256"], "case_manifest_sha256": plan["case_manifest_sha256"],
            "policy_sha256": hashlib.sha256(policy_bytes).hexdigest(), "baseline": baseline_summary,
            "candidates": comparisons, "review_required": True, "publication_authorized": False}
