"""Durable admission must run against the CI PostgreSQL service, never SQLite."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
pytest.importorskip("sqlalchemy")
from sqlalchemy import delete, func, select
from services.coworker.access_policy import publish_entitlement
from services.coworker.config import Settings
from services.coworker.database import session_factory
from services.coworker.errors import CoworkerError
from services.coworker.migrate import upgrade
from services.coworker.models import Account, ProviderDailyUsage, ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, utcnow
from services.coworker.provider_capacity import acquire_free_chat_lease, acquire_provider_lease, release_provider_lease

pytestmark = [pytest.mark.coworker_integration,
    pytest.mark.skipif(not os.getenv("SHUDDHO_TEST_POSTGRES_URL"), reason="Dedicated PostgreSQL test database required")]


@pytest.fixture
def capacity():
    url = os.environ["SHUDDHO_TEST_POSTGRES_URL"]
    upgrade(url)
    sessions = session_factory(url)
    settings = Settings(database_url=url, auth_issuer="fixture", access_policy_enabled=True,
        chat_tier_routing_enabled=True, entitlement_source="fixture", entitlement_source_version="v1",
        free_chat_admission_enabled=True, groq_api_key="fixture", groq_free_account_verified=True,
        free_chat_rpm=10, free_chat_rpd=100, free_chat_tpm=8000, free_chat_tpd=200000,
        provider_max_concurrent_per_workspace=8)
    owners = [str(uuid4()) for _ in range(12)]
    with sessions.begin() as db:
        for table in (ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, ProviderDailyUsage):
            db.execute(delete(table))
        db.add_all([Account(id=owner, issuer="fixture", subject=owner) for owner in owners])
        db.flush()
        now = utcnow()
        publish_entitlement(db, settings, owner=owners[10], tier="PAID", source="fixture", source_version="v1",
            revision="paid-fixture", sequence=1, observed_at=now, expires_at=now+timedelta(seconds=300))
    yield sessions, settings, owners
    sessions.kw["bind"].dispose()


def test_replicas_cannot_oversubscribe_free_slots_or_steal_paid_floor(capacity):
    sessions, settings, owners = capacity
    barrier = Barrier(8)
    def free(index):
        barrier.wait()
        try:
            with sessions.begin() as db:
                return acquire_free_chat_lease(db, settings, owner_id=owners[index],
                    resource_id=str(uuid4()), sequence=1, reserved_tokens=100)
        except CoworkerError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(free, range(8)))
    assert results.count("free_chat_capacity_busy") == 6
    with sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 2
        assert db.scalar(select(func.count()).select_from(ProviderDailyUsage)) == 0
        for index in range(6):
            acquire_provider_lease(db, settings, owner_id=owners[10], kind="planner",
                resource_id=str(uuid4()), sequence=1, reserved_tokens=1000)
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 8
        assert db.scalar(select(ProviderDailyUsage.allocated_tokens)) == 6000


def test_global_request_quota_is_durable_across_new_pools(capacity):
    sessions, settings, owners = capacity
    settings = replace(settings, free_chat_rpm=1)
    resource = str(uuid4())
    with sessions.begin() as db:
        acquire_free_chat_lease(db, settings, owner_id=owners[0], resource_id=resource, sequence=1, reserved_tokens=100)
        release_provider_lease(db, kind="chat", resource_id=resource, sequence=1)
    replica = session_factory(settings.database_url)
    try:
        with replica.begin() as db:
            with pytest.raises(CoworkerError) as err:
                acquire_free_chat_lease(db, settings, owner_id=owners[1], resource_id=str(uuid4()), sequence=1, reserved_tokens=100)
            assert err.value.code == "free_chat_quota"
            assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0
    finally:
        replica.kw["bind"].dispose()


def test_same_logical_lease_has_one_reservation_across_replicas(capacity):
    sessions, settings, owners = capacity
    barrier = Barrier(6)
    resource = str(uuid4())
    def claim(_):
        barrier.wait()
        with sessions.begin() as db:
            return acquire_free_chat_lease(db, settings, owner_id=owners[0], resource_id=resource, sequence=1, reserved_tokens=100)
    with ThreadPoolExecutor(max_workers=6) as pool:
        leases = list(pool.map(claim, range(6)))
    assert len(set(leases)) == 1
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 1
        assert list(db.scalars(select(ProviderQuotaWindow.requests))) == [1, 1, 1]
