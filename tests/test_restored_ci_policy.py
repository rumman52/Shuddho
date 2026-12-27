"""Regression for the independently restored December 28 native CI policy."""
import copy
import json
from pathlib import Path

import pytest

from scripts.main_protection_audit import GovernanceAuditError, audit_governance
from scripts import pa10_source_gate

CHECKS = {"test-and-build", "coworker", "ci-merge-gate"}
WORKFLOWS = (
    "competition-staging-backup-migrate.yml",
    "competition-staging-temporal-config.yml",
    "pa10-staging-prerequisite-preflight.yml",
    "provision-pa10-staging-worker.yml",
)

def policy():
    return {
        "id": 27324410, "source": "rumman52/Shuddho", "source_type": "Repository",
        "target": "branch", "enforcement": "active", "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
        "rules": [
            {"type": "deletion"}, {"type": "non_fast_forward"},
            {"type": "pull_request", "parameters": {
                "required_approving_review_count": 0, "dismiss_stale_reviews_on_push": False,
                "require_last_push_approval": False, "required_review_thread_resolution": True,
            }},
            {"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True,
                "do_not_enforce_on_create": False,
                "required_status_checks": [
                    {"context": name, "integration_id": 15368} for name in sorted(CHECKS)
                ],
            }},
        ],
    }

@pytest.mark.parametrize("main_ci", [True, False])
def test_restored_native_policy_accepts_all_three_and_rejects_missing_check(main_ci):
    branch = {"name": "main", "protected": True}
    native = policy()
    assert audit_governance(branch, [native], main_ci=main_ci) == 27324410
    for missing in CHECKS:
        changed = copy.deepcopy(native)
        rows = changed["rules"][-1]["parameters"]["required_status_checks"]
        rows[:] = [row for row in rows if row["context"] != missing]
        with pytest.raises(GovernanceAuditError):
            audit_governance(branch, [changed], main_ci=main_ci)

def test_checked_in_template_keeps_three_pinned_checks():
    template = json.loads(Path("infra/github/main-ruleset.json").read_text())
    rows = next(rule["parameters"]["required_status_checks"] for rule in template["rules"]
                if rule["type"] == "required_status_checks")
    assert {row["context"] for row in rows} == CHECKS
    assert all(row["integration_id"] == 15368 for row in rows)

@pytest.mark.parametrize("name", WORKFLOWS)
def test_protected_staging_workflow_requires_exact_ci(name):
    workflow = Path(".github/workflows", name).read_text()
    assert "--ci-only" in workflow
    assert "--source-only" not in workflow
    assert "actions: read" in workflow

def test_staging_gate_rejects_a_pending_exact_head_ci_run():
    sha = "a" * 40
    branch = {"name": "main", "protected": True, "commit": {"sha": sha}}
    runs = {"total_count": 1, "workflow_runs": [{
        "id": 204, "head_sha": sha, "head_branch": "main", "event": "push",
        "path": ".github/workflows/ci.yml", "status": "in_progress", "conclusion": None,
    }]}
    with pytest.raises(pa10_source_gate.SourceGateError):
        pa10_source_gate.require_qualified_source(branch, runs, {}, sha)

@pytest.mark.parametrize("scope", [
    {"include": ["~ALL"], "exclude": []},
    {"include": ["refs/heads/*"], "exclude": []},
    {"include": ["refs/heads/main"], "exclude": ["refs/heads/dev"]},
])
def test_overlapping_untrusted_ci_policy_cannot_hide_behind_valid_ruleset(scope):
    valid = policy()
    another = copy.deepcopy(valid)
    another.update(id=100, source_type="Organization", source="rumman52")
    another["conditions"]["ref_name"] = scope
    another["rules"][-1]["parameters"]["required_status_checks"][0]["integration_id"] = 98765
    with pytest.raises(GovernanceAuditError, match="restored first-party"):
        audit_governance({"name": "main", "protected": True}, [valid, another])

@pytest.mark.parametrize("scope", [
    {"include": ["refs/heads/dev"], "exclude": []},
    {"include": ["~ALL"], "exclude": ["refs/heads/main"]},
])
def test_unrelated_rules_do_not_veto_valid_main_policy(scope):
    valid = policy()
    another = copy.deepcopy(valid)
    another.update(id=100)
    another["conditions"]["ref_name"] = scope
    another["rules"][-1]["parameters"]["required_status_checks"][0]["integration_id"] = 98765
    assert audit_governance({"name": "main", "protected": True}, [valid, another]) == 27324410

def test_empty_disabled_classic_status_summary_is_compatible_with_native_rules():
    branch = {"name": "main", "protected": True, "protection": {"required_status_checks": {
        "enforcement_level": "off", "contexts": [], "checks": [],
    }}}
    assert audit_governance(branch, [policy()]) == 27324410

@pytest.mark.parametrize("classic", [
    {"contexts": ["coworker"], "checks": []},
    {"contexts": [], "checks": [{"context": "coworker"}]},
    {"contexts": [], "checks": [{"context": "coworker", "app_id": 98765}]},
])
def test_untrusted_classic_check_summary_is_not_ignored(classic):
    branch = {"name": "main", "protected": True, "protection": {"required_status_checks": classic}}
    with pytest.raises(GovernanceAuditError, match="classic branch protection"):
        audit_governance(branch, [policy()])

@pytest.mark.parametrize("invalid", [None, {}, "invalid"])
def test_malformed_rule_inventory_fails_closed(invalid):
    native = policy()
    native["rules"] = invalid
    with pytest.raises(GovernanceAuditError):
        audit_governance({"name": "main", "protected": True}, [native])

def test_identity_only_diagnostic_is_distinct_from_staging_qualification():
    sha = "a" * 40
    branch = {"name": "main", "protected": True, "commit": {"sha": sha}}
    assert pa10_source_gate.require_current_main(branch, sha) == sha
    for wrong in (None, "", "b" * 40):
        with pytest.raises(pa10_source_gate.SourceGateError):
            pa10_source_gate.require_current_main(branch, wrong)
    branch["protected"] = False
    with pytest.raises(pa10_source_gate.SourceGateError):
        pa10_source_gate.require_current_main(branch, sha)

def test_native_diagnostic_rejects_untrusted_extra_check():
    from scripts.v01_native_protection_audit import assess_native_policy
    native = policy()
    native["rules"][-1]["parameters"]["required_status_checks"].append(
        {"context": "untrusted", "integration_id": 98765})
    report = assess_native_policy(rulesets=[native])
    assert report["classification"] == "blocked"
    assert "required_checks_must_match_restored_policy" in report["findings"]

@pytest.mark.parametrize("malformed", [None, {}, "invalid", [None], [{"type": 7}]])
def test_day1_diagnostic_preserves_malformed_live_rule_evidence(malformed):
    from scripts.day1_ruleset_drift import analyze
    sha = "a" * 40
    reviewed = json.loads(Path("infra/github/main-ruleset.json").read_text())
    live = {**reviewed, **policy(), "name": reviewed["name"], "rules": malformed}
    branch = {"name": "main", "protected": True, "commit": {"sha": sha}}
    report = analyze(branch, live, reviewed, expected_main_sha=sha)
    assert report["status"] == "blocked_configuration"
    assert "ruleset.unambiguous_rules" in report["drift"]

def test_day1_reviewed_template_cannot_hide_duplicate_rules():
    from scripts.day1_ruleset_drift import EvidenceError, validate_reviewed_policy
    reviewed = json.loads(Path("infra/github/main-ruleset.json").read_text())
    reviewed["rules"].extend([{"type": "update"}, {"type": "update"}])
    with pytest.raises(EvidenceError, match="duplicate"):
        validate_reviewed_policy(reviewed)

@pytest.mark.parametrize("context", ["coworker", "ci-merge-gate"])
def test_operator_template_requires_both_restored_additional_checks(context):
    from scripts.apply_main_ruleset import ApplyMainRulesetError, _validate_candidate
    reviewed = json.loads(Path("infra/github/main-ruleset.json").read_text())
    rows = next(rule["parameters"]["required_status_checks"] for rule in reviewed["rules"]
                if rule["type"] == "required_status_checks")
    rows[:] = [row for row in rows if row["context"] != context]
    with pytest.raises(ApplyMainRulesetError):
        _validate_candidate(reviewed)

def test_prior_release_receipt_still_requires_three_checks():
    from scripts.main_protection_audit import audit_legacy_receipt_governance
    native = policy()
    branch = {"name": "main", "protected": True}
    assert audit_legacy_receipt_governance(branch, [native]) == 27324410
    native["rules"][-1]["parameters"]["required_status_checks"] = [
        {"context": "test-and-build", "integration_id": 15368}]
    with pytest.raises(GovernanceAuditError):
        audit_legacy_receipt_governance(branch, [native])
