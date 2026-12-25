"""V-01 native-policy diagnostic: never treats settings as proof of enforcement."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.v01_native_protection_audit import assess_native_policy

JOBS = ('test-and-build', 'ci-merge-gate', 'coworker')


def protection(**changes):
    p = {
        'required_status_checks': {'strict': True, 'checks': [
            {'context': 'test-and-build', 'app_id': 15368}
        ]},
        'required_pull_request_reviews': {
            'required_approving_review_count': 1,
            'dismiss_stale_reviews': True,
            'require_last_push_approval': True,
            'bypass_pull_request_allowances': {'users': [], 'teams': [], 'apps': []},
        },
        'required_conversation_resolution': {'enabled': True},
        'enforce_admins': {'enabled': True},
        'allow_force_pushes': {'enabled': False},
        'allow_deletions': {'enabled': False},
    }
    p.update(changes)
    return p


def ruleset(**changes):
    r = {
        'id': 100,
        'name': 'main-guard',
        'enforcement': 'active',
        'target': 'branch',
        'conditions': {'ref_name': {'include': ['refs/heads/main'], 'exclude': []}},
        'bypass_actors': [],
        'rules': [
            {'type': 'pull_request', 'parameters': {'required_approving_review_count': 1,
                'dismiss_stale_reviews_on_push': True, 'require_last_push_approval': True,
                'required_review_thread_resolution': True}},
            {'type': 'required_status_checks', 'parameters': {
                'strict_required_status_checks_policy': True,
                'do_not_enforce_on_create': False,
                'required_status_checks': [{'context': 'test-and-build', 'integration_id': 15368}],
            }},
            {'type': 'non_fast_forward'},
            {'type': 'deletion'},
        ],
    }
    r.update(changes)
    return r


def legacy_protection():
    return protection(required_status_checks={'strict': True, 'checks': [
        {'context': job, 'app_id': 15368} for job in JOBS
    ]})


def legacy_ruleset():
    value = ruleset()
    value['rules'][1] = {'type': 'required_status_checks', 'parameters': {
        'strict_required_status_checks_policy': True,
        'do_not_enforce_on_create': False,
        'required_status_checks': [{'context': name, 'integration_id': 15368} for name in JOBS],
    }}
    return value


def test_no_evidence_is_blocked_not_safe():
    result = assess_native_policy()
    assert result['classification'] == 'blocked'
    assert 'no_readable_native_policy' in result['findings']


def test_strict_native_branch_protection_is_candidate_not_qualified():
    result = assess_native_policy(branch_protection=protection())
    assert result['classification'] == 'configuration_candidate'
    assert result['enforcement_verified'] is False
    assert 'independent_negative_control_required' in result['remaining_gates']


def test_each_required_job_must_be_status_context():
    weak = protection(required_status_checks={'strict': True, 'contexts': ['test-and-build', 'coworker']})
    result = assess_native_policy(branch_protection=weak)
    assert result['classification'] == 'blocked'
    assert 'required_checks_must_match_original_test_and_build' in result['findings']


def test_no_weak_or_bypassed_review_approval():
    cases = [
        protection(required_pull_request_reviews={**protection()['required_pull_request_reviews'], 'required_approving_review_count': 0}),
        protection(required_pull_request_reviews={**protection()['required_pull_request_reviews'], 'dismiss_stale_reviews': False}),
        protection(required_pull_request_reviews={**protection()['required_pull_request_reviews'], 'bypass_pull_request_allowances': {'users': ['owner']}}),
        protection(enforce_admins={'enabled': False}),
        protection(required_conversation_resolution={'enabled': False}),
        protection(allow_force_pushes={'enabled': True}),
    ]
    for case in cases:
        assert assess_native_policy(branch_protection=case)['classification'] == 'blocked'


def test_ruleset_active_applicable_strict_candidate():
    result = assess_native_policy(rulesets=[ruleset()])
    assert result['classification'] == 'configuration_candidate'
    assert result['enforcement_verified'] is False
    assert result['candidate_source'] == 'active_ruleset'


def test_ruleset_disabled_bypassed_wrong_branch_or_missing_rule_is_blocked():
    variants = [
        ruleset(enforcement='evaluate'),
        ruleset(bypass_actors=[{'actor_id': 1, 'actor_type': 'OrganizationAdmin', 'bypass_mode': 'always'}]),
        ruleset(conditions={'ref_name': {'include': ['refs/heads/dev'], 'exclude': []}}),
        ruleset(conditions={'ref_name': {'include': ['refs/heads/main'], 'exclude': ['refs/heads/main']}}),
        ruleset(rules=ruleset()['rules'][:-1]),
        ruleset(target='tag'),
    ]
    for case in variants:
        assert assess_native_policy(rulesets=[case])['classification'] == 'blocked'


def test_extra_branch_check_objects_are_rejected_under_original_ci_policy():
    value = legacy_protection()
    assert assess_native_policy(branch_protection=value)['classification'] == 'blocked'


def test_ruleset_check_contexts_must_include_all_three():
    r = legacy_ruleset()
    r['rules'][1]['parameters']['required_status_checks'].pop()
    assert assess_native_policy(rulesets=[r])['classification'] == 'blocked'


def test_invalid_payload_never_returns_candidate():
    for value in [[], 'error', {'message': 'Resource not accessible by integration'}, {'required_status_checks': {'strict': True}}]:
        assert assess_native_policy(branch_protection=value)['classification'] == 'blocked'


def test_cli_uses_status_two_when_config_is_missing(tmp_path):
    fixture = tmp_path / 'denied.json'
    fixture.write_text(json.dumps({'message': 'Resource not accessible by integration'}))
    proc = subprocess.run([sys.executable, '-m', 'scripts.v01_native_protection_audit',
        '--branch-protection-json', str(fixture)], capture_output=True, text=True)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)['classification'] == 'blocked'


def test_cli_candidate_is_nonzero_until_negative_controls(tmp_path):
    fixture = tmp_path / 'candidate.json'
    fixture.write_text(json.dumps(protection()))
    proc = subprocess.run([sys.executable, '-m', 'scripts.v01_native_protection_audit',
        '--branch-protection-json', str(fixture)], capture_output=True, text=True)
    assert proc.returncode == 3
    output = json.loads(proc.stdout)
    assert output['classification'] == 'configuration_candidate'
    assert output['enforcement_verified'] is False

def test_legacy_contexts_alone_do_not_prove_trusted_ci_source():
    value = protection(required_status_checks={'strict': True, 'contexts': list(JOBS)})
    result = assess_native_policy(branch_protection=value)
    assert result['classification'] == 'blocked'
    assert 'required_checks_must_match_original_test_and_build' in result['findings']


def test_branch_check_requires_correct_first_party_app_id_on_every_job():
    for app_id in (None, -1, 15369, True, '15368'):
        checks = [{'context': name, 'app_id': 15368} for name in JOBS]
        checks[1]['app_id'] = app_id
        value = protection(required_status_checks={'strict': True, 'checks': checks})
        report = assess_native_policy(branch_protection=value)
        assert report['classification'] == 'blocked'
        assert 'required_checks_must_match_original_test_and_build' in report['findings']


def test_ruleset_check_requires_correct_first_party_integration_id():
    for integration_id in (None, -1, 15369, False, '15368'):
        rule = legacy_ruleset()
        checks = rule['rules'][1]['parameters']['required_status_checks']
        checks[0]['integration_id'] = integration_id
        report = assess_native_policy(rulesets=[rule])
        assert report['classification'] == 'blocked'
        assert 'required_checks_must_match_original_test_and_build' in report['findings']


def test_duplicate_check_with_untrusted_source_is_not_a_configuration_candidate():
    checks = [{'context': name, 'app_id': 15368} for name in JOBS]
    checks.append({'context': 'ci-merge-gate', 'app_id': -1})
    value = protection(required_status_checks={'strict': True, 'checks': checks})
    report = assess_native_policy(branch_protection=value)
    assert report['classification'] == 'blocked'
    assert 'required_checks_must_match_original_test_and_build' in report['findings']

def test_day1_coworker_is_required_by_native_policy_diagnostic():
    rule = legacy_ruleset()
    checks = rule["rules"][1]["parameters"]["required_status_checks"]
    rule["rules"][1]["parameters"]["required_status_checks"] = [
        entry for entry in checks if entry["context"] != "coworker"
    ]
    result = assess_native_policy(rulesets=[rule])
    assert result["classification"] == "blocked"
    assert "required_checks_must_match_original_test_and_build" in result["findings"]


def test_day1_coworker_branch_protection_must_be_pinned_to_actions_app():
    missing = legacy_protection()
    missing['required_status_checks']['checks'] = [
        entry for entry in missing['required_status_checks']['checks']
        if entry['context'] != 'coworker'
    ]
    result = assess_native_policy(branch_protection=missing)
    assert result['classification'] == 'blocked'
    assert 'required_checks_must_match_original_test_and_build' in result['findings']

    untrusted = legacy_protection()
    for entry in untrusted['required_status_checks']['checks']:
        if entry['context'] == 'coworker':
            entry['app_id'] = 98765
    result = assess_native_policy(branch_protection=untrusted)
    assert result['classification'] == 'blocked'
    assert 'required_checks_must_match_original_test_and_build' in result['findings']


def test_live_inventory_requests_100_and_loads_rule_details(monkeypatch):
    from scripts import v01_native_protection_audit as audit

    urls = []

    def fake_fetch(url, token):
        assert token == "placeholder-token"
        urls.append(url)
        if url.endswith("/branches/main/protection"):
            return protection()
        if url.endswith("/rulesets?includes_parents=true&per_page=100"):
            return [{"id": 100}]
        if url.endswith("/rulesets/100"):
            return ruleset()
        pytest.fail(f"unexpected endpoint: {url}")

    monkeypatch.setattr(audit, "_fetch_json", fake_fetch)
    native_branch, native_rules = audit._live_evidence("rumman52/Shuddho", "placeholder-token")
    assert native_branch == protection()
    assert native_rules == [ruleset()]
    assert len(urls) == 3


def test_live_inventory_refuses_potentially_truncated_page(monkeypatch):
    from scripts import v01_native_protection_audit as audit

    def fake_fetch(url, token):
        if url.endswith("/branches/main/protection"):
            return protection()
        if url.endswith("/rulesets?includes_parents=true&per_page=100"):
            return [{"id": index + 1} for index in range(100)]
        pytest.fail("a truncated inventory must not request individual details")

    monkeypatch.setattr(audit, "_fetch_json", fake_fetch)
    with pytest.raises(ValueError, match="possibly truncated"):
        audit._live_evidence("rumman52/Shuddho", "placeholder-token")


@pytest.mark.parametrize("invalid_repo", ["../Shuddho", "rumman52/..", "./Shuddho", "rumman52/."])
def test_live_inventory_rejects_path_traversal_repository_selector(monkeypatch, invalid_repo):
    from scripts import v01_native_protection_audit as audit

    monkeypatch.setattr(
        audit, "_fetch_json",
        lambda *args: pytest.fail("invalid repository must fail before any request"),
    )
    with pytest.raises(ValueError, match="invalid repository selector"):
        audit._live_evidence(invalid_repo, "placeholder-token")


@pytest.mark.parametrize("inventory,details", [
    ([{"id": 100}, {"id": 200}], [ruleset()]),
    ([{"id": 200}], [ruleset()]),
    ([{"id": 100}, {"id": 100}], [ruleset()]),
    ([{"id": 100}], [ruleset(), ruleset()]),
], ids=["missing-detail", "wrong-detail", "duplicate-inventory", "duplicate-detail"])
def test_saved_native_inventory_must_match_exact_details(tmp_path, inventory, details):
    listing = tmp_path / "inventory.json"
    listing.write_text(json.dumps(inventory))
    cmd = [sys.executable, "-m", "scripts.v01_native_protection_audit",
           "--rulesets-json", str(listing)]
    for index, detail in enumerate(details):
        path = tmp_path / f"rule-{index}.json"
        path.write_text(json.dumps(detail))
        cmd.extend(["--ruleset-detail-json", str(path)])
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode == 2
    assert json.loads(result.stdout)["classification"] == "blocked"


def test_saved_native_inventory_matches_and_binds_snapshot_bytes(tmp_path):
    import hashlib
    listing = tmp_path / "inventory.json"
    detail = tmp_path / "rule.json"
    listing.write_text('[{"id":100}]\n')
    detail.write_text(json.dumps(ruleset()) + "\n")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.v01_native_protection_audit",
         "--rulesets-json", str(listing), "--ruleset-detail-json", str(detail)],
        capture_output=True, text=True,
    )
    assert result.returncode == 3
    value = json.loads(result.stdout)
    assert value["enforcement_verified"] is False
    assert value["inventory_status"] == "matched_saved_inventory"
    assert value["artifact_sha256"] == {
        "ruleset_inventory": hashlib.sha256(listing.read_bytes()).hexdigest(),
        "ruleset_details": {"100": hashlib.sha256(detail.read_bytes()).hexdigest()},
    }


def test_saved_native_audit_rejects_duplicate_json_fields(tmp_path):
    target = tmp_path / "protection.json"
    # Ambiguous duplicate metadata is invalid even if the last value is well formed.
    target.write_text('{"required_status_checks":{},' + json.dumps(protection())[1:])
    result = subprocess.run([sys.executable, "-m", "scripts.v01_native_protection_audit",
                             "--branch-protection-json", str(target)], capture_output=True, text=True)
    assert result.returncode == 2
    assert json.loads(result.stdout)["classification"] == "blocked"


@pytest.mark.parametrize("listings,detail", [
    ([{"id": 100}, {"id": 100}], ruleset()),
    ([{"id": 100}], ruleset(id=200)),
], ids=["duplicate-inventory", "mismatched-detail"])
def test_live_inventory_rejects_inconsistent_returned_ids(monkeypatch, listings, detail):
    from scripts import v01_native_protection_audit as audit

    def fake_fetch(url, token):
        if url.endswith("/branches/main/protection"):
            return protection()
        if url.endswith("/rulesets?includes_parents=true&per_page=100"):
            return listings
        return detail

    monkeypatch.setattr(audit, "_fetch_json", fake_fetch)
    with pytest.raises(ValueError, match="inventory|detail"):
        audit._live_evidence("rumman52/Shuddho", "placeholder-token")


def test_saved_details_without_listing_remain_explicitly_unmatched(tmp_path):
    detail = tmp_path / "rule.json"
    detail.write_text(json.dumps(ruleset()))
    result = subprocess.run(
        [sys.executable, "-m", "scripts.v01_native_protection_audit",
         "--ruleset-detail-json", str(detail)], capture_output=True, text=True,
    )
    assert result.returncode == 3
    report = json.loads(result.stdout)
    assert report["inventory_status"] == "saved_details_only"
    assert report["enforcement_verified"] is False


def test_saved_native_audit_rejects_linked_evidence(tmp_path):
    detail = tmp_path / "rule.json"
    detail.write_text(json.dumps(ruleset()))
    link = tmp_path / "alias.json"
    link.symlink_to(detail)
    result = subprocess.run(
        [sys.executable, "-m", "scripts.v01_native_protection_audit",
         "--ruleset-detail-json", str(link)], capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["classification"] == "blocked"


@pytest.mark.parametrize("include", [["~ALL"], ["refs/heads/*"], ["refs/heads/m*"]])
def test_overlapping_extra_ci_requirements_block_original_policy_candidate(include):
    other = legacy_ruleset()
    other["conditions"]["ref_name"]["include"] = include
    result = assess_native_policy(rulesets=[ruleset(), other])
    assert result["classification"] == "blocked"
    assert "required_checks_must_match_original_test_and_build" in result["findings"]


@pytest.mark.parametrize("change", [
    {"enforcement": "disabled"}, {"target": "tag"},
    {"conditions": {"ref_name": {"include": ["refs/heads/dev"], "exclude": []}}},
])
def test_irrelevant_ci_requirements_do_not_veto_main_candidate(change):
    other = legacy_ruleset()
    other.update(change)
    assert assess_native_policy(rulesets=[ruleset(), other])["classification"] == "configuration_candidate"


def test_extra_classic_required_checks_cannot_hide_behind_original_ruleset():
    result = assess_native_policy(branch_protection=legacy_protection(), rulesets=[ruleset()])
    assert result["classification"] == "blocked"
    assert "required_checks_must_match_original_test_and_build" in result["findings"]
