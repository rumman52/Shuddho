"""Validate current-main identity for manually dispatched PA-10 staging work.

CI results are informational and are not a source-entry prerequisite. This
read-only guard does not replace native branch protection, staging approvals,
or an operated release qualification.
"""
from __future__ import annotations

import argparse
import json
import os
import re

from scripts.main_protection_audit import GovernanceAuditError, _get_json, inspect_repository

REPOSITORY = "rumman52/Shuddho"


class SourceGateError(ValueError):
    """The dispatched source does not match the protected current-main identity."""


def require_current_main(branch: object, sha: str, *, require_protected: bool = True) -> str:
    """Return the exact current-main SHA without inspecting CI runs or jobs."""
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        raise SourceGateError("invalid source SHA")
    if not isinstance(branch, dict) or branch.get("name") != "main":
        raise SourceGateError("main branch identity could not be confirmed")
    commit = branch.get("commit")
    if not isinstance(commit, dict) or commit.get("sha") != sha:
        raise SourceGateError("dispatched revision is not the current main head")
    if require_protected and branch.get("protected") is not True:
        raise SourceGateError("native main branch protection is not enabled")
    return sha


def inspect_source(repository: str, sha: str, token: str, *, source_only: bool = False) -> tuple[int | None, str]:
    if (
        repository != REPOSITORY
        or not isinstance(sha, str)
        or re.fullmatch(r"[0-9a-f]{40}", sha) is None
        or not token
    ):
        raise SourceGateError("invalid repository, source SHA, or missing GitHub token")
    # Workflows with a separate privileged audit need only Contents: read here.
    # No Actions lookup means failed, pending, missing or unavailable CI cannot
    # turn into an implicit staging prerequisite.
    rule_id = None if source_only else inspect_repository(repository, token)
    branch = _get_json(f"https://api.github.com/repos/{REPOSITORY}/branches/main", token)
    return rule_id, require_current_main(branch, sha, require_protected=not source_only)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument(
        "--source-only", action="store_true",
        help="Validate current-main identity only; keep any separate live ruleset audit in the caller.",
    )
    # Preserve older automation invocations without retaining a CI requirement.
    parser.add_argument("--ci-only", dest="source_only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        rule_id, source_sha = inspect_source(
            args.repository, args.sha, os.getenv("GITHUB_TOKEN", ""), source_only=args.source_only,
        )
    except (SourceGateError, GovernanceAuditError) as exc:
        parser.exit(1, f"PA-10 source entry gate BLOCKED: {exc}\n")
    print(json.dumps({
        "status": "source_preflight_only", "ruleset_id": rule_id, "source_sha": source_sha,
        "ci_required": False, "ci_evaluated": False,
        "staging_qualified": False, "production_qualified": False,
    }))


if __name__ == "__main__":
    main()
