from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, func, select, text

from .errors import CoworkerError
from .models import ProviderDailyUsage, ProviderLease, ProviderQuotaWindow, ProviderRouteHealth, utcnow


# One transaction-wide lock serializes capacity admission across all worker replicas.
# PostgreSQL advisory locks are scoped to this database connection/transaction and
# require no external Redis/control-plane dependency.
PROVIDER_ADMISSION_LOCK = 674231989144703


def lease_key(kind: str, resource_id: str, sequence: int) -> str:
    if kind not in {"draft", "planner", "chat", "fly_patch"}:
        raise ValueError("Unsupported provider lease kind.")
    if not resource_id or sequence < 1:
        raise ValueError("Provider lease resource and sequence are required.")
    return f"{kind}:{resource_id}:{sequence}"


def _serialize(db) -> None:
    if db.bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": PROVIDER_ADMISSION_LOCK},
        )


def _cleanup_expired(db, now) -> int:
    result = db.execute(delete(ProviderLease).where(ProviderLease.expires_at <= now))
    return int(result.rowcount or 0)


def acquire_provider_lease(
    db,
    settings,
    *,
    owner_id: str,
    kind: str,
    resource_id: str,
    sequence: int,
    reserved_tokens: int,
) -> str:
    if not isinstance(reserved_tokens, int) or isinstance(reserved_tokens, bool) or reserved_tokens < 1:
        raise CoworkerError("provider_reservation", "The provider reservation is invalid.", 500)

    key = lease_key(kind, resource_id, sequence)
    _serialize(db)
    now = utcnow()  # The advisory-lock wait may cross a quota or expiry boundary.
    _cleanup_expired(db, now)

    existing = db.scalar(
        select(ProviderLease).where(ProviderLease.lease_key == key)
    )
    if existing is not None:
        if existing.owner_id != owner_id or existing.reserved_tokens != reserved_tokens or existing.route_lane != "legacy_paid":
            raise CoworkerError("provider_reservation", "The provider reservation could not be recovered.", 409)
        return existing.id

    decision = None
    if getattr(settings, "access_policy_enabled", False):
        from .access_policy import require_paid_access
        decision = require_paid_access(db, settings, owner_id)

    active_calls = int(db.scalar(select(func.count()).select_from(ProviderLease)) or 0)
    owner_calls = int(db.scalar(
        select(func.count()).select_from(ProviderLease).where(ProviderLease.owner_id == owner_id, ProviderLease.route_lane == "legacy_paid")
    ) or 0)
    reserved = int(db.scalar(select(func.coalesce(func.sum(ProviderLease.reserved_tokens), 0)).where(ProviderLease.route_lane == "legacy_paid")) or 0)
    owner_reserved = int(db.scalar(
        select(func.coalesce(func.sum(ProviderLease.reserved_tokens), 0)).where(
            ProviderLease.owner_id == owner_id, ProviderLease.route_lane == "legacy_paid"
        )
    ) or 0)

    day = now.date().isoformat()
    daily = db.get(ProviderDailyUsage, day)
    if daily is None:
        daily = ProviderDailyUsage(day=day, allocated_tokens=0)
        db.add(daily)
        db.flush()
    if daily.allocated_tokens + reserved_tokens > settings.provider_daily_token_budget:
        raise CoworkerError(
            "provider_daily_budget",
            "The shared model budget for today has been reached. Try again later.",
            429,
        )

    if (
        active_calls >= settings.provider_max_concurrent_calls
        or reserved + reserved_tokens > settings.provider_max_reserved_tokens
    ):
        raise CoworkerError(
            "provider_capacity_busy",
            "Model capacity is temporarily busy. This work will retry shortly.",
            429,
        )
    if (
        owner_calls >= settings.provider_max_concurrent_per_workspace
        or owner_reserved + reserved_tokens > settings.provider_max_reserved_tokens_per_workspace
    ):
        raise CoworkerError(
            "workspace_provider_busy",
            "This workspace already has model work in progress. It will retry shortly.",
            429,
        )

    lease = ProviderLease(
        id=str(uuid4()),
        lease_key=key,
        owner_id=owner_id,
        kind=kind,
        resource_id=resource_id,
        sequence=sequence,
        reserved_tokens=reserved_tokens,
        expires_at=now + timedelta(seconds=settings.provider_lease_seconds),
    )
    if decision is not None and not decision.is_fresh():
        raise CoworkerError("entitlement_unavailable", "Account access could not be verified. Try again shortly.", 503)
    db.add(lease)
    daily.allocated_tokens += reserved_tokens
    db.flush()
    if decision is not None and not decision.is_fresh():
        raise CoworkerError("entitlement_unavailable", "Account access could not be verified. Try again shortly.", 503)
    return lease.id


def settle_provider_lease(
    db,
    *,
    kind: str,
    resource_id: str,
    sequence: int,
    actual_tokens: int | None,
) -> int | None:
    """Return the shared ledger adjustment only for a settled paid lease."""
    key = lease_key(kind, resource_id, sequence)
    _serialize(db)
    lease = db.scalar(
        select(ProviderLease).where(ProviderLease.lease_key == key)
    )
    if lease is None:
        return
    charged = (
        actual_tokens
        if isinstance(actual_tokens, int)
        and not isinstance(actual_tokens, bool)
        and actual_tokens >= 0
        else lease.reserved_tokens
    )
    if lease.route_lane == "groq_free":
        for receipt in lease.quota_windows:
            start = datetime.fromisoformat(receipt["window_start"])
            row = db.get(ProviderQuotaWindow, ("groq_free", receipt["scope"], receipt["window_seconds"], start))
            if row is not None:
                row.allocated_tokens = max(0, row.allocated_tokens + charged - lease.reserved_tokens)
        db.delete(lease)
        return
    created_at = lease.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    day = created_at.astimezone(timezone.utc).date().isoformat()
    daily = db.get(ProviderDailyUsage, day)
    if daily is None:
        daily = ProviderDailyUsage(day=day, allocated_tokens=lease.reserved_tokens)
        db.add(daily)
        db.flush()
    adjustment = charged - lease.reserved_tokens
    daily.allocated_tokens += adjustment
    db.delete(lease)
    return adjustment


def release_provider_lease(db, *, kind: str, resource_id: str, sequence: int) -> None:
    settle_provider_lease(
        db,
        kind=kind,
        resource_id=resource_id,
        sequence=sequence,
        actual_tokens=None,
    )


def provider_capacity_snapshot(db) -> dict:
    """Observe capacity in a single read-only statement, without reaping leases."""
    now = utcnow()
    active = ProviderLease.expires_at > now
    daily = select(ProviderDailyUsage.allocated_tokens).where(
        ProviderDailyUsage.day == now.date().isoformat(),
    ).scalar_subquery()
    statement = select(
        func.count(ProviderLease.id).filter(active),
        func.coalesce(func.sum(ProviderLease.reserved_tokens).filter(active), 0),
        func.min(ProviderLease.created_at).filter(active),
        func.count(ProviderLease.id).filter(ProviderLease.expires_at <= now),
        func.coalesce(daily, 0),
    ).select_from(ProviderLease)
    # Monitoring must not flush pending changes, acquire admission locks or
    # discard expired receipts that may still receive a provider settlement.
    with db.no_autoflush:
        active_calls, reserved, oldest, expired, allocated = db.execute(statement).one()
    oldest_age_seconds = 0
    if oldest is not None:
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=now.tzinfo)
        oldest_age_seconds = max(0, int((now - oldest).total_seconds()))
    return {
        "active_calls": int(active_calls),
        "reserved_tokens": int(reserved),
        "oldest_lease_age_seconds": oldest_age_seconds,
        "expired_leases_reaped": 0,
        "expired_leases_observed": int(expired),
        "daily_allocated_tokens": int(allocated),
    }


# Keep the original quota/lease key across upgrades. Adding a provider must
# never multiply a user's allowance. Only circuit health is per provider.
FREE_CHAT_LANE = "groq_free"


def _healthy_chat_providers(db, providers: tuple[str, ...], mode: str, now: datetime,
                            *, prefer_stable: bool = False) -> list[str]:
    # Auto can avoid newly recovered routes while an unaffected peer is available.
    # Use the shared cooldown clock so API restarts and replicas agree.
    since = now - timedelta(hours=1) if prefer_stable else now
    lanes = {name: f"{name}_{mode}" for name in providers}
    recent = dict(db.execute(select(
        ProviderRouteHealth.route_lane, ProviderRouteHealth.cooldown_until > now,
    ).where(
        ProviderRouteHealth.route_lane.in_(list(lanes.values())),
        ProviderRouteHealth.cooldown_until > since,
    )).all())
    stable = [name for name, lane in lanes.items() if lane not in recent]
    return stable or [name for name, lane in lanes.items() if not recent.get(lane)]


def free_chat_status(db, settings, owner: str, providers: tuple[str, ...]) -> dict:
    """Read-only hint. Admission still enforces all shared request and token windows."""
    now = utcnow()
    day = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    limit = min(settings.free_chat_account_rpd, settings.free_chat_rpd)
    remaining = limit
    for scope, cap in ((owner, settings.free_chat_account_rpd), ("organization", settings.free_chat_rpd)):
        window = db.get(ProviderQuotaWindow, (FREE_CHAT_LANE, scope, 86400, day))
        if window:
            remaining = min(remaining, cap - window.requests)
            if window.allocated_tokens >= settings.free_chat_tpd:
                remaining = 0
    return {
        "models": _healthy_chat_providers(db, providers, "free", now),
        "daily_limit": limit,
        "daily_remaining": max(0, remaining),
        "reset_at": (day + timedelta(days=1)).isoformat(),
    }


def select_chat_provider(db, providers: tuple[str, ...], mode: str, *, rotate_free: bool = False) -> str:
    """Choose before dispatch, under the same lock as the subsequent lease."""
    _serialize(db)
    now = utcnow()
    healthy = _healthy_chat_providers(db, providers, mode, now,
                                      prefer_stable=rotate_free and mode == "free" and len(providers) > 1)
    if not healthy:
        raise CoworkerError(f"{mode}_chat_cooldown", "Chat is recovering. Try again shortly.", 503)
    if rotate_free and mode == "free" and len(healthy) > 1:
        # Use the shared admission count, so replicas rotate without a separate
        # cursor and a rejected or replayed message cannot advance the pool.
        start = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        day = db.get(ProviderQuotaWindow, (FREE_CHAT_LANE, "organization", 86400, start))
        return healthy[(day.requests if day else 0) % len(healthy)]
    return healthy[0]


def _pending_work(db, now) -> bool:
    from .models import AgentRun, Task
    return any(db.scalar(select(model.id).where(
        model.state.in_(("queued", "running")), model.cancel_requested.is_(False),
        model.deadline_at > now,
    ).limit(1)) is not None for model in (Task, AgentRun))


def acquire_free_chat_lease(db, settings, *, owner_id: str, resource_id: str,
                            sequence: int, reserved_tokens: int, health_lane: str = FREE_CHAT_LANE) -> str:
    """Serialize one free claim with the existing global admission lock.

    Use one UTC calendar day for daily allowances. Two adjacent minute buckets
    still guard against bursts straddling a boundary, including midnight.
    Unknown outcomes keep reservations. Paid allocation is never touched.
    """
    if not settings.free_chat_configured():
        raise CoworkerError("free_chat_unavailable", "Free Chat is temporarily unavailable.", 503)
    if isinstance(reserved_tokens, bool) or not isinstance(reserved_tokens, int) or reserved_tokens < 1:
        raise CoworkerError("provider_reservation", "The provider reservation is invalid.", 500)
    key = lease_key("chat", resource_id, sequence)
    _serialize(db)
    now = utcnow()  # Use admission time, not the start of an advisory-lock wait.
    _cleanup_expired(db, now)
    existing = db.scalar(select(ProviderLease).where(ProviderLease.lease_key == key))
    if existing is not None:
        if existing.owner_id != owner_id or existing.reserved_tokens != reserved_tokens or existing.route_lane != FREE_CHAT_LANE:
            raise CoworkerError("provider_reservation", "The provider reservation could not be recovered.", 409)
        return existing.id
    health = db.get(ProviderRouteHealth, health_lane)
    if health is not None:
        until = health.cooldown_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if now < until:
            raise CoworkerError("free_chat_cooldown", "Free Chat is recovering. Try again shortly.", 503)
    active = int(db.scalar(select(func.count()).select_from(ProviderLease)) or 0)
    if settings.shared_staging_slot() and _pending_work(db, now):
        raise CoworkerError("free_chat_capacity_busy", "Free Chat is busy. Try again shortly.", 429)
    free = int(db.scalar(select(func.count()).select_from(ProviderLease).where(ProviderLease.route_lane == FREE_CHAT_LANE)) or 0)
    owner = int(db.scalar(select(func.count()).select_from(ProviderLease).where(
        ProviderLease.route_lane == FREE_CHAT_LANE, ProviderLease.owner_id == owner_id)) or 0)
    if (active >= settings.provider_max_concurrent_calls
        or free >= min(settings.free_chat_max_concurrent_calls,
                       settings.provider_max_concurrent_calls - settings.free_chat_paid_reserved_calls)):
        raise CoworkerError("free_chat_capacity_busy", "Free Chat is busy. Try again shortly.", 429)
    if owner >= settings.free_chat_max_concurrent_per_account:
        raise CoworkerError("free_chat_account_busy", "You already have a Free Chat reply in progress.", 429)

    windows = [
        ("organization", 60, settings.free_chat_rpm, settings.free_chat_tpm),
        ("organization", 86400, settings.free_chat_rpd, settings.free_chat_tpd),
        (owner_id, 86400, settings.free_chat_account_rpd, settings.free_chat_tpd),
    ]
    receipts = []
    rows = []
    for scope, seconds, max_requests, max_tokens in windows:
        start = datetime.fromtimestamp(int(now.timestamp()) // seconds * seconds, tz=timezone.utc)
        row = db.get(ProviderQuotaWindow, (FREE_CHAT_LANE, scope, seconds, start))
        requests, tokens = (row.requests, row.allocated_tokens) if row else (0, 0)
        if seconds == 60:
            previous = db.get(ProviderQuotaWindow, (FREE_CHAT_LANE, scope, seconds, start - timedelta(minutes=1)))
            if previous:
                requests += previous.requests
                tokens += previous.allocated_tokens
        if requests + 1 > max_requests or tokens + reserved_tokens > max_tokens:
            message = ("Free Chat is rate limited. Try again in up to two minutes." if seconds == 60 else
                       "The Free Chat daily allowance has been reached. It resets at 00:00 UTC.")
            raise CoworkerError("free_chat_quota", message, 429)
        if row is None:
            row = ProviderQuotaWindow(route_lane=FREE_CHAT_LANE, scope=scope, window_seconds=seconds,
                                      window_start=start, requests=0, allocated_tokens=0)
            db.add(row)
        rows.append(row)
        receipts.append({"scope": scope, "window_seconds": seconds, "window_start": start.isoformat()})
    for row in rows:
        row.requests += 1
        row.allocated_tokens += reserved_tokens
    lease = ProviderLease(id=str(uuid4()), lease_key=key, owner_id=owner_id, kind="chat",
                          resource_id=resource_id, sequence=sequence, reserved_tokens=reserved_tokens,
                          route_lane=FREE_CHAT_LANE, quota_windows=receipts,
                          expires_at=now + timedelta(seconds=settings.provider_lease_seconds))
    db.add(lease)
    db.flush()
    return lease.id


def record_free_route_failure(db, settings, *, retry_after_seconds: int | None = None,
                              health_lane: str = FREE_CHAT_LANE) -> None:
    """A shared, bounded circuit cooldown; never retry the dispatched claim."""
    _serialize(db)
    seconds = settings.free_chat_cooldown_seconds
    if isinstance(retry_after_seconds, int) and not isinstance(retry_after_seconds, bool):
        seconds = max(seconds, min(retry_after_seconds, 300))
    seconds = max(1, min(seconds, 300))
    until = utcnow() + timedelta(seconds=seconds)
    health = db.get(ProviderRouteHealth, health_lane)
    if health is None:
        db.add(ProviderRouteHealth(route_lane=health_lane, cooldown_until=until))
    else:
        existing = health.cooldown_until
        if existing.tzinfo is None:
            existing = existing.replace(tzinfo=timezone.utc)
        health.cooldown_until = max(existing, until)
