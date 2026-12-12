"""Development-only comparison; synthetic persisted evidence, not worker qualification."""
from copy import deepcopy
from dataclasses import replace
import hashlib

import pytest

from scripts.fly_stdio_profile import EXECUTOR_CONTRACT, PROFILE, canonical_bytes, parse_stdio_plan


PATHS = ("main.py", "cases.json")
MANIFEST = canonical_bytes({"version": 1, "profile": PROFILE, "entrypoint": "main.py", "cases": [
    {"id": "bn", "stdin": "Bangla", "expected_stdout": "\u09ac\u09be\u0982\u09b2\u09be"},
    {"id": "en", "stdin": "English", "expected_stdout": "English"},
    {"id": "mixed", "stdin": "Mixed", "expected_stdout": "\u09ac\u09be\u0982\u09b2\u09be English"},
]})
PLAN = parse_stdio_plan(MANIFEST, PATHS, "cases.json", cpu_seconds=5)
POLICY = {"version": "sandbox-control-v1", "network": "none", "executor": {"contract": EXECUTOR_CONTRACT},
          "resource_limits": {"cpu_seconds": 5, "wall_seconds": 10, "output_bytes": 65536}}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def make_run(number, passed):
    from scripts.evolution_fly_eval import StdioRunEvidence

    snapshot = digest(str(number).encode())
    rows = []
    for case, ok in zip(PLAN["cases"], passed):
        actual = (case["expected_stdout"] if ok else "incorrect").encode()
        rows.append({"id": case["id"], "exit_code": 0, "stdout_bytes": len(actual),
                     "stdout_sha256": digest(actual), "stderr_bytes": 0, "stderr_sha256": digest(b""),
                     "elapsed_ms": 10, "passed": ok})
    failures = passed.count(False)
    receipt = {"version": 2, "profile": PROFILE, "tests_run": 3, "failures": failures,
               "errors": 0, "skipped": 0, "outcome": "failed" if failures else "passed",
               "declared_cases": 3, "snapshot_sha256": snapshot, "attempt": 1, "cases": rows,
               **{key: PLAN[key] for key in ("case_manifest_path", "case_manifest_sha256", "plan_sha256", "entrypoint")}}
    result = {"execution_kind": "repository_test", "test_profile": PROFILE,
              "executor_contract": EXECUTOR_CONTRACT, "policy_version": POLICY["version"],
              "fly_project_id": "project", "fly_workspace_revision": number,
              "fly_manifest_sha256": digest(f"manifest-{number}".encode()),
              "test_result_verified": True, "test_evidence_trust": "trusted_stdio_supervisor",
              "sandbox_destroyed": True, "network_isolated": True, "filesystem_isolated": True,
              "environment_sanitized": True, "output_trust": "untrusted", "exit_code": int(bool(failures)),
              "elapsed_ms": 40, "repository_test": receipt, "stdout": "private diagnostic"}
    return StdioRunEvidence(f"run-{number}", "owner", "project", snapshot, 1, deepcopy(POLICY), result)


def compare(baseline, *candidates, manifest=MANIFEST):
    from scripts.evolution_fly_eval import compare_stdio_candidates

    return compare_stdio_candidates(manifest=manifest, paths=PATHS, manifest_path="cases.json",
                                    baseline=baseline, candidates=candidates)


def test_accepts_functional_fix_and_rejects_higher_aggregate_with_language_regression():
    baseline = make_run(1, [True, False, False])
    fixed = make_run(2, [True, True, True])
    regressing = make_run(3, [False, True, True])
    original = deepcopy((baseline, fixed, regressing))
    report = compare(baseline, fixed, regressing)
    good, bad = report["candidates"]
    assert good["disposition"] == "functional_improvement"
    assert good["improved_case_ids"] == ["en", "mixed"]
    assert bad["disposition"] == "regression"
    assert bad["passed_cases"] == 2 > report["baseline"]["passed_cases"]
    assert bad["regressed_case_ids"] == ["bn"]
    assert report["scope"] == "development_only"
    assert report["publication_authorized"] is False
    assert good["metrics"]["model_tokens"] is None
    assert good["metrics"]["measured_cost"] is None
    assert good["metrics"]["elapsed_ms"] == 40
    assert b"private diagnostic" not in canonical_bytes(report)
    assert (baseline, fixed, regressing) == original


@pytest.mark.parametrize("passed, disposition", [
    ([True, False, False], "no_improvement"),
    ([True, True, False], "remaining_failures"),
])
def test_does_not_promote_unchanged_or_partial_candidate(passed, disposition):
    report = compare(make_run(1, [True, False, False]), make_run(2, passed))
    assert report["candidates"][0]["disposition"] == disposition


def test_all_passing_baseline_does_not_invent_improvement():
    report = compare(make_run(1, [True] * 3), make_run(2, [True] * 3))
    assert report["candidates"][0]["disposition"] == "no_improvement"


@pytest.mark.parametrize("field, value", [
    ("test_result_verified", False), ("test_result_verified", 1),
    ("test_evidence_trust", "untrusted_framework_report"),
    ("executor_contract", "bwrap-python311-unittest-v2"),
    ("network_isolated", False), ("sandbox_destroyed", False),
    ("fly_project_id", "other-project"), ("exit_code", 1), ("exit_code", False),
    ("elapsed_ms", 29), ("elapsed_ms", 10001),
])
def test_rejects_unverified_or_inconsistent_host_evidence(field, value):
    baseline = make_run(1, [True, False, False])
    candidate = make_run(2, [True] * 3)
    candidate.result[field] = value
    with pytest.raises(ValueError):
        compare(baseline, candidate)


@pytest.mark.parametrize("mutation", ["plan", "snapshot", "attempt", "pass", "inventory", "count"])
def test_revalidates_unchanged_oracle_instead_of_claimed_result(mutation):
    baseline = make_run(1, [True, False, False])
    candidate = make_run(2, [True] * 3)
    receipt = candidate.result["repository_test"]
    if mutation == "plan":
        receipt["case_manifest_sha256"] = "0" * 64
    elif mutation == "snapshot":
        receipt["snapshot_sha256"] = baseline.snapshot_sha256
    elif mutation == "attempt":
        receipt["attempt"] = 2
    elif mutation == "pass":
        receipt["cases"][0]["stdout_sha256"] = digest(b"wrong")
    elif mutation == "inventory":
        receipt["cases"].reverse()
    else:
        receipt["tests_run"] = 2
    with pytest.raises(ValueError):
        compare(baseline, candidate)


def test_rejects_changed_original_manifest_even_if_semantics_match():
    with pytest.raises(ValueError):
        compare(make_run(1, [True, False, False]), make_run(2, [True] * 3), manifest=MANIFEST + b"\n")


@pytest.mark.parametrize("field, value", [("owner_id", "other-owner"), ("project_id", "other-project"),
                                         ("execution_id", "run-1"), ("snapshot_sha256", digest(b"1"))])
def test_rejects_scope_or_identity_replay(field, value):
    with pytest.raises(ValueError):
        compare(make_run(1, [True, False, False]), replace(make_run(2, [True] * 3), **{field: value}))


def test_rejects_policy_drift_and_unbounded_candidates():
    baseline = make_run(1, [True, False, False])
    fixed = make_run(2, [True] * 3)
    policy = deepcopy(fixed.policy)
    policy["resource_limits"]["cpu_seconds"] = 6
    with pytest.raises(ValueError):
        compare(baseline, replace(fixed, policy=policy))
    with pytest.raises(ValueError):
        compare(baseline)
    with pytest.raises(ValueError):
        compare(baseline, fixed, make_run(3, [True] * 3), make_run(4, [True] * 3))
    with pytest.raises(ValueError):
        compare(baseline, fixed, fixed)
