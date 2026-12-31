"""Only synthetic credentials and in-memory transports are used here."""

import asyncio
from dataclasses import replace
import logging

import httpx
import pytest

from services.api.shuddho_api.llm_provider import resolve_llm_config
from services.coworker.config import Settings


@pytest.fixture
def configured(monkeypatch):
    for key, value in {
        "SHUDDHO_COWORKER_ENV": "development",
        "SHUDDHO_AUTH_ISSUER": "https://auth.example.test",
        "SHUDDHO_COWORKER_DATABASE_URL": "sqlite://",
        "SHUDDHO_COWORKER_STORAGE": "local",
        "SHUDDHO_LLM_PROVIDER": "deepseek",
        "DEEPSEEK_MODEL": " deepseek-flash ",
        "DEEPSEEK_API_KEY": " Bearer fixture-token-only  ",
    }.items():
        monkeypatch.setenv(key, value)
    return Settings.from_env()


def test_both_processes_load_the_same_raw_credential(configured):
    writing = resolve_llm_config()
    assert writing.api_key == configured.deepseek_api_key == "fixture-token-only"
    assert writing.model == configured.deepseek_model == "deepseek-flash"
    assert "fixture-token-only" not in repr(configured) + repr(writing)


@pytest.mark.parametrize("bad", ["Bearer ", "Bearer Bearer token", "one\ntwo", "two words", "a\x00b"])
def test_bad_credential_does_not_count_as_configured(bad):
    assert not resolve_llm_config({"DEEPSEEK_API_KEY": bad}).configured


def test_draft_401_does_not_retry_or_charge_reserved_tokens(configured):
    from services.coworker.drafting import DeepSeekDraftModel, DraftFailure

    calls = []

    def reject(request):
        calls.append(request.headers["Authorization"])
        return httpx.Response(401, text="do not retain this")

    model = DeepSeekDraftModel(configured, httpx.MockTransport(reject))
    with pytest.raises(DraftFailure) as failed:
        asyncio.run(model.generate([], "en", set()))
    assert failed.value.code == "model_authentication_failed"
    assert not failed.value.retryable and failed.value.total_tokens == 0
    assert "do not retain" not in str(failed.value)
    assert calls == ["Bearer fixture-token-only"]


@pytest.mark.parametrize("stream", [True, False])
def test_chat_exposes_only_safe_auth_diagnostics(configured, stream, caplog):
    pytest.importorskip("sqlalchemy")
    from services.coworker.conversation_replies import DeepSeekReplyModel

    def reject(request):
        return httpx.Response(401, text="private error details")

    model = DeepSeekReplyModel(configured, httpx.MockTransport(reject))

    async def request():
        if stream:
            return [part async for part in model.stream([])]
        return await model.generate([])

    with caplog.at_level(logging.WARNING), pytest.raises(ValueError) as err:
        asyncio.run(request())
    assert "deepseek" in caplog.text.lower() and "401" in caplog.text
    assert "fixture-token-only" not in str(err.value) + caplog.text
    assert "private error details" not in str(err.value) + caplog.text


def test_shared_worker_health_fails_closed_on_stale_or_mismatched_heartbeat(configured):
    pytest.importorskip("sqlalchemy")
    from services.coworker.repository import Repository
    from services.coworker.database import session_factory
    from services.coworker.models import Base, WorkerInstance, utcnow
    from datetime import timedelta
    from uuid import uuid4

    settings = replace(configured, environment="staging", source_revision="a" * 40)
    sessions = session_factory("sqlite://")
    Base.metadata.create_all(sessions.kw["bind"])
    repo = Repository(sessions, settings)
    assert not repo.has_live_worker()
    with sessions.begin() as db:
        row = WorkerInstance(
            id=str(uuid4()),
            task_queue=settings.task_queue,
            source_revision=settings.source_revision,
            state="running",
            heartbeat_at=utcnow(),
            started_at=utcnow(),
            model_provider="deepseek",
            model_id=settings.deepseek_model,
        )
        db.add(row)
        worker_id = row.id
    assert repo.has_live_worker()
    from services.coworker.access_qualification import ACCESS_SCHEMA_REVISION, work_access_sha256
    gated = replace(settings, access_policy_enabled=True)
    gated_repo = Repository(sessions, gated)
    assert not gated_repo.has_live_worker()
    with sessions.begin() as db:
        row = db.get(WorkerInstance, worker_id)
        row.schema_revision = ACCESS_SCHEMA_REVISION
        row.access_policy_sha256 = work_access_sha256(gated)
    assert gated_repo.has_live_worker()
    assert not Repository(sessions, replace(gated, entitlement_source="different")).has_live_worker()
    with sessions.begin() as db:
        db.get(WorkerInstance, worker_id).schema_revision = "obsolete"
    assert not gated_repo.has_live_worker()
    for attr, value in [
        ("task_queue", "other"),
        ("source_revision", "b" * 40),
        ("state", "starting"),
        ("drain_requested_at", utcnow()),
        ("heartbeat_at", utcnow() - timedelta(minutes=2)),
        ("heartbeat_at", utcnow() + timedelta(minutes=2)),
        ("model_id", "wrong"),
    ]:
        with sessions.begin() as db:
            row = db.get(WorkerInstance, worker_id)
            original = getattr(row, attr)
            setattr(row, attr, value)
        assert not repo.has_live_worker()
        with sessions.begin() as db:
            setattr(db.get(WorkerInstance, worker_id), attr, original)


def test_planning_auth_rejection_is_final_and_has_no_inferred_usage(configured):
    pytest.importorskip("sqlalchemy")
    from services.coworker.agent_planning_model import DeepSeekAgentPlanner, PlannerFailure

    planner = DeepSeekAgentPlanner(configured, httpx.MockTransport(lambda _: httpx.Response(401)))
    with pytest.raises(PlannerFailure) as failed:
        asyncio.run(planner.propose_task_brief([], []))
    assert failed.value.code == "planner_authentication_failed"
    assert not failed.value.retryable and failed.value.total_tokens == 0


def test_model_catalog_check_is_scoped_and_never_follows_redirects(configured, monkeypatch, caplog):
    pytest.importorskip("temporalio")
    from services.coworker.worker import _check_staging_deepseek

    calls = []

    def redirect(request):
        calls.append((request.method, str(request.url)))
        assert request.headers["Authorization"] == "Bearer fixture-token-only"
        return httpx.Response(302, headers={"Location": "https://example.invalid/"}, text="private body")

    transport = httpx.MockTransport(redirect)
    settings = replace(configured, environment="staging")
    for var in ("SHUDDHO_COMPETITION_COLOCATED_WORKER", "SHUDDHO_STAGING_DEEPSEEK_CHECK"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("RENDER_SERVICE_NAME", "shuddho-api-staging")
    asyncio.run(_check_staging_deepseek(settings, transport))
    monkeypatch.setenv("SHUDDHO_STAGING_DEEPSEEK_CHECK", "true")
    asyncio.run(_check_staging_deepseek(settings, transport))
    monkeypatch.setenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true")
    asyncio.run(_check_staging_deepseek(replace(settings, environment="production"), transport))
    assert not calls
    with caplog.at_level(logging.INFO):
        asyncio.run(_check_staging_deepseek(settings, transport))
    assert calls == [("GET", "https://api.deepseek.com/models")]
    assert "302" in caplog.text
    assert "fixture-token-only" not in caplog.text and "private body" not in caplog.text

    def timeout(request):
        raise httpx.ReadTimeout("sensitive details")

    with caplog.at_level(logging.INFO):
        asyncio.run(_check_staging_deepseek(settings, httpx.MockTransport(timeout)))
    assert "inconclusive" in caplog.text and "sensitive details" not in caplog.text


def test_staging_worker_readiness_is_scoped_and_fails_closed(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.shuddho_api.app import app
    from types import SimpleNamespace

    client = TestClient(app)
    path = "/health/worker"
    monkeypatch.delenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", raising=False)
    assert client.get(path).status_code == 404
    monkeypatch.setenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true")
    monkeypatch.setattr(app.state, "coworker", None, raising=False)
    assert client.get(path).status_code == 503
    repo = SimpleNamespace(has_live_worker=lambda: True)
    settings = SimpleNamespace(environment="staging")
    container = SimpleNamespace(settings=settings, repository=repo)
    monkeypatch.setattr(app.state, "coworker", container)
    response = client.get(path)
    assert response.status_code == 200 and response.json() == {"ready": True}
    assert response.headers["cache-control"] == "no-store"
    monkeypatch.setenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "false")
    monkeypatch.setenv("SHUDDHO_STAGING_DEDICATED_WORKER", "true")
    monkeypatch.setenv("RENDER_SERVICE_NAME", "shuddho-api-staging")
    monkeypatch.setenv("SHUDDHO_COWORKER_ENV", "production")
    assert client.get(path).status_code == 404
    monkeypatch.setenv("SHUDDHO_COWORKER_ENV", "staging")
    assert client.get(path).json() == {"ready": True}

    def unavailable():
        raise RuntimeError("private detail")

    for test in (lambda: False, unavailable):
        repo.has_live_worker = test
        response = client.get(path)
        assert response.status_code == 503 and response.json() == {"ready": False}


def test_colocated_writing_requires_verified_cohort_even_without_paid_routing(configured, monkeypatch):
    pytest.importorskip("sqlalchemy")
    from fastapi import HTTPException
    from services.api.shuddho_api import app as writing
    from types import SimpleNamespace

    monkeypatch.setenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true")
    monkeypatch.delenv("SHUDDHO_ACCESS_POLICY_ENABLED", raising=False)
    settings = replace(
        configured,
        cohort_enforced=True,
        environment="staging",
        cohort_account_ids=("owner",),
        access_policy_enabled=False,
    )
    container = SimpleNamespace(settings=settings)
    for owner, ttl, expected in [
        (None, 0, 401),
        ("other", 9999999999, 403),
        ("owner", 0, 401),
        ("owner", 9999999999, 200),
    ]:
        principal = SimpleNamespace(account_id=owner, expires_at=ttl) if owner else None
        token = writing._writing_access_context.set((False, container, principal, None))
        try:
            if expected == 200:
                assert writing._require_writing_paid_access() == "owner"
                container.settings = replace(settings, cohort_enforced=False)
                with pytest.raises(HTTPException) as error:
                    writing._require_writing_paid_access()
                assert error.value.status_code == 503
            else:
                with pytest.raises(HTTPException) as error:
                    writing._require_writing_paid_access()
                assert error.value.status_code == expected
        finally:
            writing._writing_access_context.reset(token)


@pytest.mark.coworker_integration
def test_postgres_readiness_tracks_worker_lifecycle(configured):
    import os

    url = os.getenv("SHUDDHO_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Dedicated PostgreSQL test database required")
    pytest.importorskip("sqlalchemy")
    from services.coworker.database import session_factory
    from services.coworker.migrate import upgrade
    from services.coworker.repository import Repository
    from uuid import uuid4

    upgrade(url)
    settings = replace(
        configured, database_url=url, source_revision="d" * 40, task_queue=f"readiness-{uuid4()}"
    )
    repo = Repository(session_factory(url), settings)
    try:
        worker_id = repo.register_worker(
            task_queue=settings.task_queue, source_revision=settings.source_revision
        )
        assert not repo.has_live_worker()
        assert repo.heartbeat_worker(worker_id) == "running"
        assert repo.has_live_worker()
        repo.mark_worker_drained(worker_id)
        assert not repo.has_live_worker()
    finally:
        repo.sessions.kw["bind"].dispose()


def test_staging_manual_ai_mode_cannot_target_other_deployments():
    flags = {
        "DEEPSEEK_API_KEY": "fixture-token-only",
        "SHUDDHO_ENABLE_LLM": "staging_cohort",
        "RENDER_SERVICE_NAME": "shuddho-api-staging",
        "SHUDDHO_COWORKER_ENV": "staging",
        "SHUDDHO_COMPETITION_COLOCATED_WORKER": "true",
        "SHUDDHO_COWORKER_COHORT_ENFORCED": "true",
    }
    assert resolve_llm_config(flags).enabled
    for key in flags.keys() - {"DEEPSEEK_API_KEY", "SHUDDHO_ENABLE_LLM"}:
        assert not resolve_llm_config({**flags, key: "off"}).enabled
    assert not resolve_llm_config({**flags, "SHUDDHO_LLM_PROVIDER": "gemma"}).enabled


def test_reverse_spelling_index_preserves_all_variant_forms():
    from services.spell.shuddho_spell.engine import _build_reverse_correction_map

    assert _build_reverse_correction_map({"ক": "ঙ", "খ": "ঙ", "গ": "চ", "ঘ": "ঙ"}) == {
        "ঙ": ("ক", "খ", "ঘ"),
        "চ": ("গ",),
    }


def test_staging_writing_routes_authenticate_and_keep_local_checks_public(configured, monkeypatch):
    pytest.importorskip("sqlalchemy")
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from services.api.shuddho_api import app as writing

    async def verify(value):
        return SimpleNamespace(account_id=value, expires_at=9999999999)

    settings = replace(
        configured,
        environment="staging",
        cohort_enforced=True,
        cohort_account_ids=("owner",),
        access_policy_enabled=False,
    )
    monkeypatch.setattr(
        writing.app.state,
        "coworker",
        SimpleNamespace(settings=settings, verifier=SimpleNamespace(verify=verify)),
        raising=False,
    )
    monkeypatch.setenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true")
    monkeypatch.setenv("SHUDDHO_ENABLE_LLM", "staging_cohort")
    monkeypatch.setenv("SHUDDHO_COWORKER_COHORT_ENFORCED", "true")
    monkeypatch.setenv("SHUDDHO_COWORKER_ENV", "staging")
    monkeypatch.setenv("RENDER_SERVICE_NAME", "shuddho-api-staging")
    monkeypatch.setenv("SHUDDHO_LLM_ON_CHECK", "manual")
    monkeypatch.delenv("SHUDDHO_ACCESS_POLICY_ENABLED", raising=False)
    calls = []

    def review(text, request_id):
        calls.append(text)
        return writing.AiCheckResponse(status="completed_empty")

    monkeypatch.setattr(writing, "_run_ai_check", review)
    client = TestClient(writing.app)
    payload = {"text": "আমি  বাংলা লিখি ।"}
    local = client.post("/api/check", json={**payload, "options": {"includeLLM": True}})
    assert local.json()["suggestions"] and not local.json()["llm_attempted"]
    assert local.json()["llm"]["skip_reason"] == "sign_in_required"
    assert client.post("/api/ai/check", json=payload).status_code == 401
    assert (
        client.post("/api/ai/check", json=payload, headers={"Authorization": "Bearer other"}).status_code
        == 403
    )
    assert not calls
    assert (
        client.post("/api/ai/check", json=payload, headers={"Authorization": "Bearer owner"}).status_code
        == 200
    )
    assert calls == [payload["text"]]
