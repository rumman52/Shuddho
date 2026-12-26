from dataclasses import replace
from types import SimpleNamespace

import pytest
pytest.importorskip("sqlalchemy")
from fastapi import HTTPException
from services.api.shuddho_api import app as writing
from test_chat_access_policy import foundation, receipt


def context(foundation, owner):
    sessions, settings = foundation
    container = SimpleNamespace(settings=settings, repository=SimpleNamespace(sessions=sessions))
    principal = SimpleNamespace(account_id=owner, expires_at=9999999999) if owner else None
    return writing._writing_access_context.set((True, container, principal, None))


@pytest.mark.parametrize("owner,tier,status", [(None, None, 401), ("free", "FREE", 403), ("unknown", None, 503), ("paid", "PAID", None)])
def test_writing_transport_rechecks_authoritative_access(foundation, monkeypatch, owner, tier, status):
    sessions, settings = foundation
    if tier:
        with sessions.begin() as db:
            receipt(db, settings, owner, tier)
    calls = []
    monkeypatch.setattr(writing, "run_configured_provider", lambda *args: calls.append(args) or {"status": "completed_empty", "suggestions": [], "called": True, "parsed": True})
    monkeypatch.setattr(writing, "_record_provider_attempt", lambda value: None)
    monkeypatch.setattr(writing, "_classify_ai_result_after_validation", lambda text, value: value)
    monkeypatch.setattr(writing, "_provider_configured", lambda config: config)
    token = context(foundation, owner)
    try:
        if status:
            with pytest.raises(HTTPException) as err:
                writing._run_provider_chain(SimpleNamespace(provider="deepseek"), "বাংলা", "request", [], [], [], 1)
            assert err.value.status_code == status
            assert calls == []
        else:
            writing._run_provider_chain(SimpleNamespace(provider="deepseek"), "বাংলা", "request", [], [], [], 1)
            assert len(calls) == 1
    finally:
        writing._writing_access_context.reset(token)


def test_queued_writing_downgrade_rechecked_before_transport(foundation, monkeypatch):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
    token = context(foundation, "paid")
    calls = []
    monkeypatch.setattr(writing, "run_configured_provider", lambda *args: calls.append(args))
    try:
        assert writing._require_writing_paid_access() == "paid"
        with sessions.begin() as db:
            receipt(db, settings, "paid", "FREE", sequence=2)
        with pytest.raises(HTTPException) as err:
            writing._run_provider_chain(SimpleNamespace(provider="deepseek"), "বাংলা", "queued", [], [], [], 1)
        assert err.value.status_code == 403 and not calls
    finally:
        writing._writing_access_context.reset(token)


def test_auto_ai_does_not_break_free_deterministic_writing(foundation, monkeypatch):
    monkeypatch.setenv("SHUDDHO_LLM_ON_CHECK", "always")
    monkeypatch.setenv("SHUDDHO_ENABLE_LLM", "true")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture")
    monkeypatch.setattr(writing, "run_configured_provider", lambda *args: pytest.fail("Unpaid Writing reached paid transport"))
    token = context(foundation, None)
    try:
        result = writing.check_canonical(writing.ApiCheckRequest(text="আমি ভাত খাই।", userId="forged-paid-profile", options={"includeLLM": True}))
        value = result.model_dump() if hasattr(result, "model_dump") else result
        assert value["llm_attempted"] is False
        assert value["llm"]["skip_reason"] == "sign_in_required"
        assert "suggestions" in value
    finally:
        writing._writing_access_context.reset(token)


def test_policy_env_cannot_bypass_unconfigured_container_settings(foundation, monkeypatch):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "free", "FREE")
    monkeypatch.setenv("SHUDDHO_ACCESS_POLICY_ENABLED", "true")
    container = SimpleNamespace(settings=replace(settings, access_policy_enabled=False), repository=SimpleNamespace(sessions=sessions))
    token = writing._writing_access_context.set((True, container, SimpleNamespace(account_id="free", expires_at=9999999999), None))
    try:
        with pytest.raises(HTTPException) as err:
            writing._require_writing_paid_access()
        assert err.value.status_code == 403
    finally:
        writing._writing_access_context.reset(token)


@pytest.mark.parametrize("enforced", [False, True])
@pytest.mark.parametrize("reader", [None, "free"])
def test_retained_writing_job_remains_private_when_access_policy_changes(foundation, monkeypatch, enforced, reader):
    sessions, settings = foundation
    container = SimpleNamespace(settings=replace(settings, access_policy_enabled=enforced),
                                repository=SimpleNamespace(sessions=sessions))
    principal = SimpleNamespace(account_id=reader, expires_at=9999999999) if reader else None
    monkeypatch.setattr(writing, "llm_jobs", {"retained-owner-job": {
        "job_id": "retained-owner-job", "status": "completed", "_access_owner": "paid",
        "correctedText": "Private retained Writing result.",
    }})
    token = writing._writing_access_context.set((enforced, container, principal, None))
    try:
        with pytest.raises(HTTPException) as error:
            writing.get_llm_review("retained-owner-job")
        assert error.value.status_code == 404
    finally:
        writing._writing_access_context.reset(token)


@pytest.mark.parametrize("enforced", [False, True])
def test_retained_writing_job_owner_can_read_after_policy_changes(foundation, monkeypatch, enforced):
    sessions, settings = foundation
    container = SimpleNamespace(settings=replace(settings, access_policy_enabled=enforced),
                                repository=SimpleNamespace(sessions=sessions))
    monkeypatch.setattr(writing, "llm_jobs", {"retained-owner-job": {
        "job_id": "retained-owner-job", "status": "completed", "_access_owner": "paid",
        "correctedText": "Private retained Writing result.",
    }})
    principal = SimpleNamespace(account_id="paid", expires_at=9999999999)
    token = writing._writing_access_context.set((enforced, container, principal, None))
    try:
        result = writing.get_llm_review("retained-owner-job")
        assert result["correctedText"] == "Private retained Writing result."
        assert "_access_owner" not in result
    finally:
        writing._writing_access_context.reset(token)
