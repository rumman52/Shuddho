"""Shared consistency validation of the existing protected-main native CI receipt.

This is not live GitHub authentication, native governance authority or release authorization.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from services.coworker.runtime_identity import canonical_sha256

REQUIRED_DAY9_CI = {
    "test-and-build", "Frontend tests and builds", "coworker", "browser-qualification",
    "PostgreSQL 18 staging compatibility", "governance-audit", "ci-merge-gate",
}
DIGEST = re.compile(r"^[0-9a-f]{64}$")
CI_RUN_URL = re.compile(
    r"https://github\.com/(?i:rumman52/shuddho)/actions/runs/([1-9][0-9]*)"
    r"(?:/attempts/([1-9][0-9]*))?/?"
)


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        stamp = stamp.astimezone(timezone.utc)
        return stamp if stamp <= datetime.now(timezone.utc) else None
    except (ValueError, OverflowError):
        return None


def native_final_ci_ok(ci: object, release: str, revision: str, digest: str) -> bool:
    """Verify original native CI observations, not a self-asserted status map.

    This checks consistency of the retained readbacks. Authentication of the
    actual GitHub observations and independent native-rule controls remains
    the release operator's responsibility.
    """
    if (not isinstance(ci, dict) or ci.get("release_id") != release
            or ci.get("source_revision") != revision or ci.get("rollout_manifest_sha256") != digest
            or ci.get("status") != "passed" or timestamp(ci.get("verified_at")) is None):
        return False
    reference = ci.get("workflow_run_url")
    requested = CI_RUN_URL.fullmatch(reference) if isinstance(reference, str) else None
    snapshot = ci.get("native_ci_observations")
    observed_hash = ci.get("native_ci_observations_sha256")
    if (requested is None or not isinstance(snapshot, dict)
            or set(snapshot) != {"branch", "workflow", "run", "jobs"}
            or not isinstance(observed_hash, str) or DIGEST.fullmatch(observed_hash) is None
            or ci.get("evidence_ref") != "sha256:" + observed_hash
            or ci.get("required_checks") != dict.fromkeys(REQUIRED_DAY9_CI, "success")):
        return False
    try:
        if canonical_sha256(snapshot) != observed_hash:
            return False
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False
    branch, workflow, run, jobs = (snapshot[key] for key in ("branch", "workflow", "run", "jobs"))
    if (not isinstance(branch, dict) or set(branch) != {"name", "protected", "source_revision"}
            or branch["name"] != "main" or branch["protected"] is not True or branch["source_revision"] != revision
            or not isinstance(workflow, dict) or set(workflow) != {"id", "name", "path", "state"}
            or type(workflow["id"]) is not int or workflow["id"] < 1
            or workflow["name"] != "CI" or workflow["path"] != ".github/workflows/ci.yml"
            or workflow["state"] != "active"):
        return False
    run_fields = {"id", "run_attempt", "workflow_id", "name", "path", "head_sha", "head_branch",
                  "event", "status", "conclusion", "created_at", "run_started_at", "updated_at", "html_url",
                  "repository_id", "repository"}
    if (not isinstance(run, dict) or set(run) != run_fields
            or type(run["id"]) is not int or str(run["id"]) != requested.group(1)
            or type(run["run_attempt"]) is not int or run["run_attempt"] < 1
            or (requested.group(2) is not None and str(run["run_attempt"]) != requested.group(2))
            or type(run["workflow_id"]) is not int or run["workflow_id"] != workflow["id"]
            or run["name"] != workflow["name"] or run["path"] != workflow["path"]
            or run["head_sha"] != revision or run["head_branch"] != "main" or run["event"] != "push"
            or run["status"] != "completed" or run["conclusion"] != "success"
            or type(run["repository_id"]) is not int or run["repository_id"] != 1178653125
            or run["repository"] != "rumman52/Shuddho"
            or run["html_url"] != "https://github.com/rumman52/Shuddho/actions/runs/" + requested.group(1)):
        return False
    created, started, updated, verified, exercise_started = (
        timestamp(run["created_at"]), timestamp(run["run_started_at"]), timestamp(run["updated_at"]),
        timestamp(ci.get("verified_at")), timestamp(ci.get("exercise_started_at")),
    )
    if (None in (created, started, updated, verified, exercise_started)
            or not created <= started <= updated <= verified or started != exercise_started
            or not isinstance(jobs, list) or not 1 <= len(jobs) <= 100):
        return False
    fields = {"id", "run_id", "head_sha", "name", "status", "conclusion", "started_at", "completed_at"}
    seen_names, seen_ids, timing = set(), set(), {}
    for row in jobs:
        if (not isinstance(row, dict) or set(row) not in (fields, fields | {"run_attempt"})
                or type(row["id"]) is not int or row["id"] < 1 or row["id"] in seen_ids
                or not isinstance(row["name"], str) or not row["name"] or row["name"] in seen_names
                or type(row["run_id"]) is not int or row["run_id"] != run["id"] or row["head_sha"] != revision
                or ("run_attempt" in row and (type(row["run_attempt"]) is not int or row["run_attempt"] != run["run_attempt"]))
                or row["status"] != "completed"):
            return False
        name = row["name"]
        if name in REQUIRED_DAY9_CI:
            job_start, job_end = timestamp(row["started_at"]), timestamp(row["completed_at"])
            if (row["conclusion"] != "success" or job_start is None or job_end is None
                    or not started <= job_start <= job_end <= updated):
                return False
            timing[name] = (job_start, job_end)
        elif row["conclusion"] not in ("success", "skipped"):
            return False
        seen_names.add(name)
        seen_ids.add(row["id"])
    if set(timing) != REQUIRED_DAY9_CI:
        return False
    gate_start = timing["ci-merge-gate"][0]
    return all(end <= gate_start for name, (_, end) in timing.items() if name != "ci-merge-gate")
