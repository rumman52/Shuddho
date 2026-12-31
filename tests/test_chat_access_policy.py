from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
pytest.importorskip("sqlalchemy")
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from services.coworker.access_policy import (access_projection, publish_entitlement, require_chat_access,
    require_work_access, resolve_entitlement)
from services.coworker.config import Settings
from services.coworker.errors import CoworkerError
from services.coworker.models import (Account, AccountEntitlement, AuditEvent, Base,
    ProviderDailyUsage, ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, utcnow)
from services.coworker.provider_capacity import (acquire_free_chat_lease, acquire_provider_lease,
    record_free_route_failure, release_provider_lease, settle_provider_lease)


@pytest.fixture
def foundation():
    engine = create_engine("sqlite://")
    models = (Account, AccountEntitlement, AuditEvent, ProviderDailyUsage, ProviderLease,
              ProviderQuotaWindow, ProviderRouteHealth)
    Base.metadata.create_all(engine, tables=[m.__table__ for m in models])
    sessions = sessionmaker(engine, expire_on_commit=False)
    settings = Settings(database_url="sqlite://", auth_issuer="fixture", access_policy_enabled=True,
        chat_tier_routing_enabled=True, conversations_enabled=True, conversation_replies_enabled=True,
        entitlement_source="fixture-authority", entitlement_source_version="v1",
        free_chat_admission_enabled=True, groq_api_key="fixture-key",
        groq_free_account_verified=True, free_chat_rpm=10, free_chat_rpd=100,
        free_chat_tpm=8000, free_chat_tpd=200000, deepseek_api_key="fixture-paid-key")
    with sessions.begin() as db:
        for owner in ("free", "paid", "unknown", "second", "third"):
            db.add(Account(id=owner, issuer="fixture", subject=owner))
    yield sessions, settings
    engine.dispose()


def receipt(db, settings, owner, tier, sequence=1, **kw):
    now = utcnow()
    publish_entitlement(db, settings, owner=owner, tier=tier, source=settings.entitlement_source,
        source_version=settings.entitlement_source_version, revision=f"r{sequence}", sequence=sequence,
        observed_at=kw.get("observed_at", now), expires_at=kw.get("expires_at", now + timedelta(seconds=120)))


@pytest.mark.parametrize("tier,mode,expected", [
    ("FREE", None, "free"), ("FREE", "free", "free"), ("FREE", "premium", 403),
    ("PAID", None, "premium"), ("PAID", "free", "free"), ("PAID", "premium", "premium"),
    ("UNKNOWN", None, 503), ("UNKNOWN", "free", 503), ("UNKNOWN", "premium", 503),
])
def test_authoritative_matrix(foundation, tier, mode, expected):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "free", tier)
    with sessions() as db:
        decision = resolve_entitlement(db, settings, "free")
        if isinstance(expected, int):
            with pytest.raises(CoworkerError) as err:
                require_chat_access(decision, mode)
            assert err.value.status_code == expected
        else:
            assert require_chat_access(decision, mode) == expected


def test_absence_staleness_source_mismatch_never_infers_free(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        assert resolve_entitlement(db, settings, "unknown").tier == "UNKNOWN"
        receipt(db, settings, "paid", "PAID")
    with sessions() as db:
        assert resolve_entitlement(db, replace(settings, entitlement_source="wrong"), "paid").tier == "UNKNOWN"
        assert resolve_entitlement(db, settings, "paid", now=utcnow()+timedelta(minutes=10)).tier == "UNKNOWN"
        with pytest.raises(CoworkerError, match="could not be verified"):
            require_work_access(db, settings, "unknown")


def test_ordered_projection_cannot_resurrect_paid_grant(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
        receipt(db, settings, "paid", "FREE", sequence=2)
        with pytest.raises(ValueError, match="stale or conflicting"):
            receipt(db, settings, "paid", "PAID", sequence=1)
        with pytest.raises(CoworkerError) as err:
            require_work_access(db, settings, "paid")
        assert err.value.code == "paid_access_required"


def test_flag_off_never_resolves_entitlements():
    from types import SimpleNamespace

    class NoDatabase:
        def get(self, *args, **kwargs):
            pytest.fail("Legacy path read subscription data")
    settings = Settings(database_url="sqlite://", auth_issuer="fixture")
    for legacy in (settings, SimpleNamespace(agent_memory_enabled=True)):
        decision = require_work_access(NoDatabase(), legacy, "owner")
        assert decision.tier == "UNKNOWN" and decision.source == "legacy-disabled"
        assert not decision.is_fresh()
    assert access_projection(NoDatabase(), settings, "owner")["enabled"] is False


def test_projection_contains_only_safe_capabilities(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
        receipt(db, settings, "free", "FREE")
    with sessions() as db:
        paid = access_projection(db, settings, "paid")
        free = access_projection(db, settings, "free")
        assert paid["allowed_reply_modes"] == ["free", "premium"]
        assert free["allowed_reply_modes"] == ["free"]
        assert paid["can_start_work"] and not free["can_start_work"]
        assert set(paid) == {"enabled", "status", "tier", "allowed_reply_modes", "default_reply_mode", "can_start_work"}


def admit(db, settings, owner="free", resource=None, tokens=100):
    return acquire_free_chat_lease(db, settings, owner_id=owner, resource_id=resource or str(uuid4()), sequence=1, reserved_tokens=tokens)


def test_free_saturation_preserves_paid_budget_and_slots(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
        admit(db, settings, "free")
        admit(db, settings, "second")
    with sessions.begin() as db:
        with pytest.raises(CoworkerError) as err:
            admit(db, settings, "third")
        assert err.value.code == "free_chat_capacity_busy"
    with sessions.begin() as db:
        assert db.get(ProviderDailyUsage, utcnow().date().isoformat()) is None
        for i in range(6):
            acquire_provider_lease(db, replace(settings, provider_max_concurrent_per_workspace=8),
                owner_id="paid", kind="draft", resource_id=f"paid-{i}", sequence=1, reserved_tokens=200)
        assert db.get(ProviderDailyUsage, utcnow().date().isoformat()).allocated_tokens == 1200
    with sessions.begin() as db:
        with pytest.raises(CoworkerError) as err:
            acquire_provider_lease(db, replace(settings, provider_max_concurrent_per_workspace=8),
                owner_id="paid", kind="draft", resource_id="paid-extra", sequence=1, reserved_tokens=200)
        assert err.value.code == "provider_capacity_busy"


def test_free_unknown_usage_conservative_and_known_usage_settled_separately(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        admit(db, settings, resource="unknown-call", tokens=1000)
        release_provider_lease(db, kind="chat", resource_id="unknown-call", sequence=1)
        admit(db, settings, resource="known-call", tokens=1000)
        settle_provider_lease(db, kind="chat", resource_id="known-call", sequence=1, actual_tokens=120)
    with sessions() as db:
        assert list(db.scalars(select(ProviderLease))) == []
        windows = list(db.scalars(select(ProviderQuotaWindow)))
        assert len(windows) == 3 and all(row.allocated_tokens == 1120 for row in windows)
        assert all(row.requests == 2 for row in windows)
        assert list(db.scalars(select(ProviderDailyUsage))) == []


def test_request_quota_survives_new_sessions_and_does_not_fallback(foundation):
    sessions, settings = foundation
    settings = replace(settings, free_chat_rpm=1)
    with sessions.begin() as db:
        admit(db, settings, resource="first")
        release_provider_lease(db, kind="chat", resource_id="first", sequence=1)
    with sessions.begin() as db:
        with pytest.raises(CoworkerError) as err:
            admit(db, settings, "second")
        assert err.value.code == "free_chat_quota"
        assert list(db.scalars(select(ProviderLease))) == []
        assert list(db.scalars(select(ProviderDailyUsage))) == []


def test_same_logical_lease_cannot_move_to_paid(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        first = admit(db, settings, resource="same")
        assert admit(db, settings, resource="same") == first
        with pytest.raises(CoworkerError):
            acquire_provider_lease(db, settings, owner_id="free", kind="chat", resource_id="same", sequence=1, reserved_tokens=100)
        assert db.query(ProviderLease).count() == 1


def test_shared_cooldown_does_not_block_paid(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
        record_free_route_failure(db, settings, retry_after_seconds=999999)
    with sessions.begin() as db:
        with pytest.raises(CoworkerError) as err:
            admit(db, settings)
        assert err.value.code == "free_chat_cooldown"
        acquire_provider_lease(db, settings, owner_id="paid", kind="draft", resource_id="p", sequence=1, reserved_tokens=10)


@pytest.mark.parametrize("limit,second_owner", [
    ("free_chat_account_rpd", "free"), ("free_chat_rpd", "second"), ("free_chat_tpd", "second"),
])
def test_free_daily_limits_reset_at_utc_midnight_only(foundation, monkeypatch, limit, second_owner):
    from services.coworker import provider_capacity as capacity

    sessions, settings = foundation
    settings = replace(settings, **{limit: 150 if limit == "free_chat_tpd" else 1})
    now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(capacity, "utcnow", lambda: now)
    for name in ("yesterday", "today"):
        with sessions.begin() as db:
            admit(db, settings, resource=name)
            release_provider_lease(db, kind="chat", resource_id=name, sequence=1)
        with pytest.raises(CoworkerError, match="00:00 UTC") as exc, sessions.begin() as db:
            admit(db, settings, owner=second_owner)
        assert exc.value.code == "free_chat_quota"
        now += timedelta(seconds=1)
    with sessions() as db:
        days = list(db.scalars(select(ProviderQuotaWindow).where(ProviderQuotaWindow.window_seconds == 86400)))
        assert len(days) == 4 and all((day.requests, day.allocated_tokens) == (1, 100) for day in days)


def test_free_midnight_keeps_minute_guard(foundation, monkeypatch):
    from services.coworker import provider_capacity as capacity

    sessions, settings = foundation
    settings = replace(settings, free_chat_rpm=1)
    now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(capacity, "utcnow", lambda: now)
    with sessions.begin() as db:
        admit(db, settings, resource="before")
        release_provider_lease(db, kind="chat", resource_id="before", sequence=1)
    now += timedelta(seconds=1)
    with pytest.raises(CoworkerError, match="minute"), sessions.begin() as db:
        admit(db, settings, owner="second")
    now += timedelta(minutes=1)
    with sessions.begin() as db:
        admit(db, settings, owner="second")


def test_free_admission_uses_time_after_provider_lock_wait(foundation, monkeypatch):
    from services.coworker import provider_capacity as capacity

    sessions, settings = foundation
    before = datetime(2026, 12, 25, 23, 59, 59, tzinfo=timezone.utc)
    after = before + timedelta(seconds=2)
    clock = {"now": before}
    monkeypatch.setattr(capacity, "utcnow", lambda: clock["now"])
    monkeypatch.setattr(capacity, "_serialize", lambda _db: clock.update(now=after))
    with sessions.begin() as db:
        db.add(ProviderRouteHealth(route_lane="groq_free", cooldown_until=before + timedelta(seconds=1)))
        db.add(ProviderLease(id="expired-during-wait", lease_key="chat:old:1", owner_id="free",
            kind="chat", resource_id="old", sequence=1, reserved_tokens=100, route_lane="groq_free",
            created_at=before, expires_at=before + timedelta(seconds=1)))
    with sessions.begin() as db:
        lease_id = admit(db, settings, resource="after-wait")
    with sessions() as db:
        lease = db.get(ProviderLease, lease_id)
        assert lease.expires_at.replace(tzinfo=timezone.utc) == after + timedelta(seconds=settings.provider_lease_seconds)
        assert db.get(ProviderLease, "expired-during-wait") is None
        windows = list(db.scalars(select(ProviderQuotaWindow)))
        midnight = after.replace(hour=0, minute=0, second=0, microsecond=0)
        assert len(windows) == 3
        assert all(row.window_start.replace(tzinfo=timezone.utc) == midnight for row in windows)
        assert all(datetime.fromisoformat(row["window_start"]) == midnight for row in lease.quota_windows)
        assert list(db.scalars(select(ProviderDailyUsage))) == []


def test_paid_admission_uses_time_after_provider_lock_wait(foundation, monkeypatch):
    from services.coworker import provider_capacity as capacity

    sessions, settings = foundation
    before = datetime(2026, 12, 25, 23, 59, 59, tzinfo=timezone.utc)
    after = before + timedelta(seconds=2)
    clock = {"now": before}
    monkeypatch.setattr(capacity, "utcnow", lambda: clock["now"])
    monkeypatch.setattr(capacity, "_serialize", lambda _db: clock.update(now=after))
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
        lease_id = acquire_provider_lease(db, settings, owner_id="paid", kind="draft",
            resource_id="after-wait", sequence=1, reserved_tokens=200)
    with sessions() as db:
        lease = db.get(ProviderLease, lease_id)
        assert lease.expires_at.replace(tzinfo=timezone.utc) == after + timedelta(seconds=settings.provider_lease_seconds)
        assert db.get(ProviderDailyUsage, before.date().isoformat()) is None
        assert db.get(ProviderDailyUsage, after.date().isoformat()).allocated_tokens == 200


@pytest.mark.parametrize("change", [{"groq_api_key": ""}, {"free_chat_rpm": 0},
    {"free_chat_paid_reserved_calls": 8}, {"access_policy_enabled": False}, {"groq_model": "unapproved"}])
def test_invalid_free_configuration_closes_only_free(foundation, change):
    _, settings = foundation
    settings = replace(settings, **change)
    assert not settings.free_chat_configured()
    assert settings.chat_provider_configured


def test_free_only_readiness_does_not_require_a_paid_provider(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "free", "FREE")
    with sessions() as db:
        free_only = replace(settings, deepseek_api_key="")
        assert access_projection(db, free_only, "free")["allowed_reply_modes"] == ["free"]
        disabled = replace(free_only, conversations_enabled=False)
        assert access_projection(db, disabled, "free")["allowed_reply_modes"] == []


def test_gemma_rollback_is_not_advertised_as_routed_premium(foundation):
    sessions, settings = foundation
    with sessions.begin() as db:
        receipt(db, settings, "paid", "PAID")
    with sessions() as db:
        gemma = replace(settings, chat_provider="gemma", gemma_api_key="fixture")
        assert access_projection(db, gemma, "paid")["allowed_reply_modes"] == ["free"]
        assert access_projection(db, replace(gemma, chat_tier_routing_enabled=False), "paid")["allowed_reply_modes"] == ["premium"]
