from dataclasses import replace
from datetime import timedelta

import pytest
pytest.importorskip("sqlalchemy")
pytest.importorskip("temporalio")
from sqlalchemy import select
from test_coworker import account, container
from services.coworker.access_policy import publish_entitlement
from services.coworker.models import Account, AccountEntitlement, ProviderQuotaWindow, utcnow


def test_erasure_removes_plan_receipt_and_owner_quota_but_retains_anonymous_totals(container):
    owner = account(container)
    settings = replace(container.settings, access_policy_enabled=True,
                       entitlement_source="fixture", entitlement_source_version="v1")
    now = utcnow()
    with container.repository.sessions.begin() as db:
        publish_entitlement(db, settings, owner=owner, tier="FREE", source="fixture", source_version="v1",
            revision="free-receipt", sequence=1, observed_at=now, expires_at=now+timedelta(seconds=60))
        for scope in (owner, "organization"):
            db.add(ProviderQuotaWindow(route_lane="groq_free", scope=scope, window_seconds=86400,
                                      window_start=now, requests=1, allocated_tokens=100))
    result = container.retention.erase_account(owner)
    assert result["database_erased"] is True
    with container.repository.sessions() as db:
        assert db.get(Account, owner) is None
        assert db.get(AccountEntitlement, owner) is None
        assert list(db.scalars(select(ProviderQuotaWindow.scope))) == ["organization"]
