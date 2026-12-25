"""Source identity regressions with informational CI; no network or credentials."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from scripts.main_protection_audit import GovernanceAuditError
from scripts.pa10_source_gate import SourceGateError, inspect_source, main, require_current_main

SHA = "a" * 40
ROOT = "https://api.github.com/repos/rumman52/Shuddho"


def branch_fixture():
    return {"name": "main", "protected": True, "commit": {"sha": SHA}}


def test_current_protected_main_is_accepted():
    assert require_current_main(branch_fixture(), SHA) == SHA


@pytest.mark.parametrize("branch", [
    None, {}, {"name": "feature", "commit": {"sha": SHA}, "protected": True},
    {"name": "main", "commit": None, "protected": True},
    {"name": "main", "commit": {"sha": "b" * 40}, "protected": True},
    {"name": "main", "commit": {"sha": SHA}, "protected": False},
    {"name": "main", "commit": {"sha": SHA}},
])
def test_wrong_branch_stale_source_and_missing_protection_still_fail(branch):
    with pytest.raises(SourceGateError):
        require_current_main(branch, SHA)


@pytest.mark.parametrize("source_only", [False, True])
@pytest.mark.parametrize("ci_state", ["pending", "failure", "cancelled", "missing", "unavailable"])
def test_ci_results_cannot_block_current_main(ci_state, source_only):
    """CI is not queried, even where its data would be absent or unsuccessful."""
    branch = branch_fixture()
    calls = []

    def fake_get(url, token):
        calls.append(url)
        assert token == "test-token"
        if url == ROOT + "/branches/main":
            return branch
        if "/actions/" in url:
            if ci_state == "unavailable":
                raise GovernanceAuditError("Actions API unavailable")
            records = [] if ci_state == "missing" else [{
                "id": 204, "head_sha": SHA, "head_branch": "main", "event": "push",
                "path": ".github/workflows/ci.yml",
                "status": "in_progress" if ci_state == "pending" else "completed",
                "conclusion": None if ci_state == "pending" else ci_state,
            }]
            return {"total_count": len(records), "workflow_runs": records}
        raise AssertionError(url)

    with patch("scripts.pa10_source_gate.inspect_repository", return_value=11) as audit, \
         patch("scripts.pa10_source_gate._get_json", side_effect=fake_get):
        assert inspect_source("rumman52/Shuddho", SHA, "test-token", source_only=source_only) == (
            None if source_only else 11, SHA,
        )
    assert calls == [ROOT + "/branches/main"]
    if source_only:
        audit.assert_not_called()
    else:
        audit.assert_called_once_with("rumman52/Shuddho", "test-token")


def test_source_only_defers_native_protection_to_the_separate_privileged_audit():
    branch = branch_fixture()
    branch["protected"] = False
    with patch("scripts.pa10_source_gate.inspect_repository") as audit, \
         patch("scripts.pa10_source_gate._get_json", return_value=branch):
        assert inspect_source("rumman52/Shuddho", SHA, "test-token", source_only=True) == (None, SHA)
        audit.assert_not_called()


@pytest.mark.parametrize("branch", [
    {"name": "feature", "protected": True, "commit": {"sha": SHA}},
    {"name": "main", "protected": True, "commit": {"sha": "b" * 40}},
])
def test_source_only_still_rejects_wrong_branch_or_revision(branch):
    with patch("scripts.pa10_source_gate._get_json", return_value=branch):
        with pytest.raises(SourceGateError):
            inspect_source("rumman52/Shuddho", SHA, "test-token", source_only=True)


def test_default_path_preserves_the_live_non_ci_ruleset_audit():
    with patch("scripts.pa10_source_gate.inspect_repository", side_effect=GovernanceAuditError("invalid ruleset")), \
         patch("scripts.pa10_source_gate._get_json") as get_json:
        with pytest.raises(GovernanceAuditError, match="invalid ruleset"):
            inspect_source("rumman52/Shuddho", SHA, "test-token")
        get_json.assert_not_called()


def test_branch_read_failure_still_blocks_source_validation():
    with patch("scripts.pa10_source_gate._get_json", side_effect=GovernanceAuditError("branch unavailable")):
        with pytest.raises(GovernanceAuditError, match="branch unavailable"):
            inspect_source("rumman52/Shuddho", SHA, "test-token", source_only=True)


@pytest.mark.parametrize("repository,sha,token", [
    ("other/repo", SHA, "test-token"),
    ("rumman52/Shuddho", "../xx", "test-token"),
    ("rumman52/Shuddho", "a" * 39, "test-token"),
    ("rumman52/Shuddho", None, "test-token"),
    ("rumman52/Shuddho", SHA, ""),
])
def test_invalid_request_fails_before_external_access(repository, sha, token):
    with patch("scripts.pa10_source_gate.inspect_repository") as audit, \
         patch("scripts.pa10_source_gate._get_json") as get_json:
        with pytest.raises(SourceGateError):
            inspect_source(repository, sha, token)
        audit.assert_not_called()
        get_json.assert_not_called()


@pytest.mark.parametrize("flag", ["--source-only", "--ci-only"])
def test_cli_reports_source_identity_without_claiming_ci_or_release_qualification(flag, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["source-gate", "--repository", "rumman52/Shuddho", "--sha", SHA, flag])
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    with patch("scripts.pa10_source_gate.inspect_source", return_value=(None, SHA)) as inspect:
        main()
    inspect.assert_called_once_with("rumman52/Shuddho", SHA, "test-token", source_only=True)
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "status": "source_preflight_only", "ruleset_id": None, "source_sha": SHA,
        "ci_required": False, "ci_evaluated": False,
        "staging_qualified": False, "production_qualified": False,
    }
