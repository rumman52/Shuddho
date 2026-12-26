"""V-01 operator helper tests: safe, explicit, read-back-verified ruleset apply.

These tests exercise a local fake API. They never change real repository settings.
"""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import json

import pytest

from scripts.apply_main_ruleset import ApplyMainRulesetError, apply_main_ruleset, _request_json


REPO = "rumman52/Shuddho"
POLICY_PATH = Path("infra/github/main-ruleset.json")


def candidate() -> dict:
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def detail() -> dict:
    # Simulate the GitHub GET detail after creation, not the local POST body.
    value = candidate()
    value["id"] = 321
    value["source"] = REPO
    value["source_type"] = "Repository"
    return value


def test_dry_run_describes_create_without_posting(monkeypatch):
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": False}
        if "/rulesets?" in url:
            return []
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    result = apply_main_ruleset(REPO, "fake-token", candidate(), apply=False)

    assert result["status"] == "dry_run"
    assert result["would_create"] is True
    assert result["merge_enforcement_verified"] is False
    assert all(method != "POST" for method, _, _ in calls)


def test_apply_requires_exact_repository_confirmation_before_network(monkeypatch):
    def never_call(*_args, **_kwargs):
        raise AssertionError("confirmation must be validated before API access")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", never_call)
    with pytest.raises(ApplyMainRulesetError, match="explicit --confirm-repository"):
        apply_main_ruleset(REPO, "fake-token", candidate(), apply=True, confirm_repository="rumman52/other")


def test_rejects_existing_unverified_main_ruleset_without_overwriting(monkeypatch):
    existing = {
        "id": 55, "name": "organization-wide main policy", "target": "branch",
        "enforcement": "active", "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
    }
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": False}
        if "/rulesets?" in url:
            return [existing]
        if url.endswith("/rulesets/55"):
            return {**existing, "bypass_actors": [], "rules": []}
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    with pytest.raises(ApplyMainRulesetError, match="refusing to create or replace"):
        apply_main_ruleset(REPO, "fake-token", candidate(), apply=True, confirm_repository=REPO)
    assert all(method != "POST" for method, _, _ in calls)


def test_protected_main_without_verified_ruleset_requires_manual_reconciliation(monkeypatch):
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": True}
        if "/rulesets?" in url:
            return []
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    with pytest.raises(ApplyMainRulesetError, match="already reports protection"):
        apply_main_ruleset(REPO, "fake-token", candidate(), apply=True, confirm_repository=REPO)
    assert all(method != "POST" for method, _, _ in calls)


def test_existing_verified_ruleset_is_idempotent_and_never_posts(monkeypatch):
    current = detail()
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": True}
        if "/rulesets?" in url:
            return [current]
        if url.endswith("/rulesets/321"):
            return current
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    result = apply_main_ruleset(REPO, "fake-token", candidate(), apply=True, confirm_repository=REPO)

    assert result["status"] == "already_configured"
    assert result["ruleset_id"] == 321
    assert result["merge_enforcement_verified"] is False
    assert all(method != "POST" for method, _, _ in calls)



def test_unrelated_active_ruleset_is_resolved_by_detail_before_it_blocks_main(monkeypatch):
    # The list endpoint can omit conditions/rules; the detail endpoint is authoritative.
    summary = {"id": 77, "name": "dev-only policy", "target": "branch", "enforcement": "active"}
    dev_detail = {
        **summary,
        "conditions": {"ref_name": {"include": ["refs/heads/dev"], "exclude": []}},
        "bypass_actors": [],
        "rules": [],
    }
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": False}
        if "/rulesets?" in url:
            return [summary]
        if url.endswith("/rulesets/77"):
            return dev_detail
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    result = apply_main_ruleset(REPO, "fake-token", candidate(), apply=False)

    assert result["status"] == "dry_run"
    assert result["would_create"] is True
    assert ("GET", "https://api.github.com/repos/rumman52/Shuddho/rulesets/77", None) in calls


def test_apply_posts_once_then_verifies_detail_and_branch(monkeypatch):
    calls = []
    created = detail()

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if method == "GET" and url.endswith("/branches/main"):
            return {"name": "main", "protected": len([x for x in calls if x[0] == "POST"]) == 1}
        if method == "GET" and "/rulesets?" in url:
            return [created] if any(call[0] == "POST" for call in calls) else []
        if method == "POST" and url.endswith("/rulesets"):
            assert payload == candidate()
            return {"id": 321, "name": candidate()["name"]}
        if method == "GET" and url.endswith("/rulesets/321"):
            return created
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    result = apply_main_ruleset(REPO, "admin-token", candidate(), apply=True, confirm_repository=REPO)

    assert result["status"] == "configuration_applied_readback_verified"
    assert result["ruleset_id"] == 321
    assert result["configuration_readback_verified"] is True
    assert result["merge_enforcement_verified"] is False
    assert [method for method, _, _ in calls].count("POST") == 1
    assert calls[-1][0] == "GET" and calls[-1][1].endswith("/branches/main")



def test_uncertain_post_response_is_reconciled_before_operator_can_retry(monkeypatch):
    calls = []
    state = {"created": False}
    created = detail()

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if method == "GET" and url.endswith("/branches/main"):
            return {"name": "main", "protected": state["created"]}
        if method == "GET" and "/rulesets?" in url:
            return [created] if state["created"] else []
        if method == "POST" and url.endswith("/rulesets"):
            state["created"] = True  # Server committed, but response was lost.
            raise ApplyMainRulesetError("GitHub ruleset API unavailable (status=unavailable)")
        if method == "GET" and url.endswith("/rulesets/321"):
            return created
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    result = apply_main_ruleset(REPO, "admin-token", candidate(), apply=True, confirm_repository=REPO)

    assert result["status"] == "post_response_uncertain_but_readback_verified"
    assert result["ruleset_id"] == 321
    assert result["configuration_readback_verified"] is True
    assert result["merge_enforcement_verified"] is False
    assert [method for method, _, _ in calls].count("POST") == 1



def test_uncertain_post_without_readback_fails_closed_and_never_reposts(monkeypatch):
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if method == "GET" and url.endswith("/branches/main"):
            return {"name": "main", "protected": False}
        if method == "GET" and "/rulesets?" in url:
            return []
        if method == "POST" and url.endswith("/rulesets"):
            raise ApplyMainRulesetError("GitHub ruleset API unavailable (status=unavailable)")
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    with pytest.raises(ApplyMainRulesetError, match="outcome is uncertain.*do not retry blindly"):
        apply_main_ruleset(REPO, "admin-token", candidate(), apply=True, confirm_repository=REPO)
    assert [method for method, _, _ in calls].count("POST") == 1


def test_same_name_inactive_ruleset_is_not_silently_duplicated(monkeypatch):
    inactive = {
        "id": 88, "name": candidate()["name"], "target": "branch",
        "enforcement": "disabled", "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
    }
    calls = []

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/branches/main"):
            return {"name": "main", "protected": False}
        if "/rulesets?" in url:
            return [inactive]
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    with pytest.raises(ApplyMainRulesetError, match="desired name exists"):
        apply_main_ruleset(REPO, "admin-token", candidate(), apply=True, confirm_repository=REPO)
    assert all(method != "POST" for method, _, _ in calls)


def test_failed_readback_does_not_report_success_or_attempt_rollback(monkeypatch):
    calls = []
    bad = detail()
    bad["bypass_actors"] = [{"actor_id": 1, "actor_type": "RepositoryRole", "bypass_mode": "always"}]

    def fake(method, url, token, payload=None):
        calls.append((method, url, payload))
        if method == "GET" and url.endswith("/branches/main"):
            return {"name": "main", "protected": len([x for x in calls if x[0] == "POST"]) == 1}
        if method == "GET" and "/rulesets?" in url:
            return [bad] if any(call[0] == "POST" for call in calls) else []
        if method == "POST":
            return {"id": 321}
        if method == "GET" and url.endswith("/rulesets/321"):
            return bad
        raise AssertionError(f"unexpected API request: {method} {url}")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", fake)
    with pytest.raises(ApplyMainRulesetError, match="321.*read-back verification failed"):
        apply_main_ruleset(REPO, "admin-token", candidate(), apply=True, confirm_repository=REPO)
    assert [method for method, _, _ in calls].count("POST") == 1
    assert not any(method == "DELETE" for method, _, _ in calls)


def test_invalid_candidate_policy_is_rejected_before_network(monkeypatch):
    broken = candidate()
    broken["rules"] = [r for r in broken["rules"] if r.get("type") != "pull_request"]

    def never_call(*_args, **_kwargs):
        raise AssertionError("invalid policy must fail before API access")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", never_call)
    with pytest.raises(ApplyMainRulesetError, match="does not satisfy V-01"):
        apply_main_ruleset(REPO, "fake-token", broken, apply=False)


def test_rejects_non_target_repository_and_missing_token(monkeypatch):
    def never_call(*_args, **_kwargs):
        raise AssertionError("invalid input must fail before API access")

    monkeypatch.setattr("scripts.apply_main_ruleset._request_json", never_call)
    with pytest.raises(ApplyMainRulesetError, match="only supports"):
        apply_main_ruleset("owner/another-repo", "fake-token", candidate(), apply=False)
    with pytest.raises(ApplyMainRulesetError, match="missing GitHub token"):
        apply_main_ruleset(REPO, "", candidate(), apply=False)


@contextmanager
def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def test_ruleset_writer_never_replays_bearer_on_cross_origin_redirect():
    recipient_auth = []

    class Recipient(_Quiet):
        def do_GET(self):
            recipient_auth.append(self.headers.get("Authorization"))
            body = b'{"accepted":true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _serve(Recipient) as recipient:
        class Origin(_Quiet):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", recipient + "/collect")
                self.end_headers()

        with _serve(Origin) as origin:
            with pytest.raises(ApplyMainRulesetError, match="unavailable"):
                _request_json("GET", origin + "/repos/owner/repo", "fake-token")

    assert recipient_auth == []

def test_policy_template_preserves_branch_safeguards_with_only_original_ci():
    policy = candidate()
    assert {rule["type"] for rule in policy["rules"]} == {
        "deletion", "non_fast_forward", "pull_request", "required_status_checks",
    }
    check = next(rule["parameters"] for rule in policy["rules"] if rule["type"] == "required_status_checks")
    assert check == {
        "strict_required_status_checks_policy": True,
        "do_not_enforce_on_create": False,
        "required_status_checks": [{"context": "test-and-build", "integration_id": 15368}],
    }
    assert policy["bypass_actors"] == []


def test_operator_cannot_add_required_ci_checks():
    from scripts.apply_main_ruleset import _validate_candidate
    policy = candidate()
    checks = next(rule["parameters"]["required_status_checks"] for rule in policy["rules"] if rule["type"] == "required_status_checks")
    checks.append({"context": "coworker", "integration_id": 15368})
    with pytest.raises(ApplyMainRulesetError, match="original test-and-build"):
        _validate_candidate(policy)
