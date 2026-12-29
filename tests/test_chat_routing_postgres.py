"""One message claim survives route races and process replacement in PostgreSQL."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from services.coworker.access_policy import resolve_entitlement
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.conversation_replies import ConversationReplyService
from services.coworker.conversation_repository import ConversationRepository
from services.coworker.database import session_factory
from services.coworker.migrate import upgrade
from services.coworker.models import (
    AuditEvent, ConversationMessage, DailyUsage, ProviderDailyUsage,
    ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, utcnow,
)
from test_chat_tier_routing import append, configured, invoke
from test_coworker import ISSUER

pytestmark = [
    pytest.mark.coworker_integration,
    pytest.mark.skipif(not os.getenv("SHUDDHO_TEST_POSTGRES_URL"), reason="Dedicated PostgreSQL test database required"),
]


@pytest.fixture
def pg_container(tmp_path):
    url = os.environ["SHUDDHO_TEST_POSTGRES_URL"]
    upgrade(url)
    settings = Settings(database_url=url, auth_issuer=ISSUER, environment="development",
                        storage_backend="local", local_storage_path=tmp_path / "objects")
    value = Container.create(settings)

    def clear_test_capacity():
        with value.repository.sessions.begin() as db:
            for table in (ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, ProviderDailyUsage):
                db.execute(delete(table))

    clear_test_capacity()
    try:
        yield value
    finally:
        # Some tests intentionally stop with a live claim. Keep later worker
        # capacity tests independent of which contender won the final race.
        clear_test_capacity()
        value.repository.sessions.kw["bind"].dispose()


def test_cross_replica_ordinary_stream_and_mode_race_admits_one_transport(pg_container):
    base, owner, conversation, calls = configured(pg_container, subject=str(uuid4()))
    message = append(pg_container, owner, conversation)
    barrier = Barrier(4)

    def contender(index):
        sessions = session_factory(base.settings.database_url)
        repository = ConversationRepository(sessions, base.settings)

        def resolve_then_race(db, settings, account_id):
            decision = resolve_entitlement(db, settings, account_id)
            barrier.wait(timeout=20)
            return decision

        service = ConversationReplyService(repository, base.settings, base.model,
            groq_model=base.groq_model, entitlement_resolver=resolve_then_race)
        try:
            return asyncio.run(invoke(service, owner, conversation, message,
                "free" if index % 2 else "premium", streaming=index >= 2))
        finally:
            sessions.kw["bind"].dispose()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(contender, range(4)))
    assert sum(len(value) for value in calls.values()) == 1
    with base.sessions() as db:
        row = db.get(ConversationMessage, message["id"])
        assert row.assistant_reply["state"] == "completed"
        mode = row.assistant_reply["reply_mode"]
        assert all(result["reply_mode"] == mode for result in results)
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.owner_id == owner, AuditEvent.action == "conversation.reply_requested")) == 1
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0
        if mode == "free":
            assert list(db.scalars(select(ProviderQuotaWindow.requests))) == [1, 1, 1]
            assert db.get(DailyUsage, (owner, utcnow().date().isoformat())) is None
            assert db.scalar(select(func.count()).select_from(ProviderDailyUsage)) == 0
        else:
            assert db.scalar(select(func.count()).select_from(ProviderQuotaWindow)) == 0


def test_committed_free_claim_is_replay_only_after_process_loss_and_route_close(pg_container):
    base, owner, conversation, calls = configured(pg_container, subject=str(uuid4()))
    message = append(pg_container, owner, conversation)
    claim, _messages = base.claim(owner, conversation["id"], message["id"], message["sequence"], reply_mode="free")
    assert claim["state"] == "generating"
    # The process died after commit but before its transport. A new process does
    # not own permission to retry or change the original mode.
    with base.sessions.begin() as db:
        row = db.get(ConversationMessage, message["id"])
        row.assistant_reply = {**row.assistant_reply, "started_at": (utcnow() - timedelta(minutes=3)).isoformat()}
    settings = replace(base.settings, conversation_replies_enabled=False, free_chat_admission_enabled=False,
                       deepseek_api_key="", groq_api_key="")
    sessions = session_factory(settings.database_url)
    replacement = ConversationReplyService(ConversationRepository(sessions, settings), settings,
        base.model, groq_model=base.groq_model,
        entitlement_resolver=lambda *_: pytest.fail("A stored claim requested new entitlement"))
    try:
        result = asyncio.run(invoke(replacement, owner, conversation, message, "premium", streaming=True))
        assert result["state"] == "interrupted" and result["reply_mode"] == "free"
        assert not calls["premium"] and not calls["free"]
        with sessions() as db:
            assert list(db.scalars(select(ProviderQuotaWindow.requests))) == [1, 1, 1]
    finally:
        sessions.kw["bind"].dispose()


def test_colocated_free_premium_and_worker_compete_for_one_postgres_slot(pg_container):
    from test_chat_provider_pool import staging
    from services.coworker.errors import CoworkerError
    from services.coworker.provider_capacity import acquire_free_chat_lease, acquire_provider_lease

    settings, free, paid = staging(pg_container)
    sessions = pg_container.repository.sessions
    barrier = Barrier(6)

    def contend(kind):
        barrier.wait()
        try:
            with sessions.begin() as db:
                args = dict(resource_id=str(uuid4()), sequence=1, reserved_tokens=500)
                if kind == "free":
                    acquire_free_chat_lease(db, settings, owner_id=free, **args)
                else:
                    acquire_provider_lease(db, settings, owner_id=paid, kind=kind, **args)
            return "admitted"
        except CoworkerError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=6) as pool:
        winners = list(pool.map(contend, ["free", "chat", "draft"] * 2))
    assert winners.count("admitted") == 1
    assert set(winners) <= {"admitted", "provider_capacity_busy", "free_chat_capacity_busy"}
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 1
