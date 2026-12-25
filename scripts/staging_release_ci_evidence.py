"""Collect read-only, exact-current-main CI evidence for the Day 10 staging gate.

GitHub Actions job success is not independent native governance or release
authorization. This collector performs only GET requests to the pinned repository.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

import httpx

from scripts.cohort_release_gate import validate_rollout
from scripts.pr_ci_reuse import CI_PATH
from scripts.native_ci_receipt import REQUIRED_DAY9_CI
from scripts.staging_release_evidence import (
    StagingReleaseEvidenceError, _read_rollout_manifest, parse_time,
    passed as release_passed, require_revision, write_private_json,
)
from scripts.staging_release_freeze import (
    RUNTIME_CAPABILITY_KEYS, StagingReleaseFreezeError, json_object,
)
from services.coworker.runtime_identity import canonical_sha256

REPOSITORY = "rumman52/Shuddho"
REPOSITORY_ID = 1178653125
API_ORIGIN = "https://api.github.com"
ROOT = "/repos/" + REPOSITORY
MAX_JOB_COUNT = 100


class CIReceiptError(ValueError):
    """Missing, inconsistent or stale native CI observations."""


def read_native_json(client: httpx.Client, path: str) -> dict:
    if str(client.base_url).rstrip("/") != API_ORIGIN or not path.startswith(ROOT + "/"):
        raise CIReceiptError("GitHub CI collection requires the pinned repository API.")
    try:
        with client.stream("GET", path, headers={"Accept-Encoding": "identity"}) as response:
            return json_object(response, "GitHub CI evidence")
    except (StagingReleaseFreezeError, httpx.HTTPError):
        raise CIReceiptError("GitHub CI evidence could not be read.") from None


def repository_matches(value: object) -> bool:
    return (isinstance(value, dict) and type(value.get("id")) is int
            and value["id"] == REPOSITORY_ID and value.get("full_name") == REPOSITORY)


def branch_identity(branch: dict, revision: str) -> dict:
    commit = branch.get("commit")
    if (branch.get("name") != "main" or branch.get("protected") is not True
            or not isinstance(commit, dict) or commit.get("sha") != revision):
        raise CIReceiptError("Protected main no longer identifies the reviewed candidate.")
    return {"name": "main", "protected": True, "source_revision": revision}


def workflow_identity(workflow: dict) -> dict:
    if (type(workflow.get("id")) is not int or workflow["id"] < 1
            or workflow.get("name") != "CI" or workflow.get("path") != CI_PATH
            or workflow.get("state") != "active"):
        raise CIReceiptError("Active canonical CI workflow identity could not be verified.")
    return {key: workflow[key] for key in ("id", "name", "path", "state")}


def run_identity(run: dict, revision: str, workflow: dict, run_id: int) -> dict:
    expected_url = f"https://github.com/{REPOSITORY}/actions/runs/{run_id}"
    if (type(run.get("id")) is not int or run["id"] != run_id
            or type(run.get("run_attempt")) is not int or run["run_attempt"] < 1
            or type(run.get("workflow_id")) is not int or run["workflow_id"] != workflow["id"]
            or run.get("name") != workflow["name"] or run.get("path") != workflow["path"]
            or run.get("head_sha") != revision or run.get("head_branch") != "main"
            or run.get("event") != "push" or run.get("status") != "completed"
            or run.get("conclusion") != "success" or run.get("html_url") != expected_url
            or not repository_matches(run.get("repository"))
            or not repository_matches(run.get("head_repository"))):
        raise CIReceiptError("CI run is not a successful canonical protected-main push for this exact SHA.")
    fields = ("id", "run_attempt", "workflow_id", "name", "path", "head_sha", "head_branch",
              "event", "status", "conclusion", "created_at", "run_started_at", "updated_at", "html_url")
    return {**{key: run.get(key) for key in fields}, "repository_id": REPOSITORY_ID, "repository": REPOSITORY}


def job_observations(value: dict, run: dict, observed_at: datetime) -> list[dict]:
    jobs = value.get("jobs")
    total = value.get("total_count")
    if (not isinstance(jobs, list) or type(total) is not int or total != len(jobs)
            or not 1 <= total <= MAX_JOB_COUNT):
        raise CIReceiptError("CI attempt job list is missing, truncated or outside its bound.")
    try:
        created = parse_time(run.get("created_at"), "run creation")
        started = parse_time(run.get("run_started_at"), "run start")
        updated = parse_time(run.get("updated_at"), "run update")
        if not created <= started <= updated <= observed_at:
            raise CIReceiptError("CI run chronology is invalid.")
        observed = {}
        ids = set()
        timing = {}
        for row in jobs:
            if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                    or not row["name"] or row["name"] in observed
                    or type(row.get("id")) is not int or row["id"] < 1 or row["id"] in ids
                    or type(row.get("run_id")) is not int or row["run_id"] != run["id"]
                    or row.get("head_sha") != run["head_sha"]
                    or ("run_attempt" in row and (type(row["run_attempt"]) is not int
                                                  or row["run_attempt"] != run["run_attempt"]))
                    or ("head_branch" in row and row["head_branch"] != "main")
                    or ("workflow_name" in row and row["workflow_name"] != "CI")
                    or row.get("status") != "completed"):
                raise CIReceiptError("CI job is missing, duplicated or tied to a different attempt/revision.")
            name = row["name"]
            if name in REQUIRED_DAY9_CI:
                if row.get("conclusion") != "success":
                    raise CIReceiptError("Required CI job did not pass: " + name)
                job_start = parse_time(row.get("started_at"), "job start")
                job_end = parse_time(row.get("completed_at"), "job completion")
                if not started <= job_start <= job_end <= updated:
                    raise CIReceiptError("Required CI job chronology is invalid.")
                timing[name] = (job_start, job_end)
            elif row.get("conclusion") not in {"success", "skipped"}:
                raise CIReceiptError("Additional CI job did not finish successfully.")
            observed[name] = {key: row.get(key) for key in (
                "id", "run_id", "head_sha", "name", "status", "conclusion", "started_at", "completed_at",
            )}
            # The endpoint is already attempt-specific. Some API responses
            # omit the optional job run_attempt field; preserve it if supplied.
            if "run_attempt" in row:
                observed[name]["run_attempt"] = row["run_attempt"]
            ids.add(row["id"])
        if set(timing) != REQUIRED_DAY9_CI:
            raise CIReceiptError("Required CI job evidence is incomplete.")
        gate_start = timing["ci-merge-gate"][0]
        if any(end > gate_start for name, (_, end) in timing.items() if name != "ci-merge-gate"):
            raise CIReceiptError("CI merge gate preceded its mandatory job completions.")
        return [observed[name] for name in sorted(observed)]
    except StagingReleaseEvidenceError:
        raise CIReceiptError("CI run or job has an invalid timestamp.") from None


def build_release_ci_receipt(client: httpx.Client, context: dict, run_id: int, *,
                             now: datetime | None = None) -> dict:
    if type(run_id) is not int or run_id < 1:
        raise CIReceiptError("A positive exact Actions run ID is required.")
    try:
        revision = require_revision(context.get("source_revision"))
    except StagingReleaseEvidenceError:
        raise CIReceiptError("A full reviewed source revision is required.") from None
    branch = branch_identity(read_native_json(client, ROOT + "/branches/main"), revision)
    workflow = workflow_identity(read_native_json(client, ROOT + "/actions/workflows/ci.yml"))
    path = ROOT + f"/actions/runs/{run_id}"
    run = run_identity(read_native_json(client, path), revision, workflow, run_id)
    raw_jobs = read_native_json(client, path + f"/attempts/{run['run_attempt']}/jobs?per_page={MAX_JOB_COUNT}")
    after_run = run_identity(read_native_json(client, path), revision, workflow, run_id)
    after_branch = branch_identity(read_native_json(client, ROOT + "/branches/main"), revision)
    if after_run != run or after_branch != branch:
        raise CIReceiptError("Main or the CI attempt changed during collection.")
    observed_at = now or datetime.now(timezone.utc)
    jobs = job_observations(raw_jobs, run, observed_at)
    # Preserve the exact non-secret projected native observations rather than
    # a manually constructed success map or copied unverifiable URL.
    snapshot = {"branch": branch, "workflow": workflow, "run": run, "jobs": jobs}
    snapshot_hash = canonical_sha256(snapshot)
    evidence = "Exact current protected-main push, canonical CI attempt and seven required job successes."
    try:
        return {
            **release_passed(evidence, {**context, "exercise_started_at": run["run_started_at"]}, now=observed_at),
            "evidence_ref": "sha256:" + snapshot_hash,
            "workflow_run_url": run["html_url"],
            "required_checks": dict.fromkeys(sorted(REQUIRED_DAY9_CI), "success"),
            "native_ci_observations": snapshot,
            "native_ci_observations_sha256": snapshot_hash,
            "native_governance_verified": False,
        }
    except StagingReleaseEvidenceError:
        raise CIReceiptError("Release evidence chronology could not be established.") from None


def release_inputs(path: Path, revision: str) -> dict:
    rollout, digest = _read_rollout_manifest(path)
    if (not isinstance(rollout, dict) or validate_rollout(rollout, max_cohort_users=10)
            or not 5 <= rollout["cohort"]["max_users"] <= 10
            or set(rollout["capabilities"]) != RUNTIME_CAPABILITY_KEYS):
        raise CIReceiptError("CI evidence requires the exact reviewed Day 10 rollout.")
    return {"release_id": rollout["release_id"], "source_revision": require_revision(revision),
            "rollout_manifest_sha256": digest}


def main() -> int:
    from scripts.staging_pa10_scheduled_profile import (
        ScheduledProfileProbeFailure, require_publishable_evidence_path,
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollout", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--base-evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New private canonical staging evidence JSON.")
    parser.add_argument("--ci-output", type=Path, help="Optional separate Day 10 CI receipt (no native governance proof).")
    args = parser.parse_args()
    try:
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise CIReceiptError("Read-only GitHub token is required for native evidence collection.")
        context = release_inputs(args.rollout, args.source_revision)
        if args.ci_output is not None and args.ci_output.resolve() == args.output.resolve():
            raise CIReceiptError("Staging and standalone CI outputs must be distinct fresh files.")
        require_publishable_evidence_path(args.output)
        if args.ci_output is not None:
            require_publishable_evidence_path(args.ci_output)
        base = {}
        if args.base_evidence is not None:
            base, _ = _read_rollout_manifest(args.base_evidence)
            if not isinstance(base, dict):
                raise CIReceiptError("Base staging evidence must be a JSON object.")
        with httpx.Client(base_url=API_ORIGIN, follow_redirects=False, trust_env=False, timeout=20, headers={
            "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "shuddho-release-ci-readonly",
        }) as client:
            receipt = build_release_ci_receipt(client, context, args.run_id)
        if args.ci_output is not None:
            write_private_json(args.ci_output, receipt)
        write_private_json(args.output, {**base, "ci": receipt})
    except (CIReceiptError, StagingReleaseEvidenceError, ScheduledProfileProbeFailure, OSError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
        return 1
    print(json.dumps({"status": "passed", "written": str(args.output),
                      "native_governance_verified": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
