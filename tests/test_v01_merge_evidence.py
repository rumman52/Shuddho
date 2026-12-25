"""A merged PR with failed/late checks or no review must never look qualified."""
import pytest

from scripts.v01_merge_evidence import EvidenceError, inspect_premerge_evidence
from scripts.pr_ci_reuse import CI_PATH, ci_title
from scripts.pr_ci_scope import QUICK_JOBS, TEST_JOBS

HEAD = 'a' * 40
MERGE = '2026-10-20T18:42:34Z'


def evidence(*, run_conclusion='success', gate='success', gate_end='2026-10-20T18:30:38Z', reviews=None):
    pr = {'number': 519, 'merged_at': MERGE, 'head': {'sha': HEAD, 'ref': 'feature-safe', 'repo': {'id': 17}}, 'base': {'ref': 'main', 'repo': {'id': 34}}, 'user': {'login': 'proposing-author'}}
    run = {'head_sha': HEAD, 'head_branch': 'feature-safe', 'head_repository': {'id': 17}, 'repository': {'id': 34}, 'status': 'completed', 'conclusion': run_conclusion, 'event': 'pull_request', 'path': CI_PATH, 'display_title': ci_title(pr['number'], 'b' * 40)}
    jobs = [
        {'name': 'test-and-build', 'status': 'completed', 'conclusion': 'success', 'completed_at': '2026-10-20T18:05:33Z'},
        {'name': 'coworker', 'status': 'completed', 'conclusion': 'success', 'completed_at': '2026-10-20T18:30:27Z'},
        {'name': 'ci-merge-gate', 'status': 'completed', 'conclusion': gate, 'completed_at': gate_end},
    ]
    if reviews is None:
        reviews = [{'id': 1, 'state': 'APPROVED', 'commit_id': HEAD, 'submitted_at': '2026-10-20T18:20:00Z', 'author_association': 'COLLABORATOR', 'user': {'login': 'independent-person', 'type': 'User'}}]
    return pr, run, jobs, reviews


def test_reports_observed_519_incident_even_when_both_code_jobs_pass():
    pr, run, jobs, reviews = evidence(run_conclusion='failure', gate='failure', reviews=[])
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert result['classification'] == 'observed_governance_incident'
    assert 'ci-merge-gate:failure' in result['findings']
    assert 'no_independent_current_head_approval' in result['findings']
    assert 'native_policy_not_verified' in result['limitations']


def test_green_code_jobs_completed_after_merge_are_not_premerge_proof():
    pr, run, jobs, reviews = evidence(gate_end='2026-10-20T18:45:00Z')
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert 'ci-merge-gate:completed_after_merge' in result['findings']


def test_successful_premerge_checks_and_review_are_still_not_branch_protection_proof():
    result = inspect_premerge_evidence(*evidence())
    assert result['findings'] == []
    assert result['classification'] == 'no_incident_in_supplied_evidence'
    assert 'native_policy_not_verified' in result['limitations']


def test_review_only_evidence_requires_matching_earlier_test_results():
    pr, run, jobs, reviews = evidence()
    run.update(event="pull_request_review", path=CI_PATH, display_title=ci_title(pr["number"], "b" * 40))
    test_run = dict(run, event="pull_request", conclusion="failure")
    test_jobs = [dict(jobs[1], name=name) for name in TEST_JOBS]
    assert not inspect_premerge_evidence(pr, run, jobs[-1:], reviews, test_evidence=(test_run, test_jobs))["findings"]
    test_jobs[-1]["completed_at"] = "2026-10-20T18:35:00Z"
    result = inspect_premerge_evidence(pr, run, jobs[-1:], reviews, test_evidence=(test_run, test_jobs))
    assert "ci-merge-gate:completed_before_pr_tests" in result["findings"]
    test_run["display_title"] = ci_title(pr["number"], "c" * 40)
    with pytest.raises(EvidenceError, match="do not match"):
        inspect_premerge_evidence(pr, run, jobs[-1:], reviews, test_evidence=(test_run, test_jobs))


def test_doc_pr_premerge_evidence_omits_integration_jobs():
    pr, run, jobs, reviews = evidence()
    run.update(path=CI_PATH, display_title=ci_title(pr["number"], "b" * 40))
    tests = [dict(jobs[0], name=name) for name in QUICK_JOBS]
    tests[0]["steps"] = [{"name": "PR CI scope (docs)", "conclusion": "success"}]
    gate = jobs[-1:]
    assert not inspect_premerge_evidence(pr, run, tests + gate, reviews)["findings"]
    review_run = dict(run, event="pull_request_review")
    assert not inspect_premerge_evidence(pr, review_run, gate, reviews, test_evidence=(run, tests))["findings"]


@pytest.mark.parametrize('mutation', [
    lambda p,r,j,v: r.update(head_sha='b'*40),
    lambda p,r,j,v: p.update(head={'sha': 'bad'}),
    lambda p,r,j,v: r.update(status='in_progress'),
    lambda p,r,j,v: j.pop(),
    lambda p,r,j,v: j[0].update(completed_at='garbage'),
    lambda p,r,j,v: j.append(dict(j[0])),
    lambda p,r,j,v: v.append({'state':'APPROVED'}),
])
def test_unusable_evidence_is_not_silently_accepted(mutation):
    parts = evidence()
    mutation(*parts)
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(*parts)


def test_author_approval_does_not_count():
    pr, run, jobs, reviews = evidence()
    pr['user'] = {'login': 'proposing-author'}
    reviews[0]['user']['login'] = 'proposing-author'
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert 'no_independent_current_head_approval' in result['findings']


def test_old_head_review_does_not_count():
    pr, run, jobs, reviews = evidence()
    reviews[0]['commit_id'] = 'b' * 40
    assert 'no_independent_current_head_approval' in inspect_premerge_evidence(pr, run, jobs, reviews)['findings']


def test_latest_review_dismissal_revokes_approval():
    pr, run, jobs, reviews = evidence()
    reviews.append({**reviews[0], 'id': 2, 'state': 'DISMISSED', 'submitted_at': '2026-10-20T18:25:00Z'})
    assert 'no_independent_current_head_approval' in inspect_premerge_evidence(pr, run, jobs, reviews)['findings']


def test_review_without_submitted_at_cannot_prove_premerge_approval():
    pr, run, jobs, reviews = evidence()
    reviews[0].pop('submitted_at')
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(pr, run, jobs, reviews)


def test_unrelated_workflow_event_is_not_premerge_evidence():
    pr, run, jobs, reviews = evidence()
    run['event'] = 'push'
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(pr, run, jobs, reviews)


@pytest.mark.parametrize('mutation', [
    lambda p,r,j,v: r.update(head_branch='unrelated-feature'),
    lambda p,r,j,v: r.update(head_repository={'id': 99}),
    lambda p,r,j,v: r.update(repository={'id': 99}),
    lambda p,r,j,v: r.pop('head_branch'),
    lambda p,r,j,v: r.pop('head_repository'),
    lambda p,r,j,v: r.pop('repository'),
    lambda p,r,j,v: p['head'].pop('ref'),
    lambda p,r,j,v: p['head'].pop('repo'),
    lambda p,r,j,v: p['base'].pop('repo'),
])
def test_rejects_workflow_evidence_from_a_different_pr_provenance(mutation):
    # A shared head SHA is insufficient proof of the branch or repository that ran CI.
    parts = evidence()
    mutation(*parts)
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(*parts)


def test_approval_submitted_after_ci_merge_gate_finished_is_not_gate_proof():
    pr, run, jobs, reviews = evidence()
    reviews[0]['submitted_at'] = '2026-10-20T18:35:00Z'
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert result['classification'] == 'observed_governance_incident'
    assert 'ci-merge-gate:completed_before_independent_approval' in result['findings']


def test_multiple_late_approvals_are_not_premature_gate_proof():
    pr, run, jobs, reviews = evidence()
    reviews[0]['submitted_at'] = '2026-10-20T18:35:00Z'
    reviews.append({**reviews[0], 'id': 2, 'user': {
        'login': 'different-maintainer', 'type': 'User'
    }, 'submitted_at': '2026-10-20T18:38:00Z'})
    assert 'ci-merge-gate:completed_before_independent_approval' in (
        inspect_premerge_evidence(pr, run, jobs, reviews)['findings']
    )


def test_pre_gate_approval_remains_valid_with_another_late_approval():
    pr, run, jobs, reviews = evidence()
    reviews.append({**reviews[0], 'id': 2, 'user': {
        'login': 'different-maintainer', 'type': 'User'
    }, 'submitted_at': '2026-10-20T18:35:00Z'})
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert result['classification'] == 'no_incident_in_supplied_evidence'
    assert 'ci-merge-gate:completed_before_independent_approval' not in result['findings']


def test_late_reapproval_does_not_retroactively_qualify_old_gate():
    pr, run, jobs, reviews = evidence()
    reviews.append({**reviews[0], 'id': 2, 'state': 'DISMISSED',
                    'submitted_at': '2026-10-20T18:25:00Z'})
    reviews.append({**reviews[0], 'id': 3,
                    'submitted_at': '2026-10-20T18:35:00Z'})
    result = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert 'ci-merge-gate:completed_before_independent_approval' in result['findings']


def test_later_submitted_change_request_with_lower_id_revokes_approval():
    # Pending reviews may be created early (low ID) but submitted later.
    pr, run, jobs, reviews = evidence()
    reviews[0]['id'] = 50
    reviews.append({**reviews[0], 'id': 40, 'state': 'CHANGES_REQUESTED',
                    'submitted_at': '2026-10-20T18:25:00Z'})
    findings = inspect_premerge_evidence(pr, run, jobs, reviews)['findings']
    assert 'outstanding_independent_changes_requested' in findings
    assert 'no_independent_current_head_approval' in findings


def test_later_submitted_reapproval_with_lower_id_restores_pre_gate_approval():
    pr, run, jobs, reviews = evidence()
    reviews[0].update(id=50, state='CHANGES_REQUESTED',
                      submitted_at='2026-10-20T18:15:00Z')
    reviews.append({**reviews[0], 'id': 40, 'state': 'APPROVED',
                    'submitted_at': '2026-10-20T18:20:00Z'})
    assert inspect_premerge_evidence(pr, run, jobs, reviews)['findings'] == []


def test_later_submitted_old_head_approval_with_lower_id_invalidates_old_decision():
    pr, run, jobs, reviews = evidence()
    reviews[0]['id'] = 50
    reviews.append({**reviews[0], 'id': 40, 'commit_id': 'b' * 40,
                    'submitted_at': '2026-10-20T18:25:00Z'})
    assert 'no_independent_current_head_approval' in (
        inspect_premerge_evidence(pr, run, jobs, reviews)['findings']
    )


def test_same_instant_opposed_actionable_review_states_are_ambiguous():
    pr, run, jobs, reviews = evidence()
    reviews[0]['id'] = 50
    reviews.append({**reviews[0], 'id': 40, 'state': 'CHANGES_REQUESTED'})
    with pytest.raises(EvidenceError, match='ambiguous'):
        inspect_premerge_evidence(pr, run, jobs, reviews)


def test_post_merge_change_request_does_not_rewrite_historical_approval():
    pr, run, jobs, reviews = evidence()
    reviews.append({**reviews[0], 'id': 40, 'state': 'CHANGES_REQUESTED',
                    'submitted_at': '2026-10-20T18:50:00Z'})
    assert inspect_premerge_evidence(pr, run, jobs, reviews)['findings'] == []


@pytest.mark.parametrize("mutation", [
    lambda pr, run: pr["base"].update(ref="develop"),
    lambda pr, run: run.update(path=".github/workflows/other.yml"),
    lambda pr, run: run.update(display_title=ci_title(pr["number"] + 1, "b" * 40)),
    lambda pr, run: run.pop("display_title"),
    lambda pr, run: run.update(pull_requests=[{"number": pr["number"] + 1}]),
], ids=["target", "workflow", "different-pr", "missing-association", "unrelated-association"])
def test_historical_merge_rejects_unbound_pr_association(mutation):
    pr, run, jobs, reviews = evidence()
    mutation(pr, run)
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(pr, run, jobs, reviews)


def test_historical_legacy_run_can_use_exact_native_pr_association():
    pr, run, jobs, reviews = evidence()
    run.pop("display_title")
    run["pull_requests"] = [{
        "number": pr["number"], "head": pr["head"], "base": pr["base"],
    }]
    report = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert report["classification"] == "no_incident_in_supplied_evidence"
    assert report["pr_binding"] == "native_pr_association"
    assert "native_policy_not_verified" in report["limitations"]


@pytest.mark.parametrize("field", ["base", "head"])
def test_native_association_must_match_exact_branch_and_repository(field):
    from copy import deepcopy
    pr, run, jobs, reviews = evidence()
    row = {"number": pr["number"], "head": deepcopy(pr["head"]), "base": deepcopy(pr["base"])}
    row[field]["ref"] = "unrelated"
    run["pull_requests"] = [row]
    with pytest.raises(EvidenceError):
        inspect_premerge_evidence(pr, run, jobs, reviews)


def test_exact_title_with_empty_native_rows_remains_diagnostic():
    pr, run, jobs, reviews = evidence()
    run["pull_requests"] = []
    report = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert report["pr_binding"] == "canonical_ci_title"
    assert report["classification"] == "no_incident_in_supplied_evidence"


def test_exact_title_and_native_rows_corroborate():
    pr, run, jobs, reviews = evidence()
    run["pull_requests"] = [{"number": pr["number"], "head": pr["head"], "base": pr["base"]}]
    report = inspect_premerge_evidence(pr, run, jobs, reviews)
    assert report["pr_binding"] == "native_pr_association_and_ci_title"
    assert "native_policy_not_verified" in report["limitations"]


@pytest.mark.parametrize("mismatch", ["pr", "run"])
def test_cli_rejects_unrelated_requested_response_identity(monkeypatch, capsys, mismatch):
    import json
    from scripts import v01_merge_evidence as audit
    pr, run, _, _ = evidence()
    run["id"] = 123
    if mismatch == "pr":
        pr["number"] += 1
    else:
        run["id"] += 1

    def fetch(url, token):
        if "/pulls/" in url:
            return pr
        if "/runs/" in url:
            return run
        pytest.fail("unexpected evidence request")

    monkeypatch.setattr(audit, "_get_json", fetch)
    monkeypatch.setattr(audit, "_pages", lambda *a, **k: pytest.fail("unmatched response must stop before job reads"))
    monkeypatch.setattr("sys.argv", ["audit", "--repository", "rumman52/Shuddho",
                                   "--pr", "519", "--run", "123"])
    assert audit.main() == 2
    assert json.loads(capsys.readouterr().out)["classification"] == "evidence_unavailable"


@pytest.mark.parametrize("defect", [None, "wrong_repo", "wrong_sha", "wrong_event", "wrong_workflow",
    "wrong_job_run", "wrong_attempt", "duplicate_job", "missing_job", "skipped_required",
    "future_job", "early_gate", "truncated_jobs", "ref_changed", "rerun_changed"])
def test_staging_ci_receipt_is_bound_to_current_main_and_one_complete_attempt(defect):
    import copy
    from datetime import datetime, timedelta, timezone
    import httpx
    from scripts import staging_release_ci_evidence as collector
    from scripts.ruke_pilot_eval import REQUIRED_DAY9_CI

    now = datetime.now(timezone.utc)
    at = lambda seconds: (now + timedelta(seconds=seconds)).isoformat()
    revision = "a" * 40
    repo = {"id": 1178653125, "full_name": "rumman52/Shuddho"}
    branch = {"name": "main", "protected": True, "commit": {"sha": revision}}
    workflow = {"id": 42, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"}
    run_id = 123
    run = {"id": run_id, "run_attempt": 2, "workflow_id": 42, "name": "CI",
           "path": workflow["path"], "head_sha": revision, "head_branch": "main",
           "event": "push", "status": "completed", "conclusion": "success",
           "repository": repo, "head_repository": repo, "created_at": at(-120),
           "run_started_at": at(-110), "updated_at": at(-10),
           "html_url": f"https://github.com/rumman52/Shuddho/actions/runs/{run_id}"}
    jobs = [{"id": index + 1, "run_id": run_id, "run_attempt": 2, "head_sha": revision,
             "name": key, "status": "completed", "conclusion": "success",
             "started_at": at(-30 if key == "ci-merge-gate" else -100),
             "completed_at": at(-20 if key == "ci-merge-gate" else -40)}
            for index, key in enumerate(sorted(REQUIRED_DAY9_CI))]
    jobs.append({"id": 99, "run_id": run_id, "run_attempt": 2, "head_sha": revision,
                 "name": "PR head ancestry", "status": "completed", "conclusion": "skipped",
                 "started_at": None, "completed_at": None})
    if defect == "wrong_repo": run["repository"] = {**repo, "id": 12}
    if defect == "wrong_sha": run["head_sha"] = "b" * 40
    if defect == "wrong_event": run["event"] = "pull_request"
    if defect == "wrong_workflow": run["workflow_id"] = 43
    if defect == "wrong_job_run": jobs[0]["run_id"] = 124
    if defect == "wrong_attempt": jobs[0]["run_attempt"] = 1
    if defect == "duplicate_job": jobs.append({**jobs[0], "id": 100})
    if defect == "missing_job": jobs.pop(0)
    if defect == "skipped_required": jobs[0]["conclusion"] = "skipped"
    if defect == "future_job": jobs[0]["completed_at"] = at(60)
    if defect == "early_gate": next(j for j in jobs if j["name"] == "ci-merge-gate")["started_at"] = at(-90)
    responses = []
    def handler(request):
        assert request.method == "GET" and request.url.host == "api.github.com"
        path = request.url.path
        responses.append(path)
        if path.endswith("/branches/main"):
            observed = copy.deepcopy(branch)
            if defect == "ref_changed" and responses.count(path) == 2:
                observed["commit"]["sha"] = "b" * 40
            return httpx.Response(200, json=observed)
        if path.endswith("/workflows/ci.yml"):
            return httpx.Response(200, json=workflow)
        if path.endswith("/runs/123"):
            observed = copy.deepcopy(run)
            if defect == "rerun_changed" and responses.count(path) == 2:
                observed["run_attempt"] = 3
            return httpx.Response(200, json=observed)
        if path.endswith("/runs/123/attempts/2/jobs"):
            return httpx.Response(200, json={"total_count": len(jobs) + (1 if defect == "truncated_jobs" else 0), "jobs": jobs})
        raise AssertionError(path)
    context = {"release_id": "pilot", "source_revision": revision, "rollout_manifest_sha256": "b" * 64}
    with httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)) as client:
        if defect is None:
            receipt = collector.build_release_ci_receipt(client, context, run_id, now=now)
            assert receipt["status"] == "passed"
            assert receipt["required_checks"] == dict.fromkeys(sorted(REQUIRED_DAY9_CI), "success")
            assert receipt["rollout_manifest_sha256"] == context["rollout_manifest_sha256"]
            assert receipt["exercise_started_at"] == run["run_started_at"]
            assert receipt["workflow_run_url"] == run["html_url"]
            assert receipt["native_governance_verified"] is False
            assert receipt["evidence_ref"].startswith("sha256:")
        else:
            with pytest.raises(collector.CIReceiptError):
                collector.build_release_ci_receipt(client, context, run_id, now=now)


def test_staging_ci_release_inputs_hash_original_reviewed_rollout(tmp_path):
    import hashlib
    import json
    from scripts import staging_release_ci_evidence as collector
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS
    from test_cohort_release_gate import rollout
    candidate = rollout(users=5)
    for key in RUNTIME_CAPABILITY_KEYS:
        candidate["capabilities"].setdefault(key, False)
    raw = json.dumps(candidate, indent=4).encode()
    path = tmp_path / "rollout.json"
    path.write_bytes(raw)
    context = collector.release_inputs(path, "a" * 40)
    assert context["rollout_manifest_sha256"] == hashlib.sha256(raw).hexdigest()
    assert context["source_revision"] == "a" * 40
    candidate["capabilities"].pop("projects")
    path.write_text(json.dumps(candidate))
    with pytest.raises(collector.CIReceiptError):
        collector.release_inputs(path, "a" * 40)


@pytest.mark.parametrize("failure", [False, True])
def test_ci_cli_writes_only_fresh_private_receipts_without_claiming_governance(monkeypatch, tmp_path, failure):
    import json
    import stat
    import sys
    from contextlib import nullcontext
    from scripts import staging_release_ci_evidence as collector
    token = "synthetic-not-real"
    base, out, standalone = tmp_path / "old.json", tmp_path / "new.json", tmp_path / "ci.json"
    base.write_text('{"ci":{"status":"passed","evidence":"old"},"database":{"status":"partial"}}')
    monkeypatch.setenv("GITHUB_TOKEN", token)
    monkeypatch.setattr(collector, "release_inputs", lambda *_: {})
    def client(**kwargs):
        assert kwargs["base_url"] == collector.API_ORIGIN
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return nullcontext(object())
    monkeypatch.setattr(collector.httpx, "Client", client)
    calls = []
    def collect(*_args):
        calls.append("collect")
        if failure:
            raise collector.CIReceiptError("CI attempt incomplete")
        return {"status": "passed", "evidence": "synthetic current",
                "native_governance_verified": False}
    monkeypatch.setattr(collector, "build_release_ci_receipt", collect)
    monkeypatch.setattr(sys, "argv", ["ci", "--rollout", str(tmp_path / "rollout.json"),
        "--source-revision", "a" * 40, "--run-id", "123", "--base-evidence", str(base),
        "--output", str(out), "--ci-output", str(standalone)])
    assert collector.main() == int(failure)
    if failure:
        assert not out.exists() and not standalone.exists()
    else:
        report = json.loads(out.read_bytes())
        receipt = json.loads(standalone.read_bytes())
        assert report["ci"] == receipt and report["database"]["status"] == "partial"
        assert receipt["native_governance_verified"] is False
        assert "native_governance" not in receipt
        assert stat.S_IMODE(out.stat().st_mode) == stat.S_IMODE(standalone.stat().st_mode) == 0o600
        original = out.read_bytes()
        assert collector.main() == 1
        assert out.read_bytes() == original
    assert calls == ["collect"] and token not in base.read_text()
    assert base.read_text() == '{"ci":{"status":"passed","evidence":"old"},"database":{"status":"partial"}}'


def test_ci_collector_refuses_unapproved_http_origin_before_request():
    import httpx
    from scripts import staging_release_ci_evidence as collector
    def handler(_request):
        pytest.fail("credentials must not reach another origin")
    with httpx.Client(base_url="https://other.example.test", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(collector.CIReceiptError, match="pinned repository"):
            collector.read_native_json(client, collector.ROOT + "/branches/main")
