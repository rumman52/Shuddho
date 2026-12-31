"""Run the real claim, transport and worker paths with synthetic traffic only."""
import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from test_chat_tier_routing import append, configured, container, invoke
from test_competition_staging_supervisor import env, launcher
from test_coworker import account, draft, signed_client

from services.coworker.access_policy import access_projection, require_work_access, resolve_entitlement
from services.coworker.access_qualification import work_access_sha256
from services.coworker.config import Settings
from services.coworker.conversation_replies import ConversationReplyService, DeepSeekReplyModel
from services.coworker.conversation_schemas import ConversationCreate
from services.coworker.drafting import DeepSeekDraftModel
from services.coworker.errors import CoworkerError
from services.coworker.models import (
    AccountEntitlement, ConversationMessage, DailyUsage, ProviderDailyUsage, ProviderLease,
    ProviderQuotaWindow, ProviderRouteHealth, utcnow,
)
from services.coworker.provider_capacity import acquire_free_chat_lease, acquire_provider_lease, release_provider_lease
from services.coworker.runner import DocumentRunner
from services.coworker.schemas import TaskCreate


KEYS = {
    "groq": ("api.groq.com", "fixture-free", "openai/gpt-oss-20b"),
    "gemini": ("generativelanguage.googleapis.com", "fixture-google", "gemini-3.1-flash-lite"),
    "openrouter": ("openrouter.ai", "fixture-router", "openrouter/free"),
    "grok": ("api.x.ai", "fixture-xai", "grok-4.7"),
}
EXTRA = dict(gemini_free_api_key="fixture-google", gemini_free_account_verified=True,
             openrouter_api_key="fixture-router", openrouter_free_account_verified=True,
             xai_api_key="fixture-xai", grok_premium_enabled=True)


def answer(request):
    choice = {"index": 0, "finish_reason": "stop"}
    part = {"role": "assistant", "content": "বাংলা উত্তর"}
    if json.loads(request.content)["stream"]:
        frame = json.dumps({"choices": [{**choice, "delta": part}]})
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=f"data: {frame}\n\ndata: [DONE]\n\n")
    return httpx.Response(200, json={"choices": [{**choice, "message": part}]})


def routed_service(container, settings, handler):
    transport = httpx.MockTransport(handler)
    container.settings = container.conversations.settings = container.repository.settings = settings
    service = ConversationReplyService(container.conversations, settings,
        DeepSeekReplyModel(settings, transport), chat_transport=transport)
    container.conversation_replies = service
    return service


@pytest.mark.parametrize("provider", KEYS)
@pytest.mark.parametrize("streaming", [False, True])
def test_fixed_adapter_end_to_end(container, provider, streaming):
    paid = provider == "grok"
    _, owner, chat, _ = configured(container, "PAID" if paid else "FREE", settings_changes=EXTRA)
    settings = replace(container.settings, groq_free_account_verified=provider == "groq",
                       gemini_free_account_verified=provider == "gemini", premium_chat_primary="grok")
    calls = []

    def respond(request):
        calls.append(request)
        return answer(request)

    service = routed_service(container, settings, respond)
    append(container, owner, chat, "prior sensitive text")
    message = append(container, owner, chat)
    mode = "premium" if paid else "free"
    result = asyncio.run(invoke(service, owner, chat, message, mode, streaming))
    assert result["text"] == "বাংলা উত্তর" and result["reply_mode"] == mode
    assert "_routing" not in result and len(calls) == 1
    request = calls[0]
    host, key, model = KEYS[provider]
    assert request.url.host == host and request.url.scheme == "https"
    assert request.headers["authorization"] == f"Bearer {key}"
    body = json.loads(request.content)
    assert body["model"] == model
    assert body["stream"] is (streaming and provider != "openrouter")
    assert not {"tools", "functions", "plugins"} & body.keys()
    if not paid:
        assert [item["role"] for item in body["messages"]] == ["system", "user"]
        assert "prior sensitive text" not in str(body) and body["messages"][-1]["content"] == message["text"]
    if provider == "openrouter":
        assert request.headers["accept"] == "application/json"
        assert body["provider"]["allow_fallbacks"] is False
        assert body["provider"]["max_price"] == {"completion": 0, "prompt": 0, "request": 0}
    with service.sessions() as db:
        receipt = db.get(ConversationMessage, message["id"]).assistant_reply["_routing"]
        assert (receipt["provider"], receipt["model"]) == (provider, model)
        assert (db.scalar(select(ProviderDailyUsage)) is not None) == paid
        assert (db.scalar(select(DailyUsage)) is not None) == paid
        assert db.scalar(select(ProviderLease)) is None


@pytest.mark.parametrize("status", [200, 429])
def test_openrouter_stream_rejects_partial_output_and_never_retries(container, caplog, status):
    _, owner, chat, _ = configured(container, "FREE", settings_changes=EXTRA)
    settings = replace(container.settings, groq_free_account_verified=False, gemini_free_account_verified=False)
    requests = []

    def incomplete(request):
        requests.append(request.url.host)
        return httpx.Response(status, json={"choices": [{"finish_reason": "length",
            "message": {"content": "private partial response"}}]})

    service = routed_service(container, settings, incomplete)
    message = append(container, owner, chat, "private user request")
    for stream in (True, False):
        result = asyncio.run(invoke(service, owner, chat, message, "free", stream))
        assert result["state"] == "failed" and not result["text"]
    assert requests == ["openrouter.ai"]
    assert ("http_429" if status == 429 else "invalid_response") in caplog.text
    assert all(value not in caplog.text for value in ("private partial response", "private user request", "fixture-router"))
    with service.sessions() as db:
        assert db.get(ProviderRouteHealth, "openrouter_free") is not None
        assert db.scalar(select(ProviderLease)) is None


@pytest.mark.parametrize("mode,hosts", [
    ("free", ["api.groq.com", "generativelanguage.googleapis.com", "openrouter.ai"]),
    ("premium", ["api.deepseek.com", "api.x.ai"]),
])
def test_outage_isolated_by_provider_and_tier_never_replays(container, mode, hosts):
    _, owner, chat, _ = configured(container, "PAID", settings_changes=EXTRA)
    calls = []

    def fail(request):
        calls.append(request.url.host)
        return httpx.Response(429, headers={"retry-after": "180"}, text="private upstream details")

    service = routed_service(container, container.settings, fail)
    for index, host in enumerate(hosts):
        message = append(container, owner, chat)
        for stream in (False, True):
            result = asyncio.run(invoke(service, owner, chat, message, mode, stream))
            assert result["state"] == "failed" and "private upstream" not in str(result)
        assert calls == hosts[:index + 1] and calls[-1] == host
    message = append(container, owner, chat)
    with pytest.raises(CoworkerError) as exc:
        asyncio.run(invoke(service, owner, chat, message, mode))
    assert exc.value.code == f"{mode}_chat_cooldown" and calls == hosts
    with service.sessions() as db:
        assert len(db.scalars(select(ProviderRouteHealth)).all()) == len(hosts)
        assert db.get(ConversationMessage, message["id"]).assistant_reply is None
        if mode == "free":
            windows = db.scalars(select(ProviderQuotaWindow)).all()
            # A run may straddle a minute or UTC day boundary.
            for scope, seconds in (("organization", 60), ("organization", 86400), (owner, 86400)):
                assert sum(w.requests for w in windows if w.scope == scope and w.window_seconds == seconds) == 3
            assert db.scalar(select(ProviderDailyUsage)) is None


def staging(container):
    free, paid = (account(container, subject) for subject in ("free-trial", "paid-trial"))
    settings = replace(container.settings, **EXTRA, chat_tier_routing_enabled=True, access_policy_enabled=True,
        conversations_enabled=True, conversation_replies_enabled=True, work_services_enabled=True,
        deepseek_api_key="fixture-deepseek", groq_api_key="fixture-free", groq_free_account_verified=True,
        free_chat_admission_enabled=True, free_chat_rpm=5, free_chat_rpd=20,
        free_chat_tpm=20000, free_chat_tpd=100000, premium_chat_primary="grok",
        environment="staging", competition_colocated_worker=True, cohort_enforced=True,
        cohort_account_ids=frozenset({free, paid}), staging_free_account_id=free,
        staging_paid_account_id=paid, entitlement_source="staging-cohort", entitlement_source_version="v1",
        staging_plans_expire_at=(utcnow() + timedelta(minutes=30)).isoformat(),
        provider_max_concurrent_calls=1, provider_max_concurrent_per_workspace=1,
        free_chat_paid_reserved_calls=0, free_chat_max_concurrent_calls=1)
    return settings, free, paid


def test_empty_projection_allows_only_two_verified_temporary_accounts(container, signed_client):
    settings, free, paid = staging(container)
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return answer(request)

    service = routed_service(container, settings, respond)
    client, headers = signed_client
    for subject, owner, modes in (("free-trial", free, ["free"]), ("paid-trial", paid, ["free", "premium"])):
        auth = headers(subject)
        profile = client.get("/api/v1/me", headers=auth).json()["access"]
        assert profile["allowed_reply_modes"] == modes and profile["can_start_work"] == (owner == paid)
        chat, _ = container.conversations.create(owner, ConversationCreate(title="Routing"), str(uuid4()))
        for mode in ("premium", "free"):
            message = append(container, owner, chat)
            path = f'/api/v1/conversations/{chat["id"]}/messages/{message["id"]}/reply'
            response = client.post(path, headers=auth, json={"expected_sequence": message["sequence"], "reply_mode": mode})
            assert response.status_code == (200 if mode in modes else 403)
            assert "_routing" not in response.text and "fixture-" not in response.text
    assert calls == ["api.groq.com", "api.x.ai", "api.groq.com"]
    with service.sessions() as db:
        assert db.scalar(select(AccountEntitlement)) is None
        assert not resolve_entitlement(db, settings, paid, now=utcnow() + timedelta(hours=1)).is_fresh()
        assert resolve_entitlement(db, settings, "other").tier == "UNKNOWN"
        assert resolve_entitlement(db, settings, paid).expires_at <= utcnow() + timedelta(seconds=300)
        for change in (dict(environment="production"), dict(cohort_enforced=False),
                       dict(competition_colocated_worker=False), dict(staging_free_account_id=paid),
                       dict(staging_plans_expire_at="bad-date"), dict(auth_issuer="other")):
            assert resolve_entitlement(db, replace(settings, **change), paid).tier == "UNKNOWN"
        assert work_access_sha256(settings) != work_access_sha256(replace(
            settings, staging_free_account_id=paid, staging_paid_account_id=free))


def test_one_slot_honors_paid_work_and_never_allows_overlap(container):
    settings, free, paid = staging(container)
    assert settings.shared_staging_slot() and settings.free_chat_configured()
    for change in (dict(environment="production"), dict(cohort_enforced=False),
                   dict(competition_colocated_worker=False), dict(free_chat_paid_reserved_calls=1)):
        assert not replace(settings, **change).free_chat_configured()
    sessions = container.repository.sessions
    with sessions.begin() as db:
        acquire_free_chat_lease(db, settings, owner_id=free, resource_id="one", sequence=1, reserved_tokens=200)
    with pytest.raises(CoworkerError) as err, sessions.begin() as db:
        acquire_provider_lease(db, settings, owner_id=paid, kind="chat", resource_id="two", sequence=1, reserved_tokens=200)
    assert err.value.code == "provider_capacity_busy"
    with sessions.begin() as db:
        release_provider_lease(db, kind="chat", resource_id="one", sequence=1)
        acquire_provider_lease(db, settings, owner_id=paid, kind="chat", resource_id="two", sequence=1, reserved_tokens=200)
    with pytest.raises(CoworkerError) as err, sessions.begin() as db:
        acquire_free_chat_lease(db, settings, owner_id=free, resource_id="three", sequence=1, reserved_tokens=200)
    assert err.value.code == "free_chat_capacity_busy"


def test_work_output_uses_only_deepseek_even_with_grok_primary(container):
    settings, free, paid = staging(container)
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
            "message": {"content": draft().model_dump_json()}}], "usage": {"total_tokens": 150}})

    service = routed_service(container, settings, respond)
    payload = TaskCreate(instruction="Prepare the project report and email.", notes="The project completed twelve reviews.")
    with pytest.raises(CoworkerError) as err:
        container.repository.create_task(free, payload, "free-denied")
    assert err.value.code == "paid_access_required"
    task = container.repository.create_task(paid, payload, "paid-accepted")[0]
    with pytest.raises(CoworkerError) as err, service.sessions.begin() as db:
        acquire_free_chat_lease(db, settings, owner_id=free, resource_id="queued", sequence=1, reserved_tokens=200)
    assert err.value.code == "free_chat_capacity_busy"
    runner = DocumentRunner(container, DeepSeekDraftModel(settings, httpx.MockTransport(respond)))
    asyncio.run(runner.run_for_test(task["id"]))
    result = container.repository.get_task(paid, task["id"])
    assert result["state"] == "completed" and result["artifacts"]
    assert len(calls) == 1 and calls[0].url.host == "api.deepseek.com"
    assert calls[0].headers["authorization"] == "Bearer fixture-deepseek"
    assert json.loads(calls[0].content)["model"] == settings.deepseek_model
    without_key = replace(settings, deepseek_api_key="")
    with service.sessions() as db:
        profile = access_projection(db, without_key, paid)
        assert "premium" in profile["allowed_reply_modes"] and not profile["can_start_work"]
        with pytest.raises(CoworkerError) as err:
            require_work_access(db, without_key, paid)
        assert err.value.code == "work_provider_unavailable"


def test_render_free_environment_round_trip_no_keys_in_settings_display(monkeypatch):
    free, paid = "b" * 64, "c" * 64
    source = env() | {
        "SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS": f"{free},{paid}",
        "SHUDDHO_ACCESS_POLICY_ENABLED": "true", "SHUDDHO_CHAT_TIER_ROUTING_ENABLED": "true",
        "SHUDDHO_CONVERSATIONS_ENABLED": "true", "SHUDDHO_CONVERSATION_REPLIES_ENABLED": "true",
        "SHUDDHO_ENTITLEMENT_SOURCE": "staging-cohort", "SHUDDHO_ENTITLEMENT_SOURCE_VERSION": "v1",
        "SHUDDHO_STAGING_FREE_ACCOUNT_ID": free, "SHUDDHO_STAGING_PAID_ACCOUNT_ID": paid,
        "SHUDDHO_STAGING_PLANS_EXPIRE_AT": (utcnow() + timedelta(minutes=30)).isoformat(),
        "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED": "true", "SHUDDHO_FREE_CHAT_MAX_CONCURRENT_CALLS": "1",
        "SHUDDHO_FREE_CHAT_PAID_RESERVED_CALLS": "0", "SHUDDHO_FREE_CHAT_RPM": "2",
        "SHUDDHO_FREE_CHAT_RPD": "12", "SHUDDHO_FREE_CHAT_TPM": "16000", "SHUDDHO_FREE_CHAT_TPD": "80000",
        "GROQ_API_KEY": "fixture-groq", "GEMINI_FREE_API_KEY": "fixture-google",
        "OPENROUTER_API_KEY": "fixture-router", "XAI_API_KEY": "fixture-xai",
        "SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED": "true", "SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED": "true",
        "SHUDDHO_OPENROUTER_FREE_ACCOUNT_VERIFIED": "true", "SHUDDHO_GROK_PREMIUM_ENABLED": "true",
    }
    assert launcher().validate(source) == 10000
    for key, value in source.items():
        monkeypatch.setenv(key, value)
    settings = Settings.from_env()
    assert settings.free_chat_configured() and settings.shared_staging_slot()
    assert settings.free_chat_providers() == ("groq", "gemini", "openrouter")
    assert settings.premium_chat_providers() == ("deepseek", "grok")
    assert all(value not in repr(settings) for key, value in source.items() if key.endswith("_API_KEY"))
    monkeypatch.setenv("SHUDDHO_FREE_CHAT_PAID_RESERVED_CALLS", "malformed")
    assert not Settings.from_env().free_chat_configured()
    monkeypatch.setenv("SHUDDHO_ACCESS_POLICY_ENABLED", "false")
    with pytest.raises(ValueError, match="access policy"):
        Settings.from_env()


def test_free_keys_alone_never_authorize_or_switch_to_a_paid_account(container):
    settings, _, _ = staging(container)
    unchecked = replace(settings, groq_free_account_verified=False, gemini_free_account_verified=False,
                        openrouter_free_account_verified=False, grok_premium_enabled=False)
    assert not unchecked.free_chat_configured() and unchecked.free_chat_providers() == ()
    assert unchecked.premium_chat_providers() == ("deepseek",)
    assert replace(settings, chat_provider="disabled").premium_chat_providers() == ()
    assert not replace(settings, chat_provider="disabled").free_chat_configured()


def test_staging_mapping_cannot_replace_a_stored_downgrade(container):
    from test_chat_tier_routing import publish

    settings, _, paid = staging(container)
    container.settings = replace(settings, entitlement_source="fixture-authority", entitlement_source_version="fixture-v1")
    publish(container, paid, "FREE")
    with container.repository.sessions() as db:
        assert resolve_entitlement(db, settings, paid).tier == "UNKNOWN"
        assert resolve_entitlement(db, container.settings, paid).tier == "FREE"


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("status", [200, 401])
def test_grok_usage_and_authentication_rejection_update_both_paid_ledgers(container, streaming, status):
    _, owner, chat, _ = configured(container, "PAID", settings_changes={**EXTRA, "premium_chat_primary": "grok"})
    calls = []

    def respond(request):
        calls.append(request)
        if status != 200:
            return httpx.Response(status, text="private upstream detail")
        usage = {"prompt_tokens": 20, "completion_tokens": 40, "total_tokens": 60}
        if streaming:
            frame = json.dumps({"choices": [], "usage": usage})
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                text=answer(request).text.replace("data: [DONE]", f"data: {frame}\n\ndata: [DONE]"))
        return httpx.Response(200, json={**answer(request).json(), "usage": usage})

    service = routed_service(container, container.settings, respond)
    response = asyncio.run(invoke(service, owner, chat, append(container, owner, chat), "premium", streaming))
    assert len(calls) == 1 and response["state"] == ("completed" if status == 200 else "failed")
    assert "private upstream detail" not in str(response)
    with service.sessions() as db:
        expected = 60 if status == 200 else 0
        assert db.scalar(select(ProviderDailyUsage.allocated_tokens)) == expected
        assert db.scalar(select(DailyUsage.allocated_tokens)) == expected
        assert db.scalar(select(ProviderLease)) is None


def free_only(settings, owner):
    return replace(
        settings, entitlement_source="staging-free", cohort_account_ids=frozenset({owner}),
        staging_free_account_id="", staging_paid_account_id="", staging_plans_expire_at="", deepseek_api_key="")


def test_staging_free_boot_needs_only_a_verified_free_provider():
    source = env() | {
        "SHUDDHO_ENTITLEMENT_SOURCE": "staging-free", "SHUDDHO_ENTITLEMENT_SOURCE_VERSION": "v1",
        "SHUDDHO_ACCESS_POLICY_ENABLED": "true", "SHUDDHO_CHAT_TIER_ROUTING_ENABLED": "true",
        "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED": "true", "SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED": "true",
        "GEMINI_FREE_API_KEY": "fixture-google",
    }
    del source["DEEPSEEK_API_KEY"], source["DEEPSEEK_MODEL"]
    assert launcher().validate(source) == 10000
    for key in ("SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED", "GEMINI_FREE_API_KEY",
                "SHUDDHO_ACCESS_POLICY_ENABLED", "SHUDDHO_CHAT_TIER_ROUTING_ENABLED",
                "SHUDDHO_COWORKER_COHORT_ENFORCED", "SHUDDHO_ENTITLEMENT_SOURCE"):
        with pytest.raises(launcher().LauncherError):
            launcher().validate(source | {key: ""})


@pytest.mark.parametrize("provider", ["groq", "gemini", "openrouter"])
def test_staging_free_existing_login_gets_plain_chat_without_paid_identity(container, signed_client, provider):
    settings, owner, other = staging(container)
    settings = replace(free_only(settings, owner), groq_free_account_verified=provider == "groq",
                       gemini_free_account_verified=provider == "gemini")
    hits = []

    def respond(request):
        hits.append(request.url.host)
        return answer(request)

    routed_service(container, settings, respond)
    client, headers = signed_client
    auth = headers("free-trial")
    profile = client.get("/api/v1/me", headers=auth)
    assert profile.status_code == 200
    assert profile.json()["access"] == {
        "enabled": True, "status": "known", "tier": "free", "allowed_reply_modes": ["free"],
        "default_reply_mode": "free", "can_start_work": False,
    }
    assert settings.premium_chat_providers() == ()
    assert settings.free_chat_providers() == ((provider, "openrouter") if provider != "openrouter" else ("openrouter",))
    assert client.get("/api/v1/me", headers=headers("paid-trial")).status_code == 403
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Free"), str(uuid4()))
    message = append(container, owner, chat)
    path = f'/api/v1/conversations/{chat["id"]}/messages/{message["id"]}/reply'
    payload = {"expected_sequence": message["sequence"]}
    assert client.post(path, headers=auth, json=dict(payload, reply_mode="premium")).status_code == 403
    for _ in range(2):
        result = client.post(path, headers=auth, json=payload)
        assert result.status_code == 200 and result.json()["reply_mode"] == "free"
    assert hits == [KEYS[provider][0]]
    with container.repository.sessions() as db:
        assert db.get(AccountEntitlement, owner) is None
        assert resolve_entitlement(db, settings, other).tier == "UNKNOWN"
        with pytest.raises(CoworkerError, match="paid access"):
            require_work_access(db, settings, owner)


def test_staging_free_groq_only_boot_requires_verified_key_and_fixed_model():
    source = env() | {
        "SHUDDHO_ENTITLEMENT_SOURCE": "staging-free", "SHUDDHO_ENTITLEMENT_SOURCE_VERSION": "v1",
        "SHUDDHO_ACCESS_POLICY_ENABLED": "true", "SHUDDHO_CHAT_TIER_ROUTING_ENABLED": "true",
        "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED": "true", "SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED": "true",
        "GROQ_API_KEY": "fixture-free",
    }
    del source["DEEPSEEK_API_KEY"], source["DEEPSEEK_MODEL"]
    assert launcher().validate(source) == 10000
    for key in ("GROQ_API_KEY", "SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED", "SHUDDHO_GROQ_MODEL",
                "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED"):
        with pytest.raises(launcher().LauncherError):
            launcher().validate(source | {key: ""})


@pytest.mark.parametrize("status", [200, 401, 429])
def test_free_pilot_groq_checks_one_complete_answer_and_redacts_failures(container, caplog, status):
    settings, owner, _ = staging(container)
    settings = free_only(settings, owner)
    calls = []

    def respond(request):
        calls.append(request)
        if status == 200:
            return answer(request)
        return httpx.Response(status, text="private upstream error")

    service = routed_service(container, settings, respond)
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Free"), str(uuid4()))
    message = append(container, owner, chat, "private prompt")
    result = asyncio.run(invoke(service, owner, chat, message, "free", True))
    replay = asyncio.run(invoke(service, owner, chat, message, "free"))
    assert len(calls) == 1 and calls[0].url.host == "api.groq.com"
    assert calls[0].headers["accept"] == "application/json"
    body = json.loads(calls[0].content)
    assert body["stream"] is False and "stream_options" not in body
    assert body["include_reasoning"] is False
    assert result["state"] == replay["state"] == ("completed" if status == 200 else "failed")
    assert result["text"] == ("বাংলা উত্তর" if status == 200 else "")
    if status != 200:
        assert f"Groq free reply failed (http_{status})" in caplog.text
        assert all(value not in caplog.text for value in ("private prompt", "private upstream error", "fixture-free"))
        with service.sessions() as db:
            assert db.get(ProviderRouteHealth, "groq_free") is not None
            assert db.scalar(select(ProviderLease)) is None


def test_staging_free_rotates_healthy_routes_with_one_allowance(container):
    settings, owner, _ = staging(container)
    settings = replace(free_only(settings, owner), free_chat_rpd=4)
    hits = []

    def respond(request):
        hits.append(request.url.host)
        return answer(request)

    service = routed_service(container, settings, respond)
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Free"), str(uuid4()))
    for _ in range(3):
        message = append(container, owner, chat)
        assert asyncio.run(invoke(service, owner, chat, message, "free", True))["text"] == "বাংলা উত্তর"
        assert asyncio.run(invoke(service, owner, chat, message, "free"))["text"] == "বাংলা উত্তর"
    assert hits == [KEYS[name][0] for name in ("groq", "gemini", "openrouter")]
    with service.sessions.begin() as db:
        db.add(ProviderRouteHealth(route_lane="groq_free", cooldown_until=utcnow() + timedelta(minutes=1)))
    asyncio.run(invoke(service, owner, chat, append(container, owner, chat), "free"))
    assert hits[-1] == KEYS["openrouter"][0]
    with pytest.raises(CoworkerError) as exc:
        asyncio.run(invoke(service, owner, chat, append(container, owner, chat), "free"))
    assert exc.value.code == "free_chat_quota" and len(hits) == 4
    with service.sessions() as db:
        assert db.scalar(select(ProviderDailyUsage)) is None
        assert db.scalar(select(DailyUsage)) is None
        assert db.scalar(select(ProviderLease)) is None


@pytest.mark.parametrize("provider", ["gemini", "openrouter", "groq"])
@pytest.mark.parametrize("streaming", [False, True])
def test_free_chat_charges_validated_usage_once(container, provider, streaming):
    base, owner, _ = staging(container)
    settings = replace(free_only(base, owner), groq_free_account_verified=provider == "groq",
                       gemini_free_account_verified=provider == "gemini")
    calls = []
    usage = {"prompt_tokens": 218, "completion_tokens": 12, "total_tokens": 230}

    def respond(request):
        body = json.loads(request.content)
        calls.append((request.url.host, body))
        if body["stream"]:
            response = answer(request)
            if body.get("stream_options") == {"include_usage": True}:
                trailer = json.dumps({"choices": [], "usage": usage})
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                    text=response.text.replace("data: [DONE]", f"data: {trailer}\n\ndata: [DONE]"))
            return response
        return httpx.Response(200, json={**answer(request).json(), "usage": usage})

    service = routed_service(container, settings, respond)
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Usage"), str(uuid4()))
    message = append(container, owner, chat)
    result = asyncio.run(invoke(service, owner, chat, message, "free", streaming))
    assert result["state"] == "completed" and result["text"] == "বাংলা উত্তর"
    assert asyncio.run(invoke(service, owner, chat, message, "free", not streaming)) == result
    assert len(calls) == 1 and calls[0][0] == KEYS[provider][0]
    assert calls[0][1]["stream"] is (streaming and provider == "gemini")
    if not calls[0][1]["stream"]:
        assert "stream_options" not in calls[0][1]
    with service.sessions() as db:
        windows = db.scalars(select(ProviderQuotaWindow)).all()
        assert [(w.requests, w.allocated_tokens) for w in windows] == [(1, 230)] * 3
        assert db.scalar(select(ProviderLease)) is None
        assert db.scalar(select(ProviderDailyUsage)) is None
        assert db.scalar(select(DailyUsage)) is None


@pytest.mark.parametrize("provider", ["groq", "gemini", "openrouter"])
@pytest.mark.parametrize("streaming", [False, True])
def test_free_auth_rejection_stops_bad_key_after_cooldown_without_paid_fallback(
        container, provider, streaming, caplog):
    _, owner, chat, _ = configured(container, "PAID", settings_changes=EXTRA)
    settings = replace(container.settings, groq_free_account_verified=provider == "groq",
                       gemini_free_account_verified=provider == "gemini")
    calls = []

    def respond(request):
        calls.append(request.url.host)
        if request.url.host == KEYS[provider][0]:
            return httpx.Response(401, text="private upstream body")
        return answer(request)

    service = routed_service(container, settings, respond)
    first = append(container, owner, chat, "private input")
    result = asyncio.run(invoke(service, owner, chat, first, "free", streaming))
    assert result["state"] == "failed" and "credential" in result["error"]
    assert asyncio.run(invoke(service, owner, chat, first, "premium", not streaming)) == result
    assert calls == [KEYS[provider][0]]
    assert not any(value in caplog.text + str(result) for value in
                   ("private upstream body", "private input", KEYS[provider][1]))
    with service.sessions.begin() as db:
        db.get(ProviderRouteHealth, f"{provider}_free").cooldown_until = utcnow() - timedelta(minutes=1)
        windows = db.scalars(select(ProviderQuotaWindow)).all()
        assert [(w.requests, w.allocated_tokens) for w in windows] == [(1, 0)] * 3
        assert db.scalar(select(ProviderLease)) is None

    second = append(container, owner, chat)
    if provider == "openrouter":
        with pytest.raises(CoworkerError) as error:
            asyncio.run(invoke(service, owner, chat, second, "free", streaming))
        assert error.value.code == "free_chat_unavailable"
        assert calls == [KEYS[provider][0]]
        with service.sessions() as db:
            assert db.get(ConversationMessage, second["id"]).assistant_reply is None
            assert all(w.requests == 1 for w in db.scalars(select(ProviderQuotaWindow)))
        # Reloading a corrected key restores admission, never the original dispatch.
        def corrected(request):
            calls.append(request.url.host)
            assert request.headers["authorization"] == "Bearer fixture-corrected"
            return answer(request)

        service = routed_service(container, replace(settings, openrouter_api_key="fixture-corrected"), corrected)
        assert asyncio.run(invoke(service, owner, chat, first, "free")) == result
        assert asyncio.run(invoke(service, owner, chat, second, "free", streaming))["state"] == "completed"
        assert calls == [KEYS["openrouter"][0]] * 2
    else:
        assert asyncio.run(invoke(service, owner, chat, second, "free", streaming))["state"] == "completed"
        assert calls == [KEYS[provider][0], KEYS["openrouter"][0]]
    with service.sessions() as db:
        assert db.scalar(select(ProviderDailyUsage)) is None
        assert db.scalar(select(DailyUsage)) is None
        assert db.scalar(select(ProviderLease)) is None


@pytest.mark.parametrize("status", [200, 403, 429, 503])
def test_free_non_auth_failures_keep_reservation_and_can_recover(container, status):
    _, owner, chat, _ = configured(container, "PAID", settings_changes=EXTRA)
    settings = replace(container.settings, groq_free_account_verified=False,
                       gemini_free_account_verified=False, premium_chat_primary="grok")
    calls = []
    reserved = []

    def respond(request):
        calls.append(request.url.host)
        if len(calls) == 1:
            with service.sessions() as db:
                reserved.extend(db.scalars(select(ProviderQuotaWindow.allocated_tokens)))
            # An error code embedded in a response body is not an HTTP 401.
            return httpx.Response(status, json={"error": {"code": 401}})
        return answer(request)

    service = routed_service(container, settings, respond)
    first = append(container, owner, chat)
    result = asyncio.run(invoke(service, owner, chat, first, "free", True))
    assert result["state"] == "failed" and "credential" not in result["error"]
    with service.sessions.begin() as db:
        assert reserved and sorted(db.scalars(select(ProviderQuotaWindow.allocated_tokens))) == sorted(reserved)
        db.get(ProviderRouteHealth, "openrouter_free").cooldown_until = utcnow() - timedelta(minutes=1)
    second = append(container, owner, chat)
    assert asyncio.run(invoke(service, owner, chat, second, "free"))["state"] == "completed"
    assert calls == [KEYS["openrouter"][0]] * 2


def test_staging_free_never_overrides_stored_decisions_or_production(container):
    from test_chat_tier_routing import publish

    base, owner, other = staging(container)
    settings = free_only(base, owner)
    with container.repository.sessions() as db:
        decision = resolve_entitlement(db, settings, owner)
        assert decision.tier == "FREE" and decision.is_fresh()
        assert not decision.is_fresh(now=decision.observed_at + timedelta(seconds=301))
        for change in (dict(environment="production"), dict(cohort_enforced=False),
                       dict(competition_colocated_worker=False), dict(entitlement_source_version="v2"),
                       dict(auth_issuer="different"), dict(cohort_account_ids=frozenset({other})),
                       dict(chat_tier_routing_enabled=False), dict(access_policy_enabled=False)):
            changed = replace(settings, **change)
            assert resolve_entitlement(db, changed, owner).tier == "UNKNOWN"
            assert work_access_sha256(changed) != work_access_sha256(settings)
    container.settings = replace(settings, entitlement_source="fixture-authority", entitlement_source_version="fixture-v1")
    publish(container, owner, "PAID")
    with container.repository.sessions() as db:
        assert resolve_entitlement(db, settings, owner).tier == "UNKNOWN"
        assert resolve_entitlement(db, container.settings, owner).tier == "PAID"


def test_dedicated_staging_retains_one_slot_and_does_not_grant_work(container):
    base, owner, _ = staging(container)
    settings = replace(free_only(base, owner), competition_colocated_worker=False,
                       staging_dedicated_worker=True)
    assert settings.shared_staging_slot() and settings.free_chat_configured()
    with container.repository.sessions() as db:
        assert access_projection(db, settings, owner)["allowed_reply_modes"] == ["free"]
        assert not access_projection(db, settings, owner)["can_start_work"]
        for overlay in (dict(environment="production"), dict(staging_dedicated_worker=False),
                        dict(competition_colocated_worker=True), dict(cohort_enforced=False)):
            invalid = replace(settings, **overlay)
            assert not invalid.free_chat_configured()
            assert resolve_entitlement(db, invalid, owner).tier == "UNKNOWN"


def test_free_picker_both_transports_share_one_limit_and_pin_replay(container, signed_client):
    settings, owner, _ = staging(container)
    settings = replace(free_only(settings, owner), groq_free_account_verified=False, free_chat_account_rpd=2)
    hits = []
    routed_service(container, settings, lambda req: hits.append(req.url.host) or answer(req))
    client, headers = signed_client
    auth = headers("free-trial")

    def status():
        response = client.get("/api/v1/me", headers=auth)
        assert response.headers["cache-control"] == "no-store"
        return response.json()["free_chat"]

    initial = status()
    assert initial["models"] == ["gemini", "openrouter"]
    assert initial["daily_limit"] == initial["daily_remaining"] == 2
    assert initial["reset_at"].endswith("T00:00:00+00:00")
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Choice"), str(uuid4()))
    for index, model in enumerate(("openrouter", "gemini", "openrouter")):
        item = append(container, owner, chat)
        path = f'/api/v1/conversations/{chat["id"]}/messages/{item["id"]}/reply'
        payload = dict(expected_sequence=item["sequence"], reply_mode="free", free_model=model)
        if index == 0:
            for invalid in ("grok", "deepseek", "arbitrary", "openai/gpt-oss-20b"):
                assert client.post(path, headers=auth, json=dict(payload, free_model=invalid)).status_code == 422
            assert client.post(path, headers=auth, json=dict(payload, free_model="groq")).status_code == 503
            assert status() == initial and not hits
        result = client.post(path + ("/stream" if index == 1 else ""), headers=auth, json=payload)
        if index == 2:
            assert result.status_code == 429 and "00:00 UTC" in result.text
            break
        assert result.status_code == 200
        replay = client.post(path, headers=auth, json=dict(payload, free_model="gemini"))
        assert replay.json()["text"] == "বাংলা উত্তর"
        assert status()["daily_remaining"] == 1 - index
    assert hits == ["openrouter.ai", "generativelanguage.googleapis.com"]


def test_free_picker_excludes_rejected_keys_and_never_falls_back(container, signed_client):
    settings, owner, _ = staging(container)
    hits = []
    routed_service(container, free_only(settings, owner),
                   lambda req: hits.append(req.url.host) or httpx.Response(401))
    client, headers = signed_client
    auth = headers("free-trial")
    chat, _ = container.conversations.create(owner, ConversationCreate(title="Choice"), str(uuid4()))
    for index in range(2):
        item = append(container, owner, chat)
        path = f'/api/v1/conversations/{chat["id"]}/messages/{item["id"]}/reply'
        payload = dict(expected_sequence=item["sequence"], reply_mode="free", free_model="groq")
        result = client.post(path, headers=auth, json=payload)
        assert result.status_code == (503 if index else 200)
        status = client.get("/api/v1/me", headers=auth).json()["free_chat"]
        assert status["models"] == ["gemini", "openrouter"]
        assert status["daily_remaining"] == status["daily_limit"] - 1
    assert hits == ["api.groq.com"]


def test_free_picker_cannot_authorize_a_paid_call(container):
    _, owner, chat, _ = configured(container, "PAID", settings_changes=EXTRA)
    service = routed_service(container, container.settings, lambda req: pytest.fail("unexpected dispatch"))
    item = append(container, owner, chat)
    for mode in (None, "premium"):
        with pytest.raises(CoworkerError, match="choose Free Chat"):
            asyncio.run(service.reply(owner, chat["id"], item["id"], item["sequence"],
                                      reply_mode=mode, free_model="gemini"))
    with service.sessions() as db:
        assert db.scalar(select(ProviderLease)) is None
        assert db.scalar(select(ProviderQuotaWindow)) is None


@pytest.mark.parametrize("streaming", [False, True])
def test_free_rate_limit_explains_quota_without_retry_or_disclosure(container, streaming):
    _, owner, chat, _ = configured(container, "FREE", settings_changes=EXTRA)
    settings = replace(container.settings, groq_free_account_verified=False, gemini_free_account_verified=False)
    hits = []
    service = routed_service(container, settings, lambda req: hits.append(req.url.host) or
                             httpx.Response(429, text="private upstream diagnostic"))
    item = append(container, owner, chat)
    result = asyncio.run(invoke(service, owner, chat, item, "free", streaming))
    assert result["state"] == "failed" and "rate limited" in result["error"]
    assert "counted" in result["error"] and "private" not in str(result)
    assert asyncio.run(invoke(service, owner, chat, item, "free", not streaming)) == result
    assert hits == ["openrouter.ai"]
    with service.sessions() as db:
        assert db.scalar(select(ProviderQuotaWindow.requests).where(
            ProviderQuotaWindow.scope == owner, ProviderQuotaWindow.window_seconds == 86400)) == 1
        assert db.scalar(select(ProviderLease)) is None


def test_free_auto_prefers_stable_route_but_explicit_choice_recovers_first(container, monkeypatch):
    from services.coworker import provider_capacity as capacity

    now = utcnow().replace(hour=10, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(capacity, "utcnow", lambda: now)
    providers = ("openrouter", "gemini")
    with container.repository.sessions.begin() as db:
        def auto():
            return capacity.select_chat_provider(db, providers, "free", rotate_free=True)

        assert auto() == "openrouter"
        capacity.record_free_route_failure(db, container.settings, health_lane="openrouter_free")
        assert auto() == "gemini"
        with pytest.raises(CoworkerError, match="recovering"):
            capacity.select_chat_provider(db, ("openrouter",), "free", rotate_free=True)
        now += timedelta(minutes=6)
        assert auto() == "gemini"
        assert capacity.select_chat_provider(db, ("openrouter",), "free", rotate_free=True) == "openrouter"
        assert capacity.free_chat_status(db, container.settings, "fixture", providers)["models"] == list(providers)
        now += timedelta(hours=1)
        assert auto() == "openrouter"
        # If all routes have recent failures, honor the hard cooldown, then resume rotation.
        capacity.record_free_route_failure(db, container.settings, health_lane="openrouter_free")
        now += timedelta(minutes=6)
        capacity.record_free_route_failure(db, container.settings, health_lane="gemini_free")
        assert auto() == "openrouter"
        now += timedelta(minutes=6)
        assert auto() == "openrouter"
        assert db.scalar(select(ProviderQuotaWindow)) is None


def test_free_picker_shares_service_limit_and_recovers_at_midnight(container, signed_client, monkeypatch):
    from services.coworker import provider_capacity

    settings, owner, other = staging(container)
    hits = []
    settings = replace(settings, free_chat_rpd=1, free_chat_account_rpd=5)
    routed_service(container, settings, lambda req: hits.append(req.url.host) or answer(req))
    client, headers = signed_client
    auth = headers("paid-trial")
    with container.repository.sessions.begin() as db:
        db.add(ProviderRouteHealth(route_lane="gemini_free", cooldown_until=utcnow() + timedelta(minutes=1)))
    assert client.get("/api/v1/me", headers=auth).json()["free_chat"]["models"] == ["groq", "openrouter"]

    def request(account_id, subject, model):
        chat, _ = container.conversations.create(account_id, ConversationCreate(title="Choice"), str(uuid4()))
        item = append(container, account_id, chat)
        path = f'/api/v1/conversations/{chat["id"]}/messages/{item["id"]}/reply'
        return client.post(path, headers=headers(subject), json={
            "expected_sequence": item["sequence"], "reply_mode": "free", "free_model": model,
        })

    assert request(owner, "free-trial", "gemini").status_code == 503
    assert not hits
    assert request(owner, "free-trial", "openrouter").status_code == 200
    assert request(other, "paid-trial", "groq").status_code == 429
    assert client.get("/api/v1/me", headers=auth).json()["free_chat"]["daily_remaining"] == 0
    tomorrow = (utcnow() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(provider_capacity, "utcnow", lambda: tomorrow)
    renewed = client.get("/api/v1/me", headers=auth).json()["free_chat"]
    assert renewed["daily_remaining"] == renewed["daily_limit"] == 1
    assert "gemini" in renewed["models"]
    assert hits == ["openrouter.ai"]
