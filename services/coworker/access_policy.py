"""Fresh server-authoritative access decisions; no browser or billing I/O.

The projection writer is deliberately not an HTTP API. An independently reviewed
billing/provisioning integration must normalize business states and publish an
ordered receipt. Only explicitly configured staging cohorts can operate without
a receipt. The free-only staging policy cannot issue paid decisions.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .errors import CoworkerError
from .models import Account, AccountEntitlement, AuditEvent, utcnow

ACCESS_POLICY_VERSION = "rukh-access-v1"
Tier = Literal["FREE", "PAID", "UNKNOWN"]


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(frozen=True)
class EntitlementDecision:
    account_id: str
    tier: Tier
    source: str = "unconfigured"
    policy_version: str = ACCESS_POLICY_VERSION
    revision: str = "unknown"
    observed_at: datetime | None = None
    expires_at: datetime | None = None

    def is_fresh(self, now: datetime | None = None) -> bool:
        now = _aware(now or utcnow())
        return bool(
            self.tier in {"FREE", "PAID"} and self.observed_at and self.expires_at
            and _aware(self.observed_at) <= now < _aware(self.expires_at)
            and self.policy_version == ACCESS_POLICY_VERSION
        )


def resolve_entitlement(db, settings, owner: str, now: datetime | None = None) -> EntitlementDecision:
    """Local authorization only. Test grants cannot override a real projection."""
    now = _aware(now or utcnow())
    unknown = EntitlementDecision(account_id=owner, tier="UNKNOWN")
    if not settings.entitlement_configured():
        return unknown
    try:
        row = db.get(AccountEntitlement, owner, populate_existing=True)
        if settings.entitlement_source in {"staging-cohort", "staging-free"}:
            from .auth import Principal
            if row is not None or owner not in settings.cohort_account_ids:
                return unknown
            account = db.get(Account, owner)
            if (account is None or account.issuer != settings.auth_issuer
                    or Principal(account.issuer, account.subject, 0).account_id != owner):
                return unknown
            # The operator-maintained allowlist is the grant for free-only staging.
            # Keep its revision stable across the preflight and locked recheck.
            tier = "FREE"
            expires = now + timedelta(seconds=settings.entitlement_max_age_seconds)
            binding = f"staging-free:v1:{owner}"
            if settings.entitlement_source == "staging-cohort":
                deadline = settings.staging_plan_deadline()
                if deadline is None or now >= deadline:
                    return unknown
                tier = "PAID" if owner == settings.staging_paid_account_id else "FREE"
                expires = min(deadline, expires)
                binding = f"{owner}:{tier}:{deadline.isoformat()}"
            return EntitlementDecision(
                owner, tier, settings.entitlement_source, ACCESS_POLICY_VERSION,
                sha256(binding.encode()).hexdigest(), now, expires,
            )
    except SQLAlchemyError:
        # The caller aborts admission and its transaction; do not use old values.
        return unknown
    if row is None or (
        row.source != settings.entitlement_source
        or row.source_version != settings.entitlement_source_version
        or row.tier not in {"FREE", "PAID"}
        or not row.revision or row.sequence < 1
    ):
        return unknown
    observed = _aware(row.observed_at)
    expires = min(_aware(row.expires_at), observed + timedelta(seconds=settings.entitlement_max_age_seconds))
    if not observed <= now < expires:
        return unknown
    return EntitlementDecision(owner, row.tier, row.source, ACCESS_POLICY_VERSION, row.revision, observed, expires)


def require_chat_access(decision: EntitlementDecision, mode: str | None = None) -> str:
    if not decision.is_fresh():
        raise CoworkerError("entitlement_unavailable", "Account access could not be verified. Try again shortly.", 503)
    if mode not in {None, "free", "premium"}:
        raise CoworkerError("reply_mode_invalid", "Choose Free Chat or Premium Chat.", 422)
    mode = mode or ("premium" if decision.tier == "PAID" else "free")
    if mode == "premium" and decision.tier != "PAID":
        raise CoworkerError("paid_access_required", "Premium Chat requires paid access.", 403)
    return mode


def require_paid_access(db, settings, owner: str) -> EntitlementDecision:
    if not getattr(settings, "access_policy_enabled", False):
        # No entitlement read on legacy deployments. This is not persisted as an
        # authoritative grant and must never be used by the routed Chat path.
        return EntitlementDecision(owner, "UNKNOWN", source="legacy-disabled")
    decision = resolve_entitlement(db, settings, owner)
    if not decision.is_fresh():
        raise CoworkerError("entitlement_unavailable", "Account access could not be verified. Try again shortly.", 503)
    if decision.tier != "PAID":
        raise CoworkerError("paid_access_required", "New Coworker work requires paid access.", 403)
    return decision


def require_work_access(db, settings, owner: str, *, operation: str = "work") -> EntitlementDecision:
    decision = require_paid_access(db, settings, owner)
    if not work_provider_available(settings):
        raise CoworkerError("work_provider_unavailable", "Paid Work requires a configured DeepSeek provider.", 503)
    return decision


def work_provider_available(settings) -> bool:
    return not getattr(settings, "chat_tier_routing_enabled", False) or (
        settings.chat_provider == "deepseek" and settings.chat_provider_configured
    )


def access_projection(db, settings, owner: str) -> dict:
    enabled = settings.access_policy_enabled or settings.chat_tier_routing_enabled
    if not enabled:
        return {"enabled": False, "status": "known", "tier": "unknown", "allowed_reply_modes": [],
                "default_reply_mode": None, "can_start_work": True}
    decision = resolve_entitlement(db, settings, owner)
    known = decision.is_fresh()
    modes: list[str] = []
    if known and settings.conversations_enabled and settings.conversation_replies_enabled:
        if settings.chat_tier_routing_enabled and settings.free_chat_configured():
            modes.append("free")
        premium = (bool(settings.premium_chat_providers()) if settings.chat_tier_routing_enabled
                   else settings.chat_provider_configured)
        if decision.tier == "PAID" and premium:
            modes.append("premium")
    default = "premium" if decision.tier == "PAID" and "premium" in modes else (modes[0] if modes else None)
    return {"enabled": True, "status": "known" if known else "unknown",
            "tier": decision.tier.lower() if known else "unknown", "allowed_reply_modes": modes,
            "default_reply_mode": default, "can_start_work": known and decision.tier == "PAID" and work_provider_available(settings)}


def publish_entitlement(db, settings, *, owner: str, tier: Tier, source: str,
                        source_version: str, revision: str, sequence: int,
                        observed_at: datetime, expires_at: datetime) -> None:
    """Controlled integration seam, within the caller's transaction.

    Only a trusted server writer may call this. It accepts already-normalized
    states; it does not decide what a trial/refund/cancellation means. Sequence
    numbers must be monotonically increasing for an account. No public route or
    client-editable preference reaches this function.
    """
    now = utcnow()
    observed_at, expires_at = _aware(observed_at), _aware(expires_at)
    if (source in {"staging-cohort", "staging-free"} or not settings.entitlement_configured()
        or source != settings.entitlement_source
        or source_version != settings.entitlement_source_version
        or tier not in {"FREE", "PAID", "UNKNOWN"}
        or not revision or len(revision) > 128
        or isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1
        or not observed_at <= now < expires_at
        or expires_at > observed_at + timedelta(seconds=settings.entitlement_max_age_seconds)):
        raise ValueError("Invalid authoritative entitlement receipt.")
    account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
    if account is None:
        raise ValueError("Entitlement owner does not exist.")
    current = db.get(AccountEntitlement, owner)
    if current is not None and sequence <= current.sequence:
        # Duplicate immutable receipt is harmless. Conflicting/reordered input
        # cannot resurrect an older paid grant or extend its expiry.
        same = sequence == current.sequence and all((
            current.tier == tier, current.source == source, current.source_version == source_version,
            current.revision == revision, _aware(current.observed_at) == observed_at,
            _aware(current.expires_at) == expires_at,
        ))
        if same:
            return
        raise ValueError("Entitlement revision is stale or conflicting.")
    if current is None:
        current = AccountEntitlement(owner_id=owner)
        db.add(current)
    current.tier, current.source, current.source_version = tier, source, source_version
    current.revision, current.sequence = revision, sequence
    current.observed_at, current.expires_at = observed_at, expires_at
    db.add(AuditEvent(id=str(uuid4()), owner_id=owner, resource_id=owner, action="access.entitlement_published"))
