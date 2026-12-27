"""Read-only V-01 configuration audit for Shuddho's default branch.

The restored native policy requires all three pinned GitHub Actions checks.
This read-only inspection also checks PR, deletion, history and no-bypass safeguards; it does not prove
effective native merge enforcement or establish release qualification.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAIN_CI_CHECKS = frozenset({"test-and-build"})
CHECKS = MAIN_CI_CHECKS | {"coworker", "ci-merge-gate"}


class GovernanceAuditError(ValueError):
    """Governance configuration missing, inconsistent or not inspectable."""


def _targets_main(rule: dict) -> bool:
    if not isinstance(rule, dict):
        return False
    if rule.get("target") != "branch" or rule.get("enforcement") != "active":
        return False
    conditions = rule.get("conditions")
    if not isinstance(conditions, dict):
        return False
    refs = conditions.get("ref_name")
    if not isinstance(refs, dict):
        return False
    includes, excludes = refs.get("include"), refs.get("exclude")
    if not isinstance(includes, list) or not isinstance(excludes, list):
        return False
    # Explicit main/default-branch targeting only; unreviewed glob semantics
    # are not accepted as sufficient evidence for production qualification.
    if not any(x in ("refs/heads/main", "~DEFAULT_BRANCH") for x in includes):
        return False
    # Even a non-literal exclusion can be a branch-matching glob. Only an
    # empty exclusion list proves main is not exempt from this ruleset.
    return not excludes



def _may_target_main(rule: object) -> bool:
    """Conservatively detect overlapping policies that could add CI requirements."""
    if (
        not isinstance(rule, dict)
        or rule.get("target") != "branch"
        or rule.get("enforcement") != "active"
    ):
        return False
    conditions = rule.get("conditions")
    refs = conditions.get("ref_name") if isinstance(conditions, dict) else None
    if not isinstance(refs, dict):
        return True
    includes, excludes = refs.get("include"), refs.get("exclude")
    if not isinstance(includes, list) or not includes or not isinstance(excludes, list):
        return True

    def matches(pattern: object) -> bool:
        return (
            not isinstance(pattern, str)
            or pattern in {"~ALL", "~DEFAULT_BRANCH"}
            or fnmatch.fnmatchcase("refs/heads/main", pattern)
        )

    if not any(matches(pattern) for pattern in includes):
        return False
    # Malformed exclusions cannot establish that main is exempt.
    if any(not isinstance(pattern, str) for pattern in excludes):
        return True
    return not any(matches(pattern) for pattern in excludes)

def _exact_main_scope(rule: dict) -> bool:
    """Require precisely one reviewed main selector for V-01 readback evidence.

    Keep _targets_main permissive for creation-policy validation and detecting
    possibly overlapping native rulesets; this is solely an audit evidence gate.
    """
    if not _targets_main(rule):
        return False
    conditions = rule.get("conditions")
    if not isinstance(conditions, dict) or set(conditions) != {"ref_name"}:
        return False
    refs = conditions.get("ref_name")
    return (
        isinstance(refs, dict)
        and set(refs) == {"include", "exclude"}
        and refs.get("include") in (["refs/heads/main"], ["~DEFAULT_BRANCH"])
        and refs.get("exclude") == []
    )


def _repository_owned_ruleset(rule: dict, repository: str) -> bool:
    """Only the inspected repository's own rule can establish V-01 ownership."""
    return (
        isinstance(rule, dict)
        and rule.get("source_type") == "Repository"
        and rule.get("source") == repository
    )


def _active_main_ruleset(rule: dict) -> bool:
    # Preserve the policy-template validator used by apply_main_ruleset:
    # creation templates have no server-assigned source/source_type fields.
    # Live provenance is checked separately by audit_governance below.
    # Missing bypass_actors is NOT equivalent to an empty bypass list.
    return _targets_main(rule) and rule.get("bypass_actors") == []


def _review_settings_valid(parameters: dict, dismiss_key: str = "dismiss_stale_reviews_on_push") -> bool:
    """Accept the previous required-review policy during the optional-review rollout."""
    count = parameters.get("required_approving_review_count")
    if type(count) is not int or count < 0:
        return False
    last_push = parameters.get("require_last_push_approval")
    dismiss_stale = parameters.get(dismiss_key)
    if count == 0:
        return last_push is False and type(dismiss_stale) is bool
    return last_push is True and dismiss_stale is True



def _original_check_policy_valid(parameters: object, *, ruleset: bool = True) -> bool:
    """Require all restored checks, rejecting duplicate or untrusted status rows."""
    if not isinstance(parameters, dict):
        return False
    strict_key = "strict_required_status_checks_policy" if ruleset else "strict"
    if parameters.get(strict_key) is not True:
        return False
    if ruleset and parameters.get("do_not_enforce_on_create") is not False:
        return False
    rows = parameters.get("required_status_checks" if ruleset else "checks")
    if not isinstance(rows, list):
        return False
    source = "integration_id" if ruleset else "app_id"
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"context", source}:
            return False
        context = row.get("context")
        if (not isinstance(context, str) or not context.strip() or context in seen
                or type(row.get(source)) is not int or row[source] != 15368):
            return False
        seen.add(context)
    if not ruleset and "contexts" in parameters:
        contexts = parameters["contexts"]
        if (not isinstance(contexts, list) or any(not isinstance(x, str) for x in contexts)
                or len(set(contexts)) != len(contexts) or not set(contexts).issubset(seen)):
            return False
    return CHECKS.issubset(seen)


def _has_required_rules(
    rule: dict, *, main_ci: bool = False, legacy_receipt: bool = False,
) -> bool:
    rules = rule.get("rules")
    if not isinstance(rules, list):
        return False
    # Reject malformed or duplicate rules instead of allowing one strong
    # version to mask a second weaker/ambiguous entry of the same type.
    # The local native-policy auditor already applies this rule; keep both
    # Day 1 governance checks consistent and fail closed.
    types = []
    for entry in rules:
        if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
            return False
        types.append(entry["type"])
    if len(set(types)) != len(types):
        return False
    if not {"deletion", "non_fast_forward", "pull_request"}.issubset(types):
        return False
    if "required_status_checks" not in types:
        return False
    if not legacy_receipt and not _original_check_policy_valid(next(
        entry.get("parameters") for entry in rules if entry["type"] == "required_status_checks"
    )):
        return False

    reviews = [
        entry.get("parameters")
        for entry in rules
        if isinstance(entry, dict) and entry.get("type") == "pull_request"
    ]

    def valid_reviews(p):
        return (
            isinstance(p, dict)
            and _review_settings_valid(p)
            and p.get("required_review_thread_resolution") is True
        )

    if legacy_receipt:
        # Existing schema-v1 release receipts retain their original meaning.
        # This path is never used for live merge/staging operating policy.
        checks = next(
            entry.get("parameters") for entry in rules
            if entry["type"] == "required_status_checks"
        )
        if (
            not isinstance(checks, dict)
            or checks.get("strict_required_status_checks_policy") is not True
            or checks.get("do_not_enforce_on_create") is not False
        ):
            return False
        rows = checks.get("required_status_checks")
        if not isinstance(rows, list):
            return False
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"context", "integration_id"}:
                return False
            context = row.get("context")
            if (
                not isinstance(context, str) or not context.strip() or context in seen
                or type(row.get("integration_id")) is not int
                or row["integration_id"] != 15368
            ):
                return False
            seen.add(context)
        if not {"test-and-build", "coworker", "ci-merge-gate"}.issubset(seen):
            return False
    return any(valid_reviews(p) for p in reviews)


def _audit_governance(
    branch: dict, rulesets: list[dict], *, repository: str = "rumman52/Shuddho",
    main_ci: bool = False, legacy_receipt: bool = False,
) -> int:
    """Inspect the selected policy without implying tested enforcement."""
    if not isinstance(branch, dict) or branch.get("name") != "main" or branch.get("protected") is not True:
        raise GovernanceAuditError("main branch protection is not confirmed")
    if not isinstance(rulesets, list):
        raise GovernanceAuditError("ruleset listing is not available")
    summary = branch.get("protection")
    classic = summary.get("required_status_checks") if isinstance(summary, dict) else None
    if not legacy_receipt and classic is not None:
        if not isinstance(classic, dict):
            raise GovernanceAuditError("classic status-check summary is malformed")
        contexts = classic.get("contexts", [])
        rows = classic.get("checks", [])
        # A disabled/empty classic status summary is normal when native
        # rulesets own enforcement. Nonempty rows must be uniquely trusted.
        if (
            not isinstance(contexts, list) or not isinstance(rows, list)
            or any(not isinstance(name, str) or not name.strip() for name in contexts)
            or len(set(contexts)) != len(contexts)
            or any(not isinstance(row, dict) or not isinstance(row.get("context"), str)
                   or not row["context"].strip() or type(row.get("app_id")) is not int
                   or row["app_id"] != 15368 for row in rows)
            or len({row["context"] for row in rows}) != len(rows)
            or not set(contexts).issubset({row["context"] for row in rows})
        ):
            raise GovernanceAuditError("classic branch protection has ambiguous or untrusted required checks")
    for item in rulesets:
        if not legacy_receipt and _may_target_main(item) and isinstance(item.get("rules"), list):
            status_rules = [
                entry for entry in item["rules"]
                if isinstance(entry, dict) and entry.get("type") == "required_status_checks"
            ]
            if len(status_rules) > 1 or any(
                not _original_check_policy_valid(entry.get("parameters")) for entry in status_rules
            ):
                raise GovernanceAuditError(
                    "main ruleset must require all restored first-party checks"
                )
    for item in rulesets:
        if (
            not _repository_owned_ruleset(item, repository)
            or not _active_main_ruleset(item)
            or not _exact_main_scope(item)
            or not _has_required_rules(item, main_ci=main_ci, legacy_receipt=legacy_receipt)
        ):
            continue
        ruleset_id = item.get("id")
        if type(ruleset_id) is int and ruleset_id > 0:
            return ruleset_id
    # A normal GITHUB_TOKEN can read the ruleset's public configuration but
    # GitHub omits bypass_actors without ruleset write access. Report the
    # missing evidence explicitly, without trusting absent data as no bypass.
    if any(
        _repository_owned_ruleset(item, repository)
        and _exact_main_scope(item)
        and _has_required_rules(item, main_ci=main_ci, legacy_receipt=legacy_receipt)
        and isinstance(item, dict)
        and item.get("bypass_actors") is None
        for item in rulesets
    ):
        raise GovernanceAuditError(
            "active main ruleset has redacted bypass_actors; the audit credential "
            "needs ruleset write access to establish that no bypass is configured"
        )
    policy = "main CI" if main_ci is True else "V-01"
    raise GovernanceAuditError(f"no enforceable main ruleset matching the {policy} minimum policy")


def audit_governance(
    branch: dict, rulesets: list[dict], *, repository: str = "rumman52/Shuddho",
    main_ci: bool = False,
) -> int:
    """Verify all restored required checks and retained branch safeguards."""
    return _audit_governance(branch, rulesets, repository=repository, main_ci=main_ci)


def audit_legacy_receipt_governance(
    branch: dict, rulesets: list[dict], *, repository: str = "rumman52/Shuddho",
) -> int:
    """Interpret existing release-receipt schema v1 without changing its claims.

    This is historical receipt validation only, not current merge/staging policy.
    A single check cannot be presented as the historical three-check proof.
    """
    return _audit_governance(branch, rulesets, repository=repository, legacy_receipt=True)


class _NoCredentialRedirect(HTTPRedirectHandler):
    """Reject all 30x rather than replay a GitHub bearer token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(url: str, token: str):
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "shuddho-v01-main-governance-audit",
        },
    )
    try:
        # urllib's default 30x handler forwards Authorization to redirects.
        # Do not follow even same-origin redirects when auditing GitHub.
        with build_opener(_NoCredentialRedirect()).open(request, timeout=20) as response:
            return json.load(response)
    except (HTTPError, URLError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "unavailable")
        raise GovernanceAuditError(f"GitHub governance data unavailable (status={code})") from exc


def inspect_repository(
    repository: str, token: str, *, ruleset_token: str | None = None, main_ci: bool = False,
) -> int:
    if (
        not isinstance(repository, str)
        or re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) is None
        or any(part in {".", ".."} for part in repository.split("/"))
        or not isinstance(token, str)
        or not token
    ):
        raise GovernanceAuditError("invalid repository or missing GitHub token")
    audit_token = token if ruleset_token is None else ruleset_token
    if not audit_token:
        raise GovernanceAuditError("GitHub ruleset audit token is missing")

    root = f"https://api.github.com/repos/{repository}"
    # The workflow token can list CI and ruleset IDs, but cannot reliably
    # observe the effective protected-branch state. Use the repository-scoped
    # audit identity for both protection state and sensitive bypass details.
    branch = _get_json(root + "/branches/main", audit_token)
    items = _get_json(root + "/rulesets?includes_parents=true&per_page=100", token)
    if not isinstance(items, list) or len(items) >= 100:
        raise GovernanceAuditError("ruleset listing invalid or possibly truncated")
    # Validate the whole inventory before selecting active branch policies.
    # Duplicate IDs or unclassified entries are not a consistent readback.
    ids: set[int] = set()
    active = []
    for item in items:
        if not isinstance(item, dict):
            raise GovernanceAuditError("malformed ruleset inventory")
        rid = item.get("id")
        if type(rid) is not int or rid < 1 or rid in ids:
            raise GovernanceAuditError("invalid or duplicate ruleset inventory identifier")
        ids.add(rid)
        if (item.get("target") not in ("branch", "tag", "push")
                or item.get("enforcement") not in ("active", "disabled", "evaluate")):
            raise GovernanceAuditError("unclassified ruleset inventory entry")
        if item["target"] == "branch" and item["enforcement"] == "active":
            active.append(item)

    details = []
    for item in active:
        rid = item["id"]
        detail = _get_json(root + f"/rulesets/{rid}", audit_token)
        if (not isinstance(detail, dict) or type(detail.get("id")) is not int
                or detail["id"] != rid
                or any(detail.get(key) != item[key] for key in ("target", "enforcement"))
                or any(key in item and detail.get(key) != item[key]
                       for key in ("source", "source_type"))):
            raise GovernanceAuditError("ruleset detail does not match the inspected inventory")
        details.append(detail)
    return audit_governance(branch, details, repository=repository, main_ci=main_ci)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--policy", choices=("release", "main-ci"), default="release")
    args = parser.parse_args()
    main_ci = args.policy == "main-ci"
    ruleset_token = os.environ.get("GITHUB_RULESET_AUDIT_TOKEN")
    try:
        # An opt-in from PA-10, a fork or a different workflow must fail closed.
        if main_ci and not (
            args.repository == os.getenv("GITHUB_REPOSITORY") == "rumman52/Shuddho"
            and os.getenv("GITHUB_EVENT_NAME") == "push"
            and os.getenv("GITHUB_REF") == "refs/heads/main"
            and os.getenv("GITHUB_WORKFLOW_REF") == f"{args.repository}/.github/workflows/ci.yml@refs/heads/main"
            and ruleset_token and ruleset_token.strip()
        ):
            raise GovernanceAuditError("main-ci requires the protected Shuddho CI push and audit credential")
        matching_rule = inspect_repository(
            args.repository,
            os.environ.get("GITHUB_TOKEN", ""),
            ruleset_token=ruleset_token,
            main_ci=main_ci,
        )
    except GovernanceAuditError as exc:
        print(json.dumps({"status": "failed", "policy": args.policy, "reason": str(exc)}))
        parser.exit(1, f"{args.policy} governance configuration audit failed.\n")
    print(json.dumps({
        "status": "main_ci_verified" if main_ci else "configuration_candidate",
        "policy": args.policy,
        "ruleset_id": matching_rule,
        "qualified": False,
        "required_next": ("Full V-01 audit before release qualification" if main_ci else
                          "Owner-admin negative-control and positive-control native merge tests"),
    }))


if __name__ == "__main__":
    main()
