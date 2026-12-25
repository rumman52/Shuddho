"""Private, one-receipt job for an authenticated provisioning system.

Only the trusted upstream job may run this process and supply stdin. It must
authenticate the event and map business state before invoking this adapter.
No HTTP route, user profile field, or automatic grant on registration.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .access_policy import Tier, publish_entitlement
from .auth import Principal
from .config import Settings
from .database import session_factory
from .models import Account

MAX_RECEIPT_BYTES = 8192
Binding = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^\S+$")]


class ProvisioningReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    issuer: str = Field(min_length=1, max_length=512)
    subject: str = Field(min_length=1, max_length=128)
    tier: Tier
    source: Binding
    source_version: Binding
    revision: str = Field(min_length=1, max_length=128, pattern=r"^\S+$")
    sequence: int = Field(ge=1, le=2**63 - 1)
    observed_at: AwareDatetime
    expires_at: AwareDatetime

    @field_validator("observed_at", "expires_at", mode="before")
    @classmethod
    def parse_timestamp(cls, value: object) -> datetime:
        if not isinstance(value, str):
            raise ValueError("Expected ISO timestamp")
        return datetime.fromisoformat(value)


def _unique_keys(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Ambiguous provisioning receipt")
    return values


def ingest_receipt(sessions, settings: Settings, raw: bytes) -> None:
    if not settings.access_policy_enabled or not settings.entitlement_configured():
        raise ValueError("Provisioning is disabled")
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Provisioning receipt is too large")
    receipt = ProvisioningReceipt.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys))
    if receipt.issuer != settings.auth_issuer:
        raise ValueError("Unexpected identity project")
    owner = Principal(receipt.issuer, receipt.subject, 0).account_id
    with sessions.begin() as db:
        # Reuse the same owner lock as work admission. A delayed receipt cannot
        # create a new account or resurrect a deleted one.
        account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
        if account is None or (account.issuer, account.subject) != (receipt.issuer, receipt.subject):
            raise ValueError("No matching account")
        publish_entitlement(db, settings, owner=owner, **receipt.model_dump(exclude={"issuer", "subject"}))


def main() -> int:
    try:
        settings = Settings.from_env()
        sessions = session_factory(settings.database_url)
        try:
            ingest_receipt(sessions, settings, sys.stdin.buffer.read(MAX_RECEIPT_BYTES + 1))
        finally:
            sessions.kw["bind"].dispose()
    except (ValueError, OverflowError, RecursionError, OSError, SQLAlchemyError):
        # Neither database errors nor validation errors may echo private input.
        print("Receipt rejected or publication unconfirmed. Check the trusted source and database.", file=sys.stderr)
        return 1
    print("Provisioning receipt accepted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
