"""Account policy, payload isolation and one-claim Chat routing at real HTTP adapters."""
import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from test_coworker import ISSUER, account, signed_client
from services.coworker.access_policy import EntitlementDecision, publish_entitlement
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.conversation_groq import GroqReplyModel
from services.coworker.conversation_replies import ConversationReplyService, DeepSeekReplyModel
from services.coworker.conversation_schemas import ConversationCreate, ConversationReplyCreate, MessageCreate
from services.coworker.errors import CoworkerError
from services.coworker.models import (
    AuditEvent, Base, ConversationMessage, DailyUsage, Project, ProjectResource, ProviderDailyUsage,
    ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, utcnow,
)


@pytest.fixture
def container(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'routing.sqlite3'}", auth_issuer=ISSUER,
                        environment="development", storage_backend="local", local_storage_path=tmp_path / "objects")
    value = Container.create(settings)
    engine = value.repository.sessions.kw["bind"]
    Base.metadata.create_all(engine)
    yield value
    engine.dispose()


def publish(container, owner, tier, sequence=1):
    now = utcnow()
    with container.repository.sessions.begin() as db:
        publish_entitlement(db, container.settings, owner=owner, tier=tier,
                            source="fixture-authority", source_version="fixture-v1",
                            revision=f"private-entitlement-{sequence}", sequence=sequence,
                            observed_at=now, expires_at=now + timedelta(seconds=240))


def configured(container, tier="PAID", *, subject="alice", settings_changes=None):
    settings = replace(
        container.settings, conversations_enabled=True, conversation_replies_enabled=True,
        access_policy_enabled=True, chat_tier_routing_enabled=True,
        entitlement_source="fixture-authority", entitlement_source_version="fixture-v1",
        deepseek_api_key="fixture-paid", groq_api_key="fixture-free", groq_free_account_verified=True,
        free_chat_admission_enabled=True, free_chat_rpm=100, free_chat_rpd=1000,
        free_chat_tpm=200000, free_chat_tpd=2000000,
        **(settings_changes or {}),
    )
    container.settings = settings
    container.conversations.settings = settings
    owner = account(container, subject)
    publish(container, owner, tier)
    calls = {"free": [], "premium": []}

    def transport(mode):
        def respond(request):
            calls[mode].append(request)
            payload = json.loads(request.content)
            text = "বাংলা free answer" if mode == "free" else "Paid answer"
            if payload["stream"]:
                body = (
                    "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}) + "\n\n"
                    'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
                    'data: [DONE]\n\n'
                )
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
            return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": text}}]})
        return httpx.MockTransport(respond)

    service = ConversationReplyService(
        container.conversations, settings, DeepSeekReplyModel(settings, transport("premium")),
        groq_model=GroqReplyModel(settings, transport("free")),
    )
    container.conversation_replies = service
    conversation, _ = container.conversations.create(owner, ConversationCreate(title="Modes"), "routing-conversation")
    return service, owner, conversation, calls


def append(container, owner, conversation, text="বাংলায় উত্তর দিন।", *, intent="chat", key=None):
    message, _ = container.conversations.append_message(owner, conversation["id"], MessageCreate(
        text=text, intent=intent, client_request_key=key or str(uuid4()),
    ))
    return message


async def invoke(service, owner, conversation, message, mode, streaming=False):
    args = (owner, conversation["id"], message["id"], message["sequence"])
    if not streaming:
        return await service.reply(*args, reply_mode=mode)
    claim, queue = await service.prepare_stream(*args, reply_mode=mode)
    events = [event async for event in service.stream_events(claim, queue)]
    assert events[0][0] == "snapshot"
    return events[-1][1]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("tier,mode,expected", [
    ("FREE", "free", "free"), ("FREE", "premium", 403),
    ("PAID", "free", "free"), ("PAID", "premium", "premium"),
    ("UNKNOWN", "free", 503), ("UNKNOWN", "premium", 503),
])
def test_entitlement_and_mode_matrix_at_transport_boundary(container, tier, mode, expected, streaming):
    service, owner, conversation, calls = configured(container, tier)
    message = append(container, owner, conversation)
    if isinstance(expected, int):
        with pytest.raises(CoworkerError) as error:
            asyncio.run(invoke(service, owner, conversation, message, mode, streaming))
        assert error.value.status_code == expected
        assert not calls["free"] and not calls["premium"]
        with service.sessions() as db:
            assert db.get(ConversationMessage, message["id"]).assistant_reply is None
            assert db.scalar(select(ProviderLease)) is None
        return
    result = asyncio.run(invoke(service, owner, conversation, message, mode, streaming))
    assert result["state"] == "completed" and result["reply_mode"] == expected
    assert len(calls[expected]) == 1 and len(calls["premium" if expected == "free" else "free"]) == 0
    assert "private-entitlement" not in json.dumps(result) and "_routing" not in result
    with service.sessions() as db:
        assert db.scalar(select(ProviderLease)) is None
        if expected == "free":
            assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
            assert db.scalar(select(ProviderDailyUsage)) is None


@pytest.mark.parametrize("mode", [None, "free", "premium"])
def test_replay_keeps_original_mode_without_resolving_new_entitlement(container, mode):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    first = asyncio.run(invoke(service, owner, conversation, message, "premium"))
    publish(container, owner, "FREE", sequence=2)
    service.settings = replace(service.settings, deepseek_api_key="", groq_api_key="")
    service.entitlement_resolver = lambda *_args, **_kwargs: pytest.fail("Replay resolved new entitlement")
    assert asyncio.run(invoke(service, owner, conversation, message, mode)) == first
    assert len(calls["premium"]) == 1 and not calls["free"]


@pytest.mark.parametrize("streaming", [False, True])
def test_free_prompt_omits_both_sides_of_all_history(container, streaming):
    service, owner, conversation, calls = configured(container)
    prior = append(container, owner, conversation, "PRIVATE WORK USER TEXT", intent="work")
    with service.sessions.begin() as db:
        row = db.get(ConversationMessage, prior["id"])
        row.assistant_reply = {"state": "completed", "text": "PREMIUM PRIVATE ANSWER"}
        row.resource_links = [{"resource_type": "agent_run", "resource_id": str(uuid4())}]
    current = append(container, owner, conversation, "Only this current plain question")
    result = asyncio.run(invoke(service, owner, conversation, current, "free", streaming))
    payload = json.loads(calls["free"][0].content)
    assert len(payload["messages"]) == 2
    assert payload["messages"][-1]["content"] == "Only this current plain question"
    assert "PRIVATE" not in json.dumps(payload)
    assert result["context_truncated"] is True
    stored = container.conversations.messages(owner, conversation["id"])["items"]
    assert stored[0]["text"] == "PRIVATE WORK USER TEXT"
    assert stored[0]["assistant_reply"]["text"] == "PREMIUM PRIVATE ANSWER"


@pytest.mark.parametrize("marker", ["source", "work", "project", "intent"])
def test_free_context_rejection_precedes_fetch_and_reservation(container, marker):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    with service.sessions.begin() as db:
        row = db.get(ConversationMessage, message["id"])
        if marker == "source":
            row.selected_sources = [{"resource_id": str(uuid4()), "private": "MUST NOT FETCH"}]
        elif marker == "work":
            row.resource_links = [{"resource_type": "agent_run", "resource_id": str(uuid4())}]
        elif marker == "intent":
            row.reply_mode_intent = "work"
        else:
            project = Project(id=str(uuid4()), owner_id=owner, idempotency_key="linked-project",
                              fingerprint="a" * 64, name="PRIVATE PROJECT", description="PRIVATE INSTRUCTIONS")
            db.add(project)
            db.flush()
            db.add(ProjectResource(project_id=project.id, owner_id=owner, resource_type="conversation", resource_id=conversation["id"]))
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, message, "free"))
    assert error.value.code == "free_chat_context_unavailable"
    assert not calls["free"] and not calls["premium"]
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).assistant_reply is None
        assert db.scalar(select(ProviderLease)) is None


def test_closed_reply_schema_allows_only_mode_preference():
    assert ConversationReplyCreate(expected_sequence=1, reply_mode="free").reply_mode == "free"
    for forged in ({"tier": "PAID"}, {"provider": "deepseek"}, {"model": "other"}, {"reply_mode": "groq"}):
        with pytest.raises(ValueError):
            ConversationReplyCreate(expected_sequence=1, **forged)


@pytest.mark.parametrize("streaming", [False, True])
def test_public_endpoints_preserve_mode_and_never_expose_receipts(container, signed_client, streaming):
    service, owner, conversation, calls = configured(container, "PAID")
    message = append(container, owner, conversation)
    client, headers = signed_client
    base = f'/api/v1/conversations/{conversation["id"]}/messages/{message["id"]}/reply'
    response = client.post(base + ("/stream" if streaming else ""),
                           json={"expected_sequence": message["sequence"], "reply_mode": "free"}, headers=headers())
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert '"reply_mode":"free"' in response.text
    assert "private-entitlement" not in response.text and "_routing" not in response.text
    history = client.get(f'/api/v1/conversations/{conversation["id"]}/messages', headers=headers())
    assert history.status_code == 200 and "_routing" not in history.text
    assert history.json()["items"][0]["intent"] == "chat"
    for forged in ({"provider": "deepseek"}, {"tier": "PAID"}, {"model": "private"}, {"reply_mode": "invalid"}):
        denied = client.post(base, json={"expected_sequence": 1, **forged}, headers=headers())
        assert denied.status_code == 422
    assert len(calls["free"]) == 1 and not calls["premium"]
    with service.sessions() as db:
        stored = db.get(ConversationMessage, message["id"])
        assert stored.assistant_reply["_routing"]["entitlement_revision"] == "private-entitlement-1"
        assert stored.entitlement_revision == "private-entitlement-1" and stored.plain_chat_eligible


def test_old_clients_default_by_authoritative_tier_and_recheck_next_message(container):
    service, owner, conversation, calls = configured(container, "FREE")
    first = append(container, owner, conversation)
    assert asyncio.run(invoke(service, owner, conversation, first, None))["reply_mode"] == "free"
    publish(container, owner, "PAID", sequence=2)
    second = append(container, owner, conversation)
    assert asyncio.run(invoke(service, owner, conversation, second, None))["reply_mode"] == "premium"
    publish(container, owner, "FREE", sequence=3)
    third = append(container, owner, conversation)
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, third, "premium"))
    assert error.value.code == "paid_access_required"
    assert len(calls["free"]) == len(calls["premium"]) == 1


def test_disabled_routing_keeps_legacy_but_explicit_free_never_spends_paid(container):
    service, owner, conversation, calls = configured(container, "PAID")
    service.settings = replace(service.settings, access_policy_enabled=False, chat_tier_routing_enabled=False)
    service.entitlement_resolver = lambda *_args: pytest.fail("Legacy called entitlement resolver")
    free = append(container, owner, conversation)
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, free, "free"))
    assert error.value.code == "free_chat_unavailable"
    assert not calls["premium"] and not calls["free"]
    legacy = asyncio.run(invoke(service, owner, conversation, free, None))
    assert legacy["state"] == "completed" and "reply_mode" not in legacy
    assert len(calls["premium"]) == 1


def test_replay_survives_closed_admission_and_missing_credentials(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    first = asyncio.run(invoke(service, owner, conversation, message, "free"))
    service.settings = replace(service.settings, conversation_replies_enabled=False,
                               free_chat_admission_enabled=False, groq_api_key="", deepseek_api_key="")
    service.entitlement_resolver = lambda *_args: pytest.fail("Closed admission replay used new authority")
    assert asyncio.run(invoke(service, owner, conversation, message, "premium", True)) == first
    assert len(calls["free"]) == 1 and not calls["premium"]


def test_disabled_free_route_does_not_resolve_or_fall_through_to_paid(container):
    service, owner, conversation, calls = configured(container, "FREE")
    message = append(container, owner, conversation)
    service.settings = replace(service.settings, chat_tier_routing_enabled=False)
    service.entitlement_resolver = lambda *_args: pytest.fail("Closed explicit free route looked up entitlement")
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, message, "free"))
    assert error.value.code == "free_chat_unavailable" and error.value.status_code == 503
    service.entitlement_resolver = None
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, message, None))
    assert error.value.code == "paid_access_required"
    assert not calls["free"] and not calls["premium"]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("tier", ["FREE", "PAID"])
def test_disabled_provider_closes_free_chat_at_the_http_boundary(container, signed_client, tier, streaming):
    service, owner, conversation, calls = configured(container, tier, settings_changes={"chat_provider": "disabled"})
    message = append(container, owner, conversation)
    client, headers = signed_client
    path = f'/api/v1/conversations/{conversation["id"]}/messages/{message["id"]}/reply'
    if streaming:
        path += "/stream"

    response = client.post(path, headers=headers(), json={"expected_sequence": 1, "reply_mode": "free"})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "free_chat_unavailable"
    assert not calls["free"] and not calls["premium"]
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).assistant_reply is None
        assert db.scalar(select(ProviderLease)) is None
        assert db.scalar(select(ProviderQuotaWindow)) is None
    profile = client.get("/api/v1/me", headers=headers())
    assert profile.status_code == 200
    assert profile.json()["access"]["allowed_reply_modes"] == []
    assert profile.json()["access"]["default_reply_mode"] is None


@pytest.mark.parametrize("streaming", [False, True])
def test_disabled_provider_blocks_direct_free_transport(container, streaming):
    from services.coworker.conversation_groq import GroqReplyError

    service, _owner, _conversation, calls = configured(container, settings_changes={"chat_provider": "disabled"})
    messages = [{"role": "system", "content": "Fixture policy."}, {"role": "user", "content": "Hello."}]

    async def attempt():
        if streaming:
            return [part async for part in service.groq_model.stream(messages)]
        return await service.groq_model.generate(messages)

    with pytest.raises(GroqReplyError):
        asyncio.run(attempt())
    assert not calls["free"] and not calls["premium"]


@pytest.mark.parametrize("streaming", [False, True])
def test_disabled_provider_preserves_completed_free_reply_without_redispatch(container, streaming):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    first = asyncio.run(invoke(service, owner, conversation, message, "free"))
    service.settings = replace(service.settings, chat_provider="disabled")
    service.entitlement_resolver = lambda *_args: pytest.fail("Stored reply requested new access")

    assert asyncio.run(invoke(service, owner, conversation, message, "free", streaming)) == first
    assert len(calls["free"]) == 1 and not calls["premium"]


def test_project_reply_replays_after_project_and_reply_flags_close(container):
    service, owner, conversation, calls = configured(container)
    service.settings = replace(service.settings, projects_enabled=True)
    message = append(container, owner, conversation)
    with service.sessions.begin() as db:
        project = Project(id=str(uuid4()), owner_id=owner, idempotency_key="retained-project",
                          fingerprint="a" * 64, name="Retained project", description="Use short answers")
        db.add(project)
        db.flush()
        project_id = project.id
        db.add(ProjectResource(project_id=project.id, owner_id=owner, resource_type="conversation", resource_id=conversation["id"]))
    args = (owner, conversation["id"], message["id"], 1, project_id)
    result = asyncio.run(service.reply(*args, reply_mode="premium"))
    service.settings = replace(service.settings, projects_enabled=False, conversation_replies_enabled=False, deepseek_api_key="")
    service.entitlement_resolver = lambda *_args: pytest.fail("A retained project answer requested new access")
    assert asyncio.run(service.reply(*args, reply_mode="free")) == result
    assert len(calls["premium"]) == 1


@pytest.mark.parametrize("case", ["foreign", "stale", "missing_free_key", "missing_paid_key", "expired", "quota", "too_long"])
def test_admission_failures_have_no_claim_or_transport(container, case):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation, "অ" * 2000 if case == "too_long" else "Hi")
    mode = "premium" if case == "missing_paid_key" else "free"
    if case == "foreign":
        owner = account(container, "other")
        service.entitlement_resolver = lambda *_args: pytest.fail("Foreign owner looked up plan")
    elif case == "stale":
        message = {**message, "sequence": 99}
        service.entitlement_resolver = lambda *_args: pytest.fail("Stale sequence looked up plan")
    elif case == "missing_free_key":
        service.settings = replace(service.settings, groq_api_key="")
    elif case == "missing_paid_key":
        service.settings = replace(service.settings, deepseek_api_key="")
    elif case == "expired":
        service.entitlement_resolver = lambda *_args: EntitlementDecision(
            owner, "PAID", revision="expired", observed_at=utcnow() - timedelta(seconds=60),
            expires_at=utcnow() - timedelta(seconds=1))
    elif case == "quota":
        service.settings = replace(service.settings, free_chat_tpm=1)
    with pytest.raises(CoworkerError):
        asyncio.run(invoke(service, owner, conversation, message, mode))
    assert not calls["free"] and not calls["premium"]
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).assistant_reply is None
        assert db.scalar(select(ProviderLease)) is None


def test_concurrent_winner_precedes_a_failed_entitlement_lookup(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    winner = ConversationReplyService(container.conversations, service.settings, service.model, groq_model=service.groq_model)

    def lookup(_db, _settings, _owner):
        winner.claim(owner, conversation["id"], message["id"], message["sequence"], reply_mode="free")
        raise TimeoutError("private upstream entitlement diagnostic")

    service.entitlement_resolver = lookup
    replay = asyncio.run(invoke(service, owner, conversation, message, "premium"))
    assert replay["state"] == "generating" and replay["reply_mode"] == "free"
    assert not calls["free"] and not calls["premium"]
    with service.sessions() as db:
        assert len(list(db.scalars(select(ProviderLease)))) == 1
        assert list(db.scalars(select(ProviderQuotaWindow.requests))) == [1, 1, 1]


@pytest.mark.parametrize("mode", ["free", "premium"])
def test_expiry_during_provider_admission_rolls_back_reservation_and_claim(container, monkeypatch, mode):
    import services.coworker.access_policy as policy
    import services.coworker.conversation_replies as replies

    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    expired_at = utcnow() + timedelta(seconds=301)
    function = "acquire_free_chat_lease" if mode == "free" else "acquire_provider_lease"
    acquire = getattr(replies, function)

    def acquire_after_wait(*args, **kwargs):
        lease = acquire(*args, **kwargs)
        # The provider advisory lock can wait longer than the decision's
        # remaining validity. Its reservation must remain uncommitted.
        monkeypatch.setattr(policy, "utcnow", lambda: expired_at)
        return lease

    monkeypatch.setattr(replies, function, acquire_after_wait)
    with pytest.raises(CoworkerError) as error:
        asyncio.run(invoke(service, owner, conversation, message, mode))
    assert error.value.code == "entitlement_unavailable"
    assert not calls["free"] and not calls["premium"]
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).assistant_reply is None
        assert db.scalar(select(ProviderLease)) is None
        assert db.scalar(select(ProviderQuotaWindow)) is None
        assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
        assert db.scalar(select(ProviderDailyUsage)) is None


def test_ordinary_and_stream_requests_cannot_change_the_claimed_adapter(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)

    async def race():
        entered, release = asyncio.Event(), asyncio.Event()

        async def respond(request):
            calls["free"].append(request)
            entered.set()
            await release.wait()
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
                'data: {"choices":[{"index":0,"delta":{"content":"captured free"},"finish_reason":"stop"}]}\n\n'
                'data: [DONE]\n\n'))

        service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(respond))
        claim, queue = await service.prepare_stream(owner, conversation["id"], message["id"], 1, reply_mode="free")
        await entered.wait()
        replay = await service.reply(owner, conversation["id"], message["id"], 1, reply_mode="premium")
        assert replay["state"] == "generating" and replay["reply_mode"] == "free"
        service.groq_model = None
        release.set()
        events = [event async for event in service.stream_events(claim, queue)]
        assert events[-1][1]["text"] == "captured free"
        assert events[-1][1]["reply_mode"] == "free"

    asyncio.run(race())
    assert len(calls["free"]) == 1 and not calls["premium"]
    with service.sessions() as db:
        assert db.scalar(select(ProviderLease)) is None
        assert len(list(db.scalars(select(AuditEvent).where(AuditEvent.action == "conversation.reply_requested")))) == 1


def test_provider_failure_has_no_fallback_and_leaves_paid_route_available(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)

    def fail(request):
        calls["free"].append(request)
        return httpx.Response(429, headers={"retry-after": "20"}, text="private prompt and key")

    service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(fail))
    result = asyncio.run(invoke(service, owner, conversation, message, "free"))
    assert result["state"] == "failed" and result["text"] == ""
    assert "private prompt" not in str(result) and not calls["premium"]
    assert asyncio.run(invoke(service, owner, conversation, message, "premium")) == result
    paid = append(container, owner, conversation)
    assert asyncio.run(invoke(service, owner, conversation, paid, "premium"))["state"] == "completed"
    assert len(calls["free"]) == len(calls["premium"]) == 1


@pytest.mark.parametrize("streaming", [False, True])
def test_lost_free_response_keeps_quota_and_cannot_dispatch_again(container, streaming):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    reserved = []

    def lose_response(request):
        calls["free"].append(request)
        with service.sessions() as db:
            reserved.extend(db.scalars(select(ProviderQuotaWindow.allocated_tokens)))
        raise httpx.ReadError("PRIVATE UNKNOWN UPSTREAM OUTCOME", request=request)

    service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(lose_response))
    result = asyncio.run(invoke(service, owner, conversation, message, "free", streaming))
    assert result["state"] == "failed" and result["text"] == ""
    assert "PRIVATE" not in json.dumps(result) and "_routing" not in result
    assert asyncio.run(invoke(service, owner, conversation, message, "premium", not streaming)) == result
    assert len(calls["free"]) == 1 and not calls["premium"]
    with service.sessions() as db:
        assert reserved and sorted(db.scalars(select(ProviderQuotaWindow.allocated_tokens))) == sorted(reserved)
        assert db.scalar(select(ProviderLease)) is None
        assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
        assert db.scalar(select(ProviderDailyUsage)) is None
        assert not db.get(ConversationMessage, message["id"]).plain_chat_eligible


@pytest.mark.parametrize("streaming", [False, True])
def test_cancelled_free_attempt_persists_interruption_and_releases_only_its_lane(container, streaming):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)

    async def exercise():
        entered = asyncio.Event()

        async def hold(request):
            calls["free"].append(request)
            entered.set()
            await asyncio.Event().wait()

        service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(hold))
        args = (owner, conversation["id"], message["id"], message["sequence"])
        if streaming:
            claim, queue = await service.prepare_stream(*args, reply_mode="free")
            task = next(iter(service._stream_tasks))
        else:
            task = asyncio.create_task(service.reply(*args, reply_mode="free"))
        await asyncio.wait_for(entered.wait(), 5)
        with service.sessions() as db:
            reserved = sorted(db.scalars(select(ProviderQuotaWindow.allocated_tokens)))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        result = await service.reply(*args, reply_mode="premium")
        assert result["state"] == "interrupted" and result["text"] == "" and result["reply_mode"] == "free"
        assert "_routing" not in result
        if streaming:
            events = [event async for event in service.stream_events(claim, queue)]
            assert events[-1] == ("final", result)
        with service.sessions() as db:
            assert reserved and sorted(db.scalars(select(ProviderQuotaWindow.allocated_tokens))) == reserved
            assert db.scalar(select(ProviderLease)) is None
            assert db.scalar(select(ProviderRouteHealth)) is None
            assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
            assert db.scalar(select(ProviderDailyUsage)) is None
            assert not db.get(ConversationMessage, message["id"]).plain_chat_eligible

    asyncio.run(exercise())
    assert len(calls["free"]) == 1 and not calls["premium"]


@pytest.mark.parametrize("streaming", [False, True])
def test_validated_free_usage_settles_free_quota_without_paid_allocation(container, streaming):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    usage = {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130,
             "completion_tokens_details": {"reasoning_tokens": 20}}

    def measured(request):
        calls["free"].append(request)
        if streaming:
            frames = [
                {"choices": [{"index": 0, "delta": {"content": "Measured answer"}, "finish_reason": "stop"}]},
                {"choices": [], "usage": usage},
            ]
            body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
        return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": "Measured answer"}}], "usage": usage})

    service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(measured))
    result = asyncio.run(invoke(service, owner, conversation, message, "free", streaming))
    assert result["state"] == "completed"
    with service.sessions() as db:
        assert list(db.scalars(select(ProviderQuotaWindow.allocated_tokens))) == [130, 130, 130]
        assert db.scalar(select(ProviderLease)) is None
        assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
        assert db.scalar(select(ProviderDailyUsage)) is None
    assert len(calls["free"]) == 1 and not calls["premium"]


def test_conflicting_free_stream_usage_keeps_full_reservation(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)
    reserved = []

    def conflicting(request):
        calls["free"].append(request)
        with service.sessions() as db:
            reserved.extend(db.scalars(select(ProviderQuotaWindow.allocated_tokens)))
        frames = [
            {"choices": [{"index": 0, "delta": {"content": "Answer with ambiguous usage"}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 70, "completion_tokens": 30, "total_tokens": 100}},
            {"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1}},
        ]
        body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    service.groq_model = GroqReplyModel(service.settings, httpx.MockTransport(conflicting))
    result = asyncio.run(invoke(service, owner, conversation, message, "free", True))
    assert result["state"] == "completed"
    with service.sessions() as db:
        assert reserved and sorted(db.scalars(select(ProviderQuotaWindow.allocated_tokens))) == sorted(reserved)
        assert db.scalar(select(ProviderLease)) is None
        assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
        assert db.scalar(select(ProviderDailyUsage)) is None
    assert len(calls["free"]) == 1 and not calls["premium"]


def test_detached_stream_completes_with_bounded_coalesced_queue(container):
    service, owner, conversation, calls = configured(container)
    message = append(container, owner, conversation)

    class TinyDeltas:
        async def stream(self, _messages):
            for _ in range(2000):
                yield "x"

    service.groq_model = TinyDeltas()

    async def detached():
        claim, queue = await service.prepare_stream(owner, conversation["id"], message["id"], 1, reply_mode="free")
        # No consumer is present until the durable producer has finished.
        await asyncio.gather(*tuple(service._stream_tasks))
        assert queue.qsize() <= 64
        events = [event async for event in service.stream_events(claim, queue)]
        assert "".join(value["delta"] for name, value in events if name == "delta") == "x" * 2000
        assert events[-1][1]["text"] == "x" * 2000
        assert "_routing" not in json.dumps(events)

    asyncio.run(detached())
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).assistant_reply["state"] == "completed"
        assert db.scalar(select(ProviderLease)) is None


def test_legacy_message_fingerprint_and_save_only_do_not_infer(container):
    from services.coworker.conversation_repository import fingerprint
    service, owner, conversation, calls = configured(container)
    request = MessageCreate(text="An old client message", client_request_key="legacy-message")
    message, created = container.conversations.append_message(owner, conversation["id"], request)
    assert created
    with service.sessions() as db:
        assert db.get(ConversationMessage, message["id"]).fingerprint == fingerprint({
            "text": "An old client message", "selected_resource_ids": [],
        })
    replay, created = container.conversations.append_message(owner, conversation["id"], request)
    assert not created and replay == message
    append(container, owner, conversation, "PRIVATE SAVE ONLY", intent="save")
    assert not calls["free"] and not calls["premium"]


def test_unpaid_work_intent_is_denied_without_denying_plain_save(container):
    service, owner, conversation, calls = configured(container, "FREE")
    with pytest.raises(CoworkerError) as error:
        append(container, owner, conversation, intent="work")
    assert error.value.code == "paid_access_required"
    saved = append(container, owner, conversation, intent="save")
    assert saved["intent"] == "save" and saved["assistant_reply"] is None
    assert not calls["free"] and not calls["premium"]


def test_private_provisioning_updates_existing_profile_without_exposing_a_public_grant(container, signed_client):
    from services.coworker.provisioning import ingest_receipt

    client, headers = signed_client
    settings = replace(container.settings, access_policy_enabled=True, chat_tier_routing_enabled=True,
                       entitlement_source="fixture-authority", entitlement_source_version="v1",
                       conversations_enabled=True, conversation_replies_enabled=True, deepseek_api_key="fixture")
    container.settings = settings

    def access():
        response = client.get("/api/v1/me", headers=headers())
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        return response.json()["access"]

    sessions = container.repository.sessions
    assert access()["status"] == "unknown"
    now = utcnow()
    original = dict(issuer=ISSUER, subject="alice", tier="PAID", source="fixture-authority", source_version="v1",
                    revision="one", sequence=1, observed_at=now.isoformat(), expires_at=(now + timedelta(seconds=120)).isoformat())

    def publish_record(**changes):
        ingest_receipt(sessions, settings, json.dumps(original | changes).encode())

    for invalid in ({"subject": "missing"}, {"issuer": "https://different.example"}, {"source": "browser"},
                    {"source_version": "v2"}, {"tier": "TRIAL"}, {"sequence": True}, {"owner": "alice"},
                    {"observed_at": now.replace(tzinfo=None).isoformat()},
                    {"expires_at": (now + timedelta(seconds=301)).isoformat()}):
        with pytest.raises(ValueError):
            publish_record(**invalid)
    with pytest.raises(ValueError):
        ingest_receipt(sessions, settings, b'{"tier":"FREE",' + json.dumps(original).encode()[1:])
    assert access()["status"] == "unknown"
    publish_record()
    publish_record()
    assert access()["can_start_work"] and "premium" in access()["allowed_reply_modes"]
    with sessions() as db:
        assert len(db.scalars(select(AuditEvent).where(AuditEvent.action == "access.entitlement_published")).all()) == 1
    publish_record(tier="FREE", revision="two", sequence=2)
    with pytest.raises(ValueError):
        publish_record()
    assert access()["tier"] == "free" and not access()["can_start_work"]
    publish_record(tier="UNKNOWN", revision="three", sequence=3)
    assert access()["status"] == "unknown"
