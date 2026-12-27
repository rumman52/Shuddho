"""Read-only V-01 GitHub branch policy diagnostic; NOT merge authorization.

An administrator can collect evidence with:
  gh api repos/OWNER/REPO/branches/main/protection > /tmp/protection.json
  gh api 'repos/OWNER/REPO/rulesets?includes_parents=true' > /tmp/rulesets.json
  gh api repos/OWNER/REPO/rulesets/ID > /tmp/ruleset-ID.json

Run:
  python -m scripts.v01_native_protection_audit \
    --branch-protection-json /tmp/protection.json \
    --rulesets-json /tmp/rulesets.json \
    --ruleset-detail-json /tmp/ruleset-ID.json

Or:
  GITHUB_TOKEN=<admin-read-token> python -m scripts.v01_native_protection_audit \
    --live-repository OWNER/REPO

Configuration evidence is never proof of effective enforced settings.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.main_protection_audit import _review_settings_valid, _original_check_policy_valid, _may_target_main
from scripts.day1_ruleset_drift import _read_json_value

REQUIRED_JOBS = frozenset({'test-and-build', 'coworker', 'ci-merge-gate'})
REPO_PATTERN = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
BRANCH = 'main'
GITHUB_ACTIONS_APP_ID = 15368  # GitHub Actions first-party app; pinned CI status source


def _enabled(value: object) -> bool:
    return isinstance(value, dict) and value.get('enabled') is True


def _review_fields(review: object, *, ruleset: bool) -> list[str]:
    if not isinstance(review, dict):
        return ['independent_review_not_required']
    issues = []
    dismiss_key = 'dismiss_stale_reviews_on_push' if ruleset else 'dismiss_stale_reviews'
    if not _review_settings_valid(review, dismiss_key):
        count = review.get('required_approving_review_count')
        if type(count) is not int or count < 1:
            issues.append('independent_review_not_required')
        if review.get(dismiss_key) is not True:
            issues.append('stale_reviews_not_dismissed')
        if review.get('require_last_push_approval') is not True:
            issues.append('last_push_review_not_required')
    if ruleset:
        if review.get('required_review_thread_resolution') is not True:
            issues.append('review_threads_not_required_resolved')
    else:
        allowances = review.get('bypass_pull_request_allowances')
        if allowances is not None and (
            not isinstance(allowances, dict)
            or any(allowances.get(k) for k in ('users', 'teams', 'apps'))
        ):
            issues.append('review_bypass_allowances_present')
    return issues


def _missing_status_checks(policy: object, *, ruleset: bool) -> list[str]:
    issues = []
    if not isinstance(policy, dict):
        return ['required_status_checks_missing']
    strict_key = 'strict_required_status_checks_policy' if ruleset else 'strict'
    if policy.get(strict_key) is not True:
        issues.append('strict_required_checks_missing')
    source_key = 'integration_id' if ruleset else 'app_id'
    checks = policy.get('required_status_checks' if ruleset else 'checks')
    listed = [item for item in checks if isinstance(item, dict)] if isinstance(checks, list) else []
    contexts = [item.get('context') for item in listed]
    if not ruleset and isinstance(policy.get('contexts'), list):
        contexts += policy['contexts']
    for name in sorted(REQUIRED_JOBS):
        if name not in contexts:
            issues.append(f'missing_required_checks:{name}')
            continue
        matching = [item for item in listed if item.get('context') == name]
        if not matching or any(
            type(item.get(source_key)) is not int
            or item[source_key] != GITHUB_ACTIONS_APP_ID for item in matching
        ):
            issues.append(f'required_check_source_unpinned:{name}')
    if not _original_check_policy_valid(policy, ruleset=ruleset):
        issues.append("required_checks_must_match_restored_policy")
    return issues

def _branch_protection_findings(protection: object) -> list[str]:
    if not isinstance(protection, dict) or protection.get('message'):
        return ['native_branch_protection_unreadable']
    issues = _missing_status_checks(protection.get('required_status_checks'), ruleset=False)
    issues.extend(_review_fields(protection.get('required_pull_request_reviews'), ruleset=False))
    if not _enabled(protection.get('required_conversation_resolution')):
        issues.append('review_threads_not_required_resolved')
    if not _enabled(protection.get('enforce_admins')):
        issues.append('admin_bypass_not_disabled')
    if not isinstance(protection.get('allow_force_pushes'), dict) or protection['allow_force_pushes'].get('enabled') is not False:
        issues.append('force_push_status_not_proven_disabled')
    if not isinstance(protection.get('allow_deletions'), dict) or protection['allow_deletions'].get('enabled') is not False:
        issues.append('deletion_status_not_proven_disabled')
    return issues


def _ruleset_findings(ruleset: object, branch: str) -> list[str]:
    if not isinstance(ruleset, dict):
        return ['malformed_ruleset']
    issues = []
    if ruleset.get('enforcement') != 'active' or ruleset.get('target') != 'branch':
        issues.append('ruleset_not_active_branch')
    conditions = ruleset.get('conditions')
    ref = conditions.get('ref_name') if isinstance(conditions, dict) else None
    include = ref.get('include') if isinstance(ref, dict) else None
    exclude = ref.get('exclude') if isinstance(ref, dict) else None
    # Conservative: wildcard and inherited-condition semantics require
    # effective-rule inspection and are not proven by this local checker.
    target = f'refs/heads/{branch}'
    if not isinstance(include, list) or target not in include or not isinstance(exclude, list) or exclude:
        issues.append('main_branch_applicability_not_proven')
    bypass = ruleset.get('bypass_actors')
    if not isinstance(bypass, list) or bypass:
        issues.append('ruleset_bypass_not_proven_absent')
    rules = ruleset.get('rules')
    if not isinstance(rules, list):
        return issues + ['ruleset_rules_unreadable']
    grouped = {}
    for item in rules:
        if not isinstance(item, dict) or not isinstance(item.get('type'), str) or item['type'] in grouped:
            return issues + ['malformed_or_duplicate_rules']
        grouped[item['type']] = item.get('parameters', {})
    issues.extend(_review_fields(grouped.get('pull_request'), ruleset=True))
    if _may_target_main(ruleset):
        issues.extend(_missing_status_checks(grouped.get('required_status_checks'), ruleset=True))
    for rule in ('non_fast_forward', 'deletion'):
        if rule not in grouped:
            issues.append(f'missing_ruleset_rule:{rule}')
    return issues


def assess_native_policy(*, branch_protection: object = None, rulesets: object = None, branch: str = BRANCH) -> dict:
    """Classify configuration evidence, NEVER live enforcement."""
    candidates = []
    findings = []
    if branch_protection is not None:
        problems = _branch_protection_findings(branch_protection)
        if not problems:
            candidates.append('branch_protection')
        else:
            findings.extend(problems)
    if rulesets is not None:
        if not isinstance(rulesets, list):
            findings.append('rulesets_unreadable')
        elif not rulesets:
            findings.append('no_active_rulesets_supplied')
        else:
            for rule in rulesets:
                problems = _ruleset_findings(rule, branch)
                if not problems:
                    candidates.append('active_ruleset')
                else:
                    findings.extend(problems)
    if branch_protection is None and rulesets is None:
        findings.append('no_readable_native_policy')
    candidate = candidates[0] if candidates and "required_checks_must_match_restored_policy" not in findings else None
    return {
        'classification': 'configuration_candidate' if candidate else 'blocked',
        'candidate_source': candidate,
        'branch': branch,
        'findings': sorted(set(findings)) if not candidate else [],
        'enforcement_verified': False,
        'remaining_gates': ['independent_negative_control_required',
                            'administrator_effective_permissions_required',
                            'unreviewed_or_failed_ci_merges_must_be_blocked'],
        'warning': 'Read-only settings inspection is not a live merge lock or production release authorization.',
    }


class _NoCredentialRedirect(HTTPRedirectHandler):
    """Fail closed on all 30x responses; never replay the GitHub bearer."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_json(url: str, token: str) -> object:
    req = Request(url, headers={
        'Authorization': f'Bearer {token}',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'shuddho-v01-native-policy-readonly',
    })
    # urllib's default redirect handler forwards Authorization unchanged even
    # when a 301/302 points to a different host. Keep each request on its
    # original GitHub origin instead; HTTPError is a blocked audit result.
    with build_opener(_NoCredentialRedirect()).open(req, timeout=20) as response:
        return json.load(response)



def _inventory_ids(rows: object) -> set[int]:
    """Require exact unique positive GitHub IDs, not just a candidate detail."""
    if not isinstance(rows, list):
        raise ValueError("malformed ruleset inventory")
    ids = set()
    for item in rows:
        if (not isinstance(item, dict) or type(item.get("id")) is not int
                or item["id"] < 1 or item["id"] in ids):
            raise ValueError("missing, invalid or duplicate ruleset inventory ID")
        ids.add(item["id"])
    return ids



def _live_evidence(repository: str, token: str) -> tuple[object, object]:
    if not REPO_PATTERN.fullmatch(repository) or any(
        component in {'.', '..'} for component in repository.split('/')
    ):
        raise ValueError('invalid repository selector')
    if not token:
        raise ValueError('GITHUB_TOKEN unavailable')
    base = f'https://api.github.com/repos/{repository}'
    protection = None
    rulesets = None
    try:
        protection = _fetch_json(f'{base}/branches/{BRANCH}/protection', token)
    except (HTTPError, URLError, OSError, ValueError):
        pass
    try:
        listings = _fetch_json(f'{base}/rulesets?includes_parents=true&per_page=100', token)
    except (HTTPError, URLError, OSError, ValueError):
        listings = None
    # GitHub paginates even when the API response is otherwise well formed.
    # Never treat a possibly truncated page as a complete policy inventory.
    if isinstance(listings, list) and len(listings) >= 100:
        raise ValueError('ruleset inventory possibly truncated')
    if listings is not None:
        expected_ids = _inventory_ids(listings)
        try:
            rulesets = []
            for listing in listings:
                detail = _fetch_json(f"{base}/rulesets/{listing['id']}", token)
                if not isinstance(detail, dict) or type(detail.get("id")) is not int or detail["id"] != listing["id"]:
                    raise ValueError("ruleset detail ID does not match requested inventory ID")
                rulesets.append(detail)
        except (HTTPError, URLError, OSError):
            rulesets = None
        if rulesets is not None and _inventory_ids(rulesets) != expected_ids:
            raise ValueError("ruleset detail inventory is incomplete")
    return protection, rulesets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--branch-protection-json', type=Path)
    parser.add_argument('--rulesets-json', type=Path)
    parser.add_argument('--ruleset-detail-json', action='append', type=Path, default=[])
    parser.add_argument('--live-repository')
    args = parser.parse_args()
    try:
        artifacts = {}
        inventory_status = "not_supplied"
        if args.live_repository:
            if args.branch_protection_json or args.rulesets_json or args.ruleset_detail_json:
                raise ValueError('do not combine live and saved evidence')
            protection, rulesets = _live_evidence(args.live_repository, os.environ.get('GITHUB_TOKEN', ''))
            inventory_status = "matched_live_inventory" if rulesets is not None else "unavailable_live_inventory"
        else:
            protection = None
            rulesets = None
            inventory_ids = None
            if args.branch_protection_json:
                protection, artifacts["branch_protection"] = _read_json_value(args.branch_protection_json)
            if args.rulesets_json:
                rulesets, artifacts["ruleset_inventory"] = _read_json_value(args.rulesets_json)
                inventory_ids = _inventory_ids(rulesets)
                inventory_status = "saved_inventory_only"
            if args.ruleset_detail_json:
                details = []
                detail_hashes = {}
                for path in args.ruleset_detail_json:
                    detail, digest = _read_json_value(path)
                    rule_id = next(iter(_inventory_ids([detail])))
                    if str(rule_id) in detail_hashes:
                        raise ValueError("duplicate ruleset detail ID")
                    detail_hashes[str(rule_id)] = digest
                    details.append(detail)
                if inventory_ids is not None and _inventory_ids(details) != inventory_ids:
                    raise ValueError("saved ruleset details do not match the inventory")
                rulesets = details
                artifacts["ruleset_details"] = detail_hashes
                inventory_status = "matched_saved_inventory" if inventory_ids is not None else "saved_details_only"
        result = assess_native_policy(branch_protection=protection, rulesets=rulesets)
        result["inventory_status"] = inventory_status
        result["artifact_sha256"] = artifacts
    except (OSError, ValueError, TypeError, RecursionError, json.JSONDecodeError):
        # Never include exception values: paths, tokens or URLs might be untrusted.
        result = assess_native_policy()
        result['findings'] = ['evidence_read_or_validation_failed']
    print(json.dumps(result, sort_keys=True, indent=2))
    # A configuration candidate is still unverified: never emit exit 0 as a gate.
    raise SystemExit(3 if result['classification'] == 'configuration_candidate' else 2)


if __name__ == '__main__':
    main()
