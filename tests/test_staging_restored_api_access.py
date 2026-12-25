"""Source-only regression contracts for authenticated isolated restore readback."""
from __future__ import annotations

import base64
import hashlib
import json
import time

import httpx
import pytest

from scripts import staging_restored_api_access as access
from scripts import staging_release_freeze as freeze
from services.coworker.runtime_identity import WORKER_IDENTITY_KEYS, canonical_sha256


ISSUER = "https://bsmbvjenpvcyfjzwtuax.supabase.co/auth/v1"
AUDIENCE = "authenticated"
SOURCE_API = "https://shuddho-api-staging.onrender.com"
RESTORE_API = "https://restored.example.test"
SHA = "a" * 40
DATA = b"restored synthetic document exact bytes\n"
DOC = "11111111-1111-4111-8111-111111111111"
TASK = "22222222-2222-4222-8222-222222222222"


def _runtime():
    identity = {
        "schema_version": 3, "environment": "staging", "source_revision": SHA,
        "build_digest": "b" * 64, "schema_revision": freeze.EXPECTED_SCHEMA_REVISION,
        "model_provider": "deepseek", "model_id": "deepseek-flash",
        "task_queue": "shuddho-documents-v1",
        "capabilities": {key: key == "coworker" for key in freeze.API_RUNTIME_CAPABILITY_KEYS},
        "reviewed_skills": {"research": {
            "state": "unselected", "publication_version": None,
            "publication_sha256": None, "review_sha256": None,
            "source_revision": None, "task_workflow_version": None, "generation": None,
        }},
        "action_providers": [],
        "cohort": {"enforced": True, "configured_members": 2, "max_users": 2},
        "canonical_only_capabilities": {"suggestion_model_relevance": False},
    }
    identity["runtime_identity_sha256"] = canonical_sha256(identity)
    workers = [{key: identity[key] for key in WORKER_IDENTITY_KEYS}]
    return {**identity, "worker_fleet_ready": True, "blocked_worker_count": 0,
            "worker_inventory": workers, "worker_inventory_sha256": canonical_sha256(workers)}


def _expected_runtime():
    runtime = _runtime()
    return {**{key: runtime[key] for key in WORKER_IDENTITY_KEYS},
            "runtime_manifest_sha256": canonical_sha256(runtime)}


def _token(subject: str) -> str:
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()
    claims = {
        "iss": ISSUER, "aud": AUDIENCE, "sub": subject,
        "iat": int(time.time()) - 1, "exp": int(time.time()) + 3600,
        "role": "authenticated",
    }
    return part({"alg": "RS256", "kid": "test-asymmetric-key"}) + "." + part(claims) + ".signed"


A = _token("owner-A-subject")
B = _token("owner-B-subject")
OWNER_A = hashlib.sha256(json.dumps([ISSUER, "owner-A-subject"]).encode()).hexdigest()


def _client(*, foreign_document=404, leak_listing=False, foreign_task=404,
            tamper_bytes=False, bad_revision=False, a_account=OWNER_A,
            redirect_owner=False, runtime_changes=None, legacy=False, v3_missing=False):
    def handle(request: httpx.Request) -> httpx.Response:
        url = request.url.path
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        owner = "A" if token == A else "B" if token == B else "unknown"
        if url == "/api/v1/runtime-manifest":
            assert legacy or v3_missing, "unexpected downgrade to v2 endpoint"
            return httpx.Response(200, json={
                "schema_version": 2, "environment": "staging",
                "source_revision": SHA,
            })
        if url == "/api/v1/runtime-manifest/v3":
            if v3_missing:
                return httpx.Response(404)
            assert not legacy
            runtime = _runtime()
            if bad_revision:
                runtime["source_revision"] = "f" * 40
            runtime.update(runtime_changes or {})
            return httpx.Response(200, json=runtime)
        if url == "/api/v1/me":
            sub = "owner-A-subject" if owner == "A" else "owner-B-subject"
            account = a_account if owner == "A" else hashlib.sha256(
                json.dumps([ISSUER, sub]).encode()
            ).hexdigest()
            return httpx.Response(200, json={"account_id": account, "workspace_id": "workspace-" + sub})
        if url == f"/api/v1/documents/{DOC}/content":
            if owner == "B":
                return httpx.Response(foreign_document)
            if redirect_owner:
                return httpx.Response(302, headers={"location": SOURCE_API + url})
            return httpx.Response(200, content=DATA + (b"wrong" if tamper_bytes else b""))
        if url == "/api/v1/documents":
            docs = [{"id": DOC}] if owner == "B" and leak_listing else []
            return httpx.Response(200, json={"documents": docs})
        if url == f"/api/v1/tasks/{TASK}":
            return httpx.Response(foreign_task) if owner == "B" else httpx.Response(
                200, json={"id": TASK, "state": "cancelled"},
            )
        raise AssertionError((url, owner))
    return httpx.Client(base_url=RESTORE_API, transport=httpx.MockTransport(handle), follow_redirects=False)


def _probe(monkeypatch, *, legacy=False, **overrides):
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")
    with _client(legacy=legacy, **overrides) as client:
        return access.attest_restored_api_access(
            client, A, B,
            source_origin=SOURCE_API, restored_origin=RESTORE_API,
            approved_restored_origin_sha256=hashlib.sha256(RESTORE_API.encode()).hexdigest(),
            expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
            document_sha256=hashlib.sha256(DATA).hexdigest(), document_size=len(DATA),
            source_revision=SHA, expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            runtime_schema_version=2 if legacy else 3,
            expected_runtime=None if legacy else _expected_runtime(),
        )


def test_restored_api_requires_actual_a_bytes_and_distinct_b_denials(monkeypatch):
    proof = _probe(monkeypatch)
    assert proof["status"] == "verified"
    assert proof["runtime_schema_version"] == 3
    assert proof["runtime_manifest_sha256"] == _expected_runtime()["runtime_manifest_sha256"]
    assert proof["worker_inventory_sha256"] == _runtime()["worker_inventory_sha256"]
    assert proof["runtime_identity"] == {key: _runtime()[key] for key in WORKER_IDENTITY_KEYS}
    assert proof["owner_a_document_sha256"] == hashlib.sha256(DATA).hexdigest()
    assert proof["owner_a_document_bytes"] == len(DATA)
    assert proof["owner_a_document_retrievable"] is True
    assert proof["owner_b_document_denied"] is True
    assert proof["owner_b_document_unlisted"] is True
    assert proof["owner_a_cancelled_task_verified"] is True
    assert proof["owner_b_task_denied"] is True
    assert proof["owner_a_identity_verified"] is True
    assert proof["owner_b_identity_verified"] is True
    assert proof["source_api_origin_sha256"] != proof["restored_api_origin_sha256"]
    assert not any("token" in key.lower() for key in proof)


@pytest.mark.parametrize("scenario", [
    {"foreign_document": 200},
    {"leak_listing": True},
    {"foreign_task": 200},
    {"tamper_bytes": True},
    {"bad_revision": True},
    {"a_account": "incorrect-owner"},
    {"redirect_owner": True},
])
def test_restored_api_rejects_leak_or_wrong_runtime_or_bytes(monkeypatch, scenario):
    with pytest.raises(access.RestoredAPIReadbackFailure):
        _probe(monkeypatch, **scenario)


def test_restored_api_rejects_missing_explicit_guards_before_first_request(monkeypatch):
    monkeypatch.delenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", raising=False)
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")
    with _client() as client:
        with pytest.raises(access.RestoredAPIReadbackFailure, match="guard"):
            access.attest_restored_api_access(
                client, A, B, source_origin=SOURCE_API, restored_origin=RESTORE_API,
            approved_restored_origin_sha256=hashlib.sha256(RESTORE_API.encode()).hexdigest(),
                expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
                document_sha256=hashlib.sha256(DATA).hexdigest(), document_size=len(DATA),
                source_revision=SHA, expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )


@pytest.mark.parametrize("restored_origin,source_origin", [
    (SOURCE_API, SOURCE_API),
    ("http://restored.example.test", SOURCE_API),
    ("https://localhost", SOURCE_API),
    ("https://user:pass@restored.example.test", SOURCE_API),
    ("https://restored.example.test/surprise", SOURCE_API),
    ("https://127.0.0.1", SOURCE_API),
    ("https://169.254.169.254", SOURCE_API),
    ("https://10.0.0.2", SOURCE_API),
    ("https://metadata.google.internal", SOURCE_API),
])
def test_restored_api_requires_distinct_public_https_origin(monkeypatch, restored_origin, source_origin):
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")
    with _client() as client:
        with pytest.raises(access.RestoredAPIReadbackFailure):
            access.attest_restored_api_access(
                client, A, B, source_origin=source_origin, restored_origin=restored_origin,
                approved_restored_origin_sha256=hashlib.sha256(restored_origin.encode()).hexdigest(),
                expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
                document_sha256=hashlib.sha256(DATA).hexdigest(), document_size=len(DATA),
                source_revision=SHA, expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )



@pytest.mark.parametrize("wrong_a,wrong_b", [
    (_token("wrong-source-owner"), B),
    (A, A),
    (A, _token("owner-A-subject")),
])
def test_wrong_restored_owner_tokens_fail_before_any_credentialed_request(
    monkeypatch, wrong_a, wrong_b,
):
    """Operator must reject wrong owner/duplicate subject before sending JWTs."""
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")

    def forbidden_transport(request):
        pytest.fail("Do not send unmanaged or wrong-owner tokens to the restored HTTPS API")

    with httpx.Client(
        base_url=RESTORE_API,
        transport=httpx.MockTransport(forbidden_transport),
        follow_redirects=False,
    ) as client:
        with pytest.raises(access.RestoredAPIReadbackFailure, match="owner|subject|token"):
            access.attest_restored_api_access(
                client, wrong_a, wrong_b,
                source_origin=SOURCE_API, restored_origin=RESTORE_API,
            approved_restored_origin_sha256=hashlib.sha256(RESTORE_API.encode()).hexdigest(),
                expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
                document_sha256=hashlib.sha256(DATA).hexdigest(),
                document_size=len(DATA), source_revision=SHA,
                expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )


@pytest.mark.parametrize(("issuer", "audience"), [
    ("https://unapproved.example.test/auth/v1", AUDIENCE),
    (ISSUER, "service_role"),
])
def test_restored_api_rejects_unapproved_managed_identity_provider_before_network(
    monkeypatch, issuer, audience,
):
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")

    with httpx.Client(
        base_url=RESTORE_API, follow_redirects=False,
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Wrong issuer or audience bearer reached the network")
        ),
    ) as client:
        with pytest.raises(access.RestoredAPIReadbackFailure, match="issuer|audience"):
            access.attest_restored_api_access(
                client, A, B,
                source_origin=SOURCE_API, restored_origin=RESTORE_API,
                approved_restored_origin_sha256=hashlib.sha256(RESTORE_API.encode()).hexdigest(),
                expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
                document_sha256=hashlib.sha256(DATA).hexdigest(),
                document_size=len(DATA), source_revision=SHA,
                expected_issuer=issuer, expected_audience=audience,
            )


@pytest.mark.parametrize("changes", [
    {"schema_version": 2},
    {"source_revision": "f" * 40},
    {"build_digest": "f" * 64},
    {"schema_revision": "0072_merge_0071_heads"},
    {"model_provider": "gemma"},
    {"model_id": "other-model"},
    {"task_queue": "other-queue"},
    {"runtime_identity_sha256": "f" * 64},
    {"worker_fleet_ready": False},
    {"blocked_worker_count": 1},
    {"blocked_worker_count": False},
    {"worker_inventory": []},
    {"worker_inventory": [{**_runtime()["worker_inventory"][0], "source_revision": "f" * 40}]},
    {"worker_inventory_sha256": "f" * 64},
    {"capabilities": {**_runtime()["capabilities"], "coworker": False}},
    {"worker_inventory": _runtime()["worker_inventory"] * 2,
     "worker_inventory_sha256": canonical_sha256(_runtime()["worker_inventory"] * 2)},
])
def test_restored_v3_rejects_mismatched_identity_or_inventory(monkeypatch, changes):
    with pytest.raises(access.RestoredAPIReadbackFailure):
        _probe(monkeypatch, runtime_changes=changes)


def test_restored_v3_never_falls_back_to_v2(monkeypatch):
    with pytest.raises(access.RestoredAPIReadbackFailure):
        _probe(monkeypatch, v3_missing=True)


def test_explicit_legacy_readback_is_not_v3_evidence(monkeypatch):
    proof = _probe(monkeypatch, legacy=True)
    assert proof["runtime_schema_version"] == 2
    assert "runtime_manifest_sha256" not in proof


def test_restored_v3_recomputes_runtime_identity_even_if_expected_hash_is_spoofed():
    runtime = _runtime()
    runtime["capabilities"]["coworker"] = False
    expected = _expected_runtime()
    expected["runtime_manifest_sha256"] = canonical_sha256(runtime)
    with pytest.raises(access.RestoredAPIReadbackFailure, match="identity digest"):
        access._verify_v3_runtime(runtime, expected)


def test_restored_v3_requires_candidate_before_network(monkeypatch):
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_RESTORED_API_READBACK", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "true")
    with httpx.Client(
        base_url=RESTORE_API, follow_redirects=False,
        transport=httpx.MockTransport(lambda _: pytest.fail("Unbound candidate reached network")),
    ) as client:
        with pytest.raises(access.RestoredAPIReadbackFailure, match="reviewed v3 candidate"):
            access.attest_restored_api_access(
                client, A, B, source_origin=SOURCE_API, restored_origin=RESTORE_API,
                approved_restored_origin_sha256=hashlib.sha256(RESTORE_API.encode()).hexdigest(),
                expected_owner_id=OWNER_A, document_id=DOC, task_id=TASK,
                document_sha256=hashlib.sha256(DATA).hexdigest(), document_size=len(DATA),
                source_revision=SHA, expected_issuer=ISSUER, expected_audience=AUDIENCE,
            )
