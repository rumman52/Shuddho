from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for cohort admission staging tests")
jwt = pytest.importorskip("jwt", reason="Install the coworker extra for cohort admission staging tests")

from scripts import staging_cohort_admission as admission
from services.coworker.auth import Principal


ISSUER = "https://identity.example.test/auth/v1"


def token(subject: str, issuer: str = ISSUER) -> str:
    return jwt.encode({"iss": issuer, "sub": subject}, key="", algorithm="none")


def settings(*, allowed=(), enforced=True, max_users=25):
    return SimpleNamespace(
        auth_issuer=ISSUER,
        cohort_enforced=enforced,
        cohort_account_ids=frozenset(allowed),
        cohort_max_users=max_users,
    )


def test_token_account_id_matches_server_principal_mapping():
    value = admission.token_account_id(token("alice"), settings())
    assert value == Principal(ISSUER, "alice", 0).account_id


def test_token_account_id_rejects_wrong_issuer():
    with pytest.raises(admission.CohortAdmissionFailure, match="issuer"):
        admission.token_account_id(token("alice", "https://other.example.test"), settings())


def test_cohort_configuration_requires_invited_and_denied_boundaries():
    invited = Principal(ISSUER, "alice", 0).account_id
    denied = Principal(ISSUER, "bob", 0).account_id
    admission.require_configuration(settings(allowed={invited}), invited, denied)

    with pytest.raises(admission.CohortAdmissionFailure, match="must be true"):
        admission.require_configuration(settings(allowed={invited}, enforced=False), invited, denied)

    other = Principal(ISSUER, "charlie", 0).account_id
    with pytest.raises(admission.CohortAdmissionFailure, match="not in the backend cohort allowlist"):
        admission.require_configuration(settings(allowed={other}), invited, denied)

    with pytest.raises(admission.CohortAdmissionFailure, match="unexpectedly in"):
        admission.require_configuration(settings(allowed={invited, denied}), invited, denied)


def test_merge_evidence_preserves_existing_release_proof(tmp_path):
    base = tmp_path / "evidence.json"
    base.write_text(
        '{"ci":{"status":"passed","evidence":"run-1"}}',
        encoding="utf-8",
    )
    result = admission.merge_evidence(
        base,
        {"cohort_admission": {"status": "passed", "evidence": "staging-cohort"}},
    )
    assert result["ci"]["status"] == "passed"
    assert result["cohort_admission"]["status"] == "passed"


def test_release_bound_admission_requires_matching_account_and_runtime(tmp_path, monkeypatch):
    import httpx
    import hashlib
    from scripts import staging_release_freeze as freeze
    from services.coworker.runtime_identity import WORKER_IDENTITY_KEYS, canonical_sha256

    revision = "a" * 40
    invited = Principal(ISSUER, "alice", 0).account_id
    denied = Principal(ISSUER, "bob", 0).account_id
    flags = {key: key in {"coworker", "work_services"} for key in freeze.RUNTIME_CAPABILITY_KEYS}
    rollout = {"release_id": "candidate", "environment": "production",
               "capabilities": flags, "cohort": {"max_users": 5}, "action_providers": []}
    identity = {
        "schema_version": 3, "environment": "staging", "source_revision": revision,
        "build_digest": "b" * 64, "schema_revision": freeze.EXPECTED_SCHEMA_REVISION,
        "model_provider": "deepseek", "model_id": "deepseek-flash",
        "task_queue": "synthetic-queue",
        "capabilities": {**flags, "grounded_conversation_replies": False},
        "reviewed_skills": {"research": {
            "state": "unselected", "publication_version": None,
            "publication_sha256": None, "review_sha256": None,
            "source_revision": None, "task_workflow_version": None, "generation": None}},
        "action_providers": [],
        "cohort": {"enforced": True, "configured_members": 1, "max_users": 5},
        "canonical_only_capabilities": {"suggestion_model_relevance": False},
    }
    identity["runtime_identity_sha256"] = canonical_sha256(identity)
    workers = [{key: identity[key] for key in WORKER_IDENTITY_KEYS}]
    manifest = {**identity, "worker_fleet_ready": True, "blocked_worker_count": 0,
                "worker_inventory": workers, "worker_inventory_sha256": canonical_sha256(workers)}
    config = settings(allowed={invited}, max_users=5)
    config.source_revision = revision
    context = {"release_id": "candidate", "source_revision": revision,
               "rollout_manifest_sha256": hashlib.sha256(b"reviewed rollout").hexdigest(),
               "exercise_started_at": "2026-12-25T00:00:00+00:00"}
    cases = [
        ("valid", None), ("wrong owner", "Invited"),
        ("bad denial", "Nonmember"), ("runtime drift", "runtime"),
    ]
    for scenario, failure in cases:
        calls = []
        db_checks = []
        def handler(request):
            calls.append(request.url.path)
            if request.url.path == "/api/v1/runtime-manifest/v3":
                observed = dict(manifest)
                if scenario == "runtime drift" and calls.count(request.url.path) == 2:
                    observed["source_revision"] = "c" * 40
                return httpx.Response(200, json=observed)
            if request.headers["Authorization"] == "Bearer " + token("alice"):
                return httpx.Response(200, json={"account_id": denied if scenario == "wrong owner" else invited})
            return httpx.Response(403, json={"error": [] if scenario == "bad denial" else {"code": "cohort_not_enabled"}})
        monkeypatch.setattr(admission, "assert_denied_unprovisioned", lambda s, owner: db_checks.append(owner))
        with httpx.Client(base_url="https://staging.example.test", transport=httpx.MockTransport(handler)) as client:
            if failure:
                with pytest.raises(admission.CohortAdmissionFailure, match=failure):
                    admission.qualify_release_admission(client, config, token("alice"), token("bob"),
                        invited, denied, rollout, context, canonical_sha256(manifest))
            else:
                receipt = admission.qualify_release_admission(client, config, token("alice"), token("bob"),
                    invited, denied, rollout, context, canonical_sha256(manifest))
                assert receipt["status"] == "passed"
                assert receipt["release_id"] == context["release_id"]
                assert receipt["source_revision"] == revision
                assert receipt["rollout_manifest_sha256"] == context["rollout_manifest_sha256"]
                assert receipt["exercise_started_at"] == context["exercise_started_at"]
                assert receipt["runtime_manifest_sha256"] == canonical_sha256(manifest)
                assert db_checks == [denied, denied]
                assert calls == ["/api/v1/runtime-manifest/v3", "/api/v1/me", "/api/v1/me",
                                 "/api/v1/runtime-manifest/v3"]


def test_read_release_inputs_hashes_original_rollout(tmp_path):
    import hashlib
    import json
    from test_cohort_release_gate import rollout
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS

    config = settings(max_users=5)
    config.source_revision = "a" * 40
    candidate = rollout(users=5)
    for key in RUNTIME_CAPABILITY_KEYS:
        candidate["capabilities"].setdefault(key, False)
    path = tmp_path / "rollout.json"
    raw = json.dumps(candidate, indent=4).encode()
    path.write_bytes(raw)
    actual, context = admission.read_release_inputs(config, path, "b" * 64)
    assert actual == candidate
    assert context["rollout_manifest_sha256"] == hashlib.sha256(raw).hexdigest()
    assert context["source_revision"] == config.source_revision
    with pytest.raises(admission.CohortAdmissionFailure):
        admission.read_release_inputs(config, path, "invalid")
    config.cohort_max_users = 6
    with pytest.raises(admission.CohortAdmissionFailure):
        admission.read_release_inputs(config, path, "b" * 64)


@pytest.mark.parametrize("bad", ["guard", "synthetic", "environment", "api", "issuer", "audience", "db"])
def test_release_target_refuses_unapproved_destinations(monkeypatch, bad):
    from scripts.staging_prerequisite_preflight import STAGING_DB_HOST, STAGING_DB_USER
    config = settings()
    config.environment = "production" if bad == "environment" else "staging"
    config.auth_issuer = "https://other.example.test" if bad == "issuer" else admission.EXPECTED_AUTH_ISSUER
    config.auth_audience = "other" if bad == "audience" else admission.EXPECTED_AUTH_AUDIENCE
    origin = "https://other.example.test" if bad == "api" else admission.EXPECTED_STAGING_API_ORIGIN
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_COHORT_ADMISSION", "false" if bad == "guard" else "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "false" if bad == "synthetic" else "true")
    host = "other.example.test" if bad == "db" else STAGING_DB_HOST
    monkeypatch.setenv("SHUDDHO_COWORKER_DATABASE_URL",
        f"postgresql://{STAGING_DB_USER}:synthetic@{host}:5432/postgres?sslmode=verify-full&sslrootcert=infra/supabase-root-2021.pem")
    with pytest.raises((admission.CohortAdmissionFailure, admission.PreflightFailure)):
        admission.require_release_target(config, origin)


def test_bound_cli_never_replaces_prior_evidence(tmp_path, monkeypatch):
    import sys
    invited = Principal(ISSUER, "alice", 0).account_id
    config = settings(allowed={invited}, max_users=5)
    monkeypatch.setattr(admission.Settings, "from_env", lambda: config)
    monkeypatch.setattr(admission, "require_release_target", lambda *_: None)
    monkeypatch.setattr(admission, "read_release_inputs", lambda *_: ({}, {}))
    monkeypatch.setattr(admission, "qualify_release_admission",
                        lambda *a, **kw: pytest.fail("must not operate over old evidence"))
    output = tmp_path / "prior.json"
    output.write_text("original")
    monkeypatch.setenv("SHUDDHO_STAGING_API_BASE_URL", "https://staging.example.test")
    monkeypatch.setenv("SHUDDHO_STAGING_TOKEN_A", token("alice"))
    monkeypatch.setenv("SHUDDHO_STAGING_TOKEN_DENIED", token("bob"))
    monkeypatch.setattr(sys, "argv", ["admission", "--rollout", str(tmp_path / "rollout.json"),
        "--runtime-manifest-sha256", "b" * 64, "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        admission.main()
    assert error.value.code == 1
    assert output.read_text() == "original"


@pytest.mark.parametrize("fail", [False, True])
def test_bound_cli_publication_is_private_and_only_after_fresh_pass(tmp_path, monkeypatch, fail):
    import json
    import stat
    import sys

    invited = Principal(ISSUER, "alice", 0).account_id
    config = settings(allowed={invited}, max_users=5)
    monkeypatch.setattr(admission.Settings, "from_env", lambda: config)
    monkeypatch.setattr(admission, "require_release_target", lambda *_: None)
    monkeypatch.setattr(admission, "read_release_inputs", lambda *_: ({}, {"release_id": "candidate"}))
    def qualify(*args):
        if fail:
            raise admission.CohortAdmissionFailure("synthetic runtime mismatch")
        return {"status": "passed", "release_id": args[7]["release_id"]}
    monkeypatch.setattr(admission, "qualify_release_admission", qualify)
    base = tmp_path / "base.json"
    base.write_text('{"ci":{"status":"passed"}}')
    output = tmp_path / "new.json"
    monkeypatch.setenv("SHUDDHO_STAGING_API_BASE_URL", "https://staging.example.test")
    monkeypatch.setenv("SHUDDHO_STAGING_TOKEN_A", token("alice"))
    monkeypatch.setenv("SHUDDHO_STAGING_TOKEN_DENIED", token("bob"))
    monkeypatch.setattr(sys, "argv", ["admission", "--rollout", str(tmp_path / "rollout.json"),
        "--runtime-manifest-sha256", "b" * 64, "--base-evidence", str(base), "--output", str(output)])
    if fail:
        with pytest.raises(SystemExit):
            admission.main()
        assert not output.exists()
    else:
        admission.main()
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
        assert json.loads(output.read_text()) == {
            "ci": {"status": "passed"},
            "cohort_admission": {"status": "passed", "release_id": "candidate"},
        }
    assert base.read_text() == '{"ci":{"status":"passed"}}'
