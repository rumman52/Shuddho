from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select

from .connector_actions import ConnectorFailure
from .connector_read_schemas import ConnectorReadGrantCreate
from .connector_registry import CONNECTOR_READ_AUDIENCE, connector_read_capability
from .connector_push import decode_gmail_pubsub
from .errors import CoworkerError
from .access_policy import require_work_access
from .models import (
    Account,
    AuditEvent,
    Connection,
    ConnectorCursor,
    ConnectorEvent,
    ConnectorReadGrant,
    ConnectorSnapshot,
    ConnectorSubscription,
    utcnow,
)
from .repository import aware, iso, not_found


def _digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sequence_newer(incoming: str | None, current: str | None) -> bool:
    if incoming is None:
        return current is None
    if current is None:
        return True
    if incoming.isdecimal() and current.isdecimal():
        return int(incoming) > int(current)
    return incoming > current


def _version_newer(capability: str, incoming: str, current: str) -> bool:
    if incoming == current:
        return False
    if capability == "email_read" and incoming.isdecimal() and current.isdecimal():
        return int(incoming) > int(current)
    try:
        left = datetime.fromisoformat(incoming.replace("Z", "+00:00"))
        right = datetime.fromisoformat(current.replace("Z", "+00:00"))
        return left > right
    except (ValueError, TypeError):
        return incoming > current


class ConnectorReadRepository:
    def __init__(self, sessions, settings, permission_gateway):
        self.sessions = sessions
        self.settings = settings
        self.permission_gateway = permission_gateway

    @staticmethod
    def _grant_dto(row: ConnectorReadGrant) -> dict:
        state = row.state
        if state == "active" and aware(row.expires_at) <= utcnow():
            state = "expired"
        return {
            "id": row.id,
            "connection_id": row.connection_id,
            "provider": row.provider,
            "capability": row.capability,
            "operation": row.operation,
            "version": row.contract_version,
            "purpose": row.purpose,
            "destination": row.destination,
            "state": state,
            "expires_at": iso(row.expires_at),
            "created_at": iso(row.created_at),
            "revoked_at": iso(row.revoked_at) if row.revoked_at else None,
        }

    def create(
        self,
        owner: str,
        request: ConnectorReadGrantCreate,
        idempotency_key: str,
    ) -> tuple[dict, bool]:
        if not self.settings.connector_reads_enabled:
            raise CoworkerError(
                "connector_reads_disabled",
                "Connected reads are not enabled in this deployment.",
                503,
            )
        connection_id = str(request.connection_id)
        with self.sessions() as db:
            connection = db.scalar(select(Connection).where(
                Connection.id == connection_id,
                Connection.owner_id == owner,
                Connection.active.is_(True),
            ))
            if connection is None:
                raise not_found()
            capability = connection.capability
        authorization = self.permission_gateway.validate_read_connection(
            owner,
            connection_id,
            capability=capability,
            audience=CONNECTOR_READ_AUDIENCE,
        )
        payload = {
            "connection_id": connection_id,
            "capability": capability,
            "purpose": request.purpose,
            "destination": request.destination,
            "expires_at": request.expires_at.astimezone(timezone.utc).isoformat(),
        }
        fingerprint = _digest(payload)
        with self.sessions.begin() as db:
            if db.get(Account, owner) is None:
                raise not_found()

            # Disconnect takes the connection lock before revoking read grants.
            # Recheck under that same lock so a disconnect or scope change after
            # preflight cannot leave a newly active grant behind.
            connection = db.scalar(select(Connection).where(
                Connection.id == connection_id,
                Connection.owner_id == owner,
                Connection.active.is_(True),
            ).with_for_update())
            if connection is None:
                raise not_found()

            if (
                connection.provider != authorization["provider"]
                or connection.capability != authorization["capability"]
                or connection.subject != authorization["subject_id"]
                or connection.email != authorization["account"]
            ):
                raise CoworkerError(
                    "connector_read_grant_invalid",
                    "The connected account changed during authorization.",
                    409,
                )
            missing_scopes = [
                scope for scope in authorization["required_scopes"]
                if scope not in set(connection.scopes or [])
            ]
            if missing_scopes:
                raise CoworkerError(
                    "connector_scope_missing",
                    "The connected account no longer has the required read permission.",
                    409,
                )

            previous = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.owner_id == owner,
                ConnectorReadGrant.idempotency_key == idempotency_key,
            ))
            if previous is not None:
                if previous.fingerprint != fingerprint:
                    raise CoworkerError(
                        "idempotency_conflict",
                        "This request key belongs to a different connected read authorization.",
                        409,
                    )
                return self._grant_dto(previous), False
            require_work_access(db, self.settings, owner, operation="connector.grant")
            grant = ConnectorReadGrant(
                id=str(uuid4()),
                owner_id=owner,
                connection_id=connection_id,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                provider=authorization["provider"],
                capability=authorization["capability"],
                operation=authorization["operation"],
                contract_version=authorization["version"],
                audience=authorization["audience"],
                required_scopes=authorization["required_scopes"],
                purpose=request.purpose,
                destination=request.destination,
                expires_at=request.expires_at,
            )
            db.add(grant)
            db.flush()
            db.add(ConnectorCursor(
                grant_id=grant.id,
                owner_id=owner,
                connection_id=connection_id,
                provider=grant.provider,
                capability=grant.capability,
                cursor=None,
            ))
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=grant.id,
                action="connector_read_grant.created",
            ))
            return self._grant_dto(grant), True

    def require_work_access(self, owner: str, operation: str) -> None:
        if not getattr(self.settings, "access_policy_enabled", False):
            return
        with self.sessions() as db:
            require_work_access(db, self.settings, owner, operation=operation)

    def get(self, owner: str, grant_id: str, *, lock: bool = False) -> dict:
        with self.sessions() as db:
            query = select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == grant_id,
                ConnectorReadGrant.owner_id == owner,
            )
            if lock:
                query = query.with_for_update()
            row = db.scalar(query)
            if row is None:
                raise not_found()
            return self._grant_dto(row)

    def list(self, owner: str) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(ConnectorReadGrant).where(
                ConnectorReadGrant.owner_id == owner,
            ).order_by(ConnectorReadGrant.created_at.desc())).all()
            return [self._grant_dto(row) for row in rows]

    def revoke(self, owner: str, grant_id: str) -> dict:
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == grant_id,
                ConnectorReadGrant.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if row.state == "active":
                row.state = "revoked"
                row.revoked_at = utcnow()
                db.add(AuditEvent(
                    id=str(uuid4()),
                    owner_id=owner,
                    resource_id=row.id,
                    action="connector_read_grant.revoked",
                ))
            return self._grant_dto(row)

    def cursor(self, owner: str, grant_id: str) -> dict:
        with self.sessions.begin() as db:
            self.permission_gateway.validate_read_grant_in_session(
                db, owner, grant_id, audience=CONNECTOR_READ_AUDIENCE
            )
            row = db.scalar(select(ConnectorCursor).where(
                ConnectorCursor.grant_id == grant_id,
                ConnectorCursor.owner_id == owner,
            ))
            if row is None:
                raise not_found()
            return {
                "cursor": row.cursor,
                "generation": row.generation,
                "state": row.state,
            }

    @staticmethod
    def _lock_event_claim(
        db, owner: str, grant_id: str, event_claim: tuple[str, int] | None,
    ) -> ConnectorEvent | None:
        if event_claim is None:
            return None
        event_id, expected_attempt = event_claim
        row = db.scalar(select(ConnectorEvent).where(
            ConnectorEvent.id == event_id,
            ConnectorEvent.owner_id == owner,
            ConnectorEvent.grant_id == grant_id,
        ).with_for_update())
        if row is None or row.state != "processing" or row.attempts != expected_attempt:
            raise CoworkerError(
                "connector_event_claim_lost",
                "The connector event is no longer owned by this processing attempt.",
                409,
            )
        return row

    def reset_cursor(
        self, owner: str, grant_id: str, *,
        expected_cursor: str | None, expected_generation: int,
        event_claim: tuple[str, int] | None = None,
    ) -> dict:
        with self.sessions.begin() as db:
            self.permission_gateway.validate_read_grant_in_session(
                db, owner, grant_id, audience=CONNECTOR_READ_AUDIENCE
            )
            row = db.scalar(select(ConnectorCursor).where(
                ConnectorCursor.grant_id == grant_id,
                ConnectorCursor.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if row.cursor != expected_cursor or row.generation != expected_generation:
                raise CoworkerError(
                    "connector_sync_conflict",
                    "A newer connector sync already advanced this cursor.",
                    409,
                )
            self._lock_event_claim(db, owner, grant_id, event_claim)
            row.cursor = None
            row.generation += 1
            row.state = "recovering"
            row.updated_at = utcnow()
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=grant_id,
                action="connector_read_cursor.reset",
            ))
            return {"cursor": row.cursor, "generation": row.generation, "state": row.state}

    def apply_sync(
        self,
        owner: str,
        grant_id: str,
        expected_cursor: str | None,
        result: dict,
        *,
        expected_generation: int,
        event_claim: tuple[str, int] | None = None,
    ) -> dict:
        next_cursor = result.get("cursor")
        changes = result.get("changes")
        if not isinstance(next_cursor, str) or not next_cursor or not isinstance(changes, list):
            raise CoworkerError(
                "connector_read_response_invalid",
                "The connected service returned an invalid sync response.",
                502,
            )
        with self.sessions.begin() as db:
            # Recheck current authority after the provider read and keep the
            # connection/grant locks through snapshot and cursor persistence.
            self.permission_gateway.validate_read_grant_in_session(
                db, owner, grant_id, audience=CONNECTOR_READ_AUDIENCE
            )
            grant = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == grant_id,
                ConnectorReadGrant.owner_id == owner,
            ).with_for_update())
            cursor = db.scalar(select(ConnectorCursor).where(
                ConnectorCursor.grant_id == grant_id,
                ConnectorCursor.owner_id == owner,
            ).with_for_update())
            if grant is None or cursor is None:
                raise not_found()
            # The same cursor value (especially None) can recur after reset.
            # A provider response may only commit to the generation it read.
            if cursor.cursor != expected_cursor or cursor.generation != expected_generation:
                raise CoworkerError(
                    "connector_sync_conflict",
                    "A newer connector sync already advanced this cursor.",
                    409,
                )
            event_row = self._lock_event_claim(db, owner, grant_id, event_claim)
            inserted = updated = deleted = ignored = 0
            changed_snapshot_ids: list[str] = []
            gmail_inbox = grant.provider == "google" and grant.capability == "email_read"
            complete_inbox = gmail_inbox and expected_cursor is None and result.get("complete_inbox") is True
            if complete_inbox:
                # A complete, bounded bootstrap can reconcile stale cached Inbox
                # membership after history expiry. Never reconcile a partial read.
                listed = {change["resource_id"] for change in changes}
                cached = db.scalars(select(ConnectorSnapshot).where(
                    ConnectorSnapshot.owner_id == owner,
                    ConnectorSnapshot.grant_id == grant_id,
                    ConnectorSnapshot.state == "active",
                ).with_for_update()).all()
                changes = list(changes)
                for row in cached:
                    if row.provider_resource_id not in listed and not _version_newer(
                        grant.capability, row.provider_version, next_cursor,
                    ):
                        changes.append({
                            "resource_id": row.provider_resource_id,
                            "provider_version": next_cursor,
                            "state": "deleted",
                            "payload": {"kind": "email", "message_id": row.provider_resource_id},
                        })
            for change in changes:
                if not isinstance(change, dict):
                    ignored += 1
                    continue
                resource_id = change.get("resource_id")
                version = change.get("provider_version")
                state = change.get("state")
                payload = change.get("payload")
                if (
                    not isinstance(resource_id, str)
                    or not resource_id
                    or len(resource_id) > 512
                    or not isinstance(version, str)
                    or not version
                    or len(version) > 128
                    or state not in {"active", "deleted"}
                    or not isinstance(payload, dict)
                ):
                    ignored += 1
                    continue
                current = db.scalar(select(ConnectorSnapshot).where(
                    ConnectorSnapshot.owner_id == owner,
                    ConnectorSnapshot.grant_id == grant_id,
                    ConnectorSnapshot.provider_resource_id == resource_id,
                ).with_for_update())
                payload_hash = _digest(payload)
                if current is None:
                    if gmail_inbox and state == "deleted":
                        # Do not create records for messages never admitted to
                        # this Inbox grant (e.g. Sent-only messages).
                        ignored += 1
                        continue
                    current = ConnectorSnapshot(
                        id=str(uuid4()),
                        owner_id=owner,
                        grant_id=grant_id,
                        connection_id=grant.connection_id,
                        provider=grant.provider,
                        capability=grant.capability,
                        provider_resource_id=resource_id,
                        provider_version=version,
                        content_sha256=payload_hash,
                        payload=payload,
                        state=state,
                    )
                    db.add(current)
                    changed_snapshot_ids.append(current.id)
                    inserted += 1
                    if state == "deleted":
                        deleted += 1
                    continue
                membership_redaction = (
                    gmail_inbox and state == "deleted" and current.state == "active"
                    and version == current.provider_version
                )
                if not membership_redaction and not _version_newer(
                    grant.capability, version, current.provider_version,
                ):
                    if (
                        version == current.provider_version
                        and payload_hash == current.content_sha256
                        and state == current.state
                    ):
                        ignored += 1
                        continue
                    ignored += 1
                    continue
                current.provider_version = version
                current.content_sha256 = payload_hash
                current.payload = payload
                current.state = state
                current.observed_at = utcnow()
                current.updated_at = utcnow()
                changed_snapshot_ids.append(current.id)
                updated += 1
                if state == "deleted":
                    deleted += 1
            # Evidence must commit with the cursor and snapshots; otherwise
            # a crash before the later consumer admission loses the change.
            if event_row is not None:
                bounded = list(dict.fromkeys(changed_snapshot_ids[:30]))
                if bounded or not list(event_row.synced_snapshot_ids or []):
                    event_row.synced_snapshot_ids = bounded
            cursor.cursor = next_cursor
            cursor.state = "active"
            cursor.last_sync_at = utcnow()
            cursor.updated_at = utcnow()
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=grant_id,
                action="connector_read.synced",
            ))
            return {
                "grant_id": grant_id,
                "cursor_generation": cursor.generation,
                "inserted": inserted,
                "updated": updated,
                "deleted": deleted,
                "ignored": ignored,
                "snapshot_ids": changed_snapshot_ids[:30],
                "synced_at": iso(cursor.last_sync_at),
            }

    def snapshots(
        self,
        owner: str,
        grant_id: str,
        *,
        limit: int = 20,
    ) -> list[dict]:
        # Keep authorization locks held through the protected payload read so
        # revocation cannot commit between validation and snapshot retrieval.
        with self.sessions.begin() as db:
            self.permission_gateway.validate_read_grant_in_session(
                db, owner, grant_id, audience=CONNECTOR_READ_AUDIENCE
            )
            rows = db.scalars(select(ConnectorSnapshot).where(
                ConnectorSnapshot.owner_id == owner,
                ConnectorSnapshot.grant_id == grant_id,
                ConnectorSnapshot.state == "active",
            ).order_by(ConnectorSnapshot.updated_at.desc()).limit(max(1, min(limit, 50)))).all()
            return [{
                "id": row.id,
                "grant_id": row.grant_id,
                "provider": row.provider,
                "capability": row.capability,
                "provider_resource_id": row.provider_resource_id,
                "provider_version": row.provider_version,
                "sha256": row.content_sha256,
                "payload": row.payload,
                "updated_at": iso(row.updated_at),
            } for row in rows]

    def reserve_subscription(
        self,
        owner: str,
        grant_id: str,
        *,
        kind: str,
        provider_subscription_id: str | None,
        token_hash: str | None,
    ) -> dict:
        self.permission_gateway.validate_read_grant(
            owner, grant_id, audience=CONNECTOR_READ_AUDIENCE
        )
        with self.sessions.begin() as db:
            grant = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == grant_id,
                ConnectorReadGrant.owner_id == owner,
                ConnectorReadGrant.state == "active",
            ).with_for_update())
            if grant is None:
                raise not_found()
            require_work_access(db, self.settings, owner, operation="connector.subscribe")
            generation = (db.scalar(select(func.max(ConnectorSubscription.generation)).where(
                ConnectorSubscription.grant_id == grant_id,
            )) or 0) + 1
            row = ConnectorSubscription(
                id=str(uuid4()),
                owner_id=owner,
                grant_id=grant_id,
                connection_id=grant.connection_id,
                provider=grant.provider,
                capability=grant.capability,
                kind=kind,
                generation=generation,
                state="pending",
                provider_subscription_id=provider_subscription_id,
                token_hash=token_hash,
            )
            db.add(row)
            db.add(AuditEvent(
                id=str(uuid4()), owner_id=owner, resource_id=row.id,
                action="connector_subscription.reserved",
            ))
            db.flush()
            return self._subscription_dto(row)

    @staticmethod
    def _subscription_dto(row: ConnectorSubscription) -> dict:
        return {
            "id": row.id,
            "grant_id": row.grant_id,
            "connection_id": row.connection_id,
            "provider": row.provider,
            "capability": row.capability,
            "kind": row.kind,
            "generation": row.generation,
            "state": row.state,
            "provider_subscription_id": row.provider_subscription_id,
            "provider_resource_id": row.provider_resource_id,
            "expires_at": iso(row.expires_at) if row.expires_at else None,
            "renew_after": iso(row.renew_after) if row.renew_after else None,
            "attempts": row.attempts,
            "last_error_code": row.last_error_code,
        }

    def latest_subscription(self, owner: str, grant_id: str) -> dict | None:
        with self.sessions() as db:
            row = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.owner_id == owner,
                ConnectorSubscription.grant_id == grant_id,
                ConnectorSubscription.state.in_(["pending", "active", "renewing"]),
            ).order_by(ConnectorSubscription.generation.desc()).limit(1))
            return self._subscription_dto(row) if row else None

    def activate_subscription(
        self,
        owner: str,
        subscription_id: str,
        *,
        provider_subscription_id: str | None,
        provider_resource_id: str | None,
        expires_at: datetime,
        renew_after: datetime,
        replaced_subscription_id: str | None = None,
    ) -> dict:
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.id == subscription_id,
                ConnectorSubscription.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            row.provider_subscription_id = provider_subscription_id or row.provider_subscription_id
            row.provider_resource_id = provider_resource_id
            row.expires_at = expires_at
            row.renew_after = renew_after
            row.state = "active"
            row.claim_until = None
            row.last_error_code = None
            row.updated_at = utcnow()
            if replaced_subscription_id:
                old = db.scalar(select(ConnectorSubscription).where(
                    ConnectorSubscription.id == replaced_subscription_id,
                    ConnectorSubscription.owner_id == owner,
                    ConnectorSubscription.grant_id == row.grant_id,
                ).with_for_update())
                if old is not None and old.id != row.id:
                    old.state = "superseded"
                    old.claim_until = None
                    old.updated_at = utcnow()
            db.add(AuditEvent(
                id=str(uuid4()), owner_id=owner, resource_id=row.id,
                action="connector_subscription.active",
            ))
            return self._subscription_dto(row)

    def subscription_failed(
        self,
        owner: str,
        subscription_id: str,
        code: str,
        *,
        retry: bool = True,
    ) -> None:
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.id == subscription_id,
                ConnectorSubscription.owner_id == owner,
            ).with_for_update())
            if row is None:
                return
            row.attempts += 1
            row.last_error_code = code[:60]
            row.claim_until = None
            row.state = "failed" if not retry or row.attempts >= 8 else "pending"
            row.renew_after = (
                None
                if row.state == "failed"
                else utcnow() + timedelta(seconds=min(900, 2 ** min(row.attempts, 9)))
            )
            row.updated_at = utcnow()

    def claim_renewals(self, limit: int = 10) -> list[dict]:
        if not self.settings.connector_reads_enabled:
            return []
        now = utcnow()
        with self.sessions.begin() as db:
            rows = db.scalars(select(ConnectorSubscription).join(
                ConnectorReadGrant, ConnectorReadGrant.id == ConnectorSubscription.grant_id
            ).where(
                ConnectorReadGrant.state == "active",
                ConnectorReadGrant.expires_at > now,
                ConnectorSubscription.state.in_(["active", "pending", "renewing"]),
                ConnectorSubscription.renew_after.is_not(None),
                ConnectorSubscription.renew_after <= now,
                ((ConnectorSubscription.claim_until.is_(None)) | (ConnectorSubscription.claim_until < now)),
                ConnectorSubscription.attempts < 8,
            ).order_by(ConnectorSubscription.renew_after).limit(limit).with_for_update()).all()
            result = []
            for row in rows:
                row.state = "renewing"
                row.claim_until = now + timedelta(minutes=2)
                row.updated_at = now
                result.append(self._subscription_dto(row) | {"owner_id": row.owner_id})
            return result

    def enqueue_gmail_event(
        self,
        *,
        subscription_name: str,
        email: str,
        message_id: str,
        history_id: str,
        payload_sha256: str,
    ) -> int:
        now = utcnow()
        accepted = 0
        with self.sessions.begin() as db:
            rows = db.scalars(select(ConnectorSubscription).join(
                Connection, Connection.id == ConnectorSubscription.connection_id
            ).join(
                ConnectorReadGrant, ConnectorReadGrant.id == ConnectorSubscription.grant_id
            ).where(
                ConnectorSubscription.provider == "google",
                ConnectorSubscription.capability == "email_read",
                ConnectorSubscription.provider_subscription_id == subscription_name,
                ConnectorSubscription.state.in_(["pending", "active", "renewing"]),
                Connection.active.is_(True),
                func.lower(Connection.email) == email.casefold(),
                ConnectorReadGrant.state == "active",
                ConnectorReadGrant.expires_at > now,
            )).all()
            for row in rows:
                exists = db.scalar(select(ConnectorEvent.id).where(
                    ConnectorEvent.subscription_id == row.id,
                    ConnectorEvent.provider_event_id == message_id,
                ))
                if exists:
                    continue
                db.add(ConnectorEvent(
                    id=str(uuid4()), owner_id=row.owner_id, grant_id=row.grant_id,
                    subscription_id=row.id, provider="google", capability=row.capability,
                    provider_event_id=message_id, provider_cursor_hint=history_id,
                    payload_sha256=payload_sha256,
                ))
                accepted += 1
        return accepted

    def enqueue_calendar_event(
        self,
        *,
        channel_id: str,
        channel_token: str,
        resource_id: str,
        message_number: str,
        resource_state: str,
        payload_sha256: str,
    ) -> bool:
        now = utcnow()
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.provider == "google",
                ConnectorSubscription.capability == "calendar_read",
                ConnectorSubscription.provider_subscription_id == channel_id,
            ).order_by(ConnectorSubscription.generation.desc()).limit(1))
            if row is None or not row.token_hash or not hmac.compare_digest(
                row.token_hash, _token_hash(channel_token)
            ):
                return False
            if row.provider_resource_id and row.provider_resource_id != resource_id:
                return False

            grant = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == row.grant_id,
                ConnectorReadGrant.owner_id == row.owner_id,
            ))
            if (
                row.state not in {"pending", "active", "renewing"}
                or grant is None
                or grant.state != "active"
                or aware(grant.expires_at) <= now
            ):
                # This is a previously authenticated Shuddho channel that has
                # been superseded/revoked. Acknowledge it without restoring
                # authority or queueing work, so Google need not retry it.
                return True

            event_id = message_number
            if db.scalar(select(ConnectorEvent.id).where(
                ConnectorEvent.subscription_id == row.id,
                ConnectorEvent.provider_event_id == event_id,
            )):
                return True
            state = "processed" if resource_state == "sync" else "pending"
            event = ConnectorEvent(
                id=str(uuid4()), owner_id=row.owner_id, grant_id=row.grant_id,
                subscription_id=row.id, provider="google", capability=row.capability,
                provider_event_id=event_id, provider_sequence=message_number,
                payload_sha256=payload_sha256, state=state,
                processed_at=now if state == "processed" else None,
            )
            db.add(event)
            return True

    def enqueue_microsoft_event(
        self,
        *,
        provider_subscription_id: str,
        client_state: str,
        provider_event_id: str,
        payload_sha256: str,
    ) -> bool:
        now = utcnow()
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.provider == "microsoft",
                ConnectorSubscription.provider_subscription_id == provider_subscription_id,
            ).order_by(ConnectorSubscription.generation.desc()).limit(1))
            if row is None or not row.token_hash or not hmac.compare_digest(
                row.token_hash, _token_hash(client_state)
            ):
                return False
            grant = db.scalar(select(ConnectorReadGrant).where(
                ConnectorReadGrant.id == row.grant_id,
                ConnectorReadGrant.owner_id == row.owner_id,
            ))
            if (
                row.state not in {"pending", "active", "renewing"}
                or grant is None
                or grant.state != "active"
                or aware(grant.expires_at) <= now
            ):
                return True
            if db.scalar(select(ConnectorEvent.id).where(
                ConnectorEvent.subscription_id == row.id,
                ConnectorEvent.provider_event_id == provider_event_id,
            )):
                return True
            db.add(ConnectorEvent(
                id=str(uuid4()),
                owner_id=row.owner_id,
                grant_id=row.grant_id,
                subscription_id=row.id,
                provider="microsoft",
                capability=row.capability,
                provider_event_id=provider_event_id,
                payload_sha256=payload_sha256,
            ))
            return True

    def claim_events(self, limit: int = 20) -> list[dict]:
        if not self.settings.connector_reads_enabled:
            return []
        now = utcnow()
        with self.sessions.begin() as db:
            rows = db.scalars(select(ConnectorEvent).where(
                ConnectorEvent.state.in_(["pending", "retry", "processing"]),
                ConnectorEvent.available_at <= now,
                ((ConnectorEvent.claim_until.is_(None)) | (ConnectorEvent.claim_until < now)),
                ((ConnectorEvent.attempts < 8) | (ConnectorEvent.state == "processing")),
            ).order_by(ConnectorEvent.received_at).limit(limit).with_for_update()).all()
            result = []
            for row in rows:
                # Expired final claims cannot be retried, but must leave
                # processing rather than remain permanently stranded.
                if row.attempts >= 8:
                    row.state = "failed"
                    row.claim_until = None
                    row.last_error_code = "connector_event_claim_exhausted"
                    continue
                row.state = "processing"
                row.claim_until = now + timedelta(minutes=2)
                row.attempts += 1
                result.append({
                    "id": row.id,
                    "owner_id": row.owner_id,
                    "grant_id": row.grant_id,
                    "subscription_id": row.subscription_id,
                    "capability": row.capability,
                    "provider_sequence": row.provider_sequence,
                    "provider_cursor_hint": row.provider_cursor_hint,
                    "attempts": row.attempts,
                })
            return result

    def bind_event_snapshots(
        self,
        event_id: str,
        owner: str,
        grant_id: str,
        snapshot_ids: list[str],
        *,
        expected_attempt: int,
    ) -> bool:
        bounded = list(dict.fromkeys(snapshot_ids))[:30]
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorEvent).where(
                ConnectorEvent.id == event_id,
                ConnectorEvent.owner_id == owner,
                ConnectorEvent.grant_id == grant_id,
            ).with_for_update())
            if row is None:
                raise not_found()
            # A reclaimed lease has a higher persisted attempt number. Only
            # the current processing attempt may bind evidence or finish.
            if row.state != "processing" or row.attempts != expected_attempt:
                return False
            if bounded:
                found = set(db.scalars(select(ConnectorSnapshot.id).where(
                    ConnectorSnapshot.owner_id == owner,
                    ConnectorSnapshot.grant_id == grant_id,
                    ConnectorSnapshot.id.in_(bounded),
                )).all())
                if found != set(bounded):
                    raise CoworkerError(
                        "connector_event_snapshot_scope",
                        "Connected event snapshot evidence is outside the authorized source.",
                        409,
                    )
            if bounded or not list(row.synced_snapshot_ids or []):
                row.synced_snapshot_ids = bounded
            return True

    def event_is_stale(self, event: dict) -> bool:
        with self.sessions() as db:
            sub = db.get(ConnectorSubscription, event["subscription_id"])
            if sub is None:
                return True
            if event.get("provider_sequence") and sub.last_event_sequence:
                return not _sequence_newer(
                    event["provider_sequence"], sub.last_event_sequence
                )
            if event.get("provider_cursor_hint"):
                cursor = db.get(ConnectorCursor, event["grant_id"])
                hint = event["provider_cursor_hint"]
                if (
                    cursor is not None and cursor.cursor
                    and hint.isdecimal() and cursor.cursor.isdecimal()
                ):
                    return int(hint) <= int(cursor.cursor)
            return False

    def finish_event(self, event_id: str, *, expected_attempt: int, ignored: bool = False) -> None:
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorEvent).where(
                ConnectorEvent.id == event_id,
            ).with_for_update())
            if row is None or row.state != "processing" or row.attempts != expected_attempt:
                return
            row.state = "ignored" if ignored else "processed"
            row.processed_at = utcnow()
            row.claim_until = None
            row.last_error_code = None
            sub = db.scalar(select(ConnectorSubscription).where(
                ConnectorSubscription.id == row.subscription_id,
            ).with_for_update())
            if (
                sub is not None and row.provider_sequence
                and _sequence_newer(row.provider_sequence, sub.last_event_sequence)
            ):
                sub.last_event_sequence = row.provider_sequence
                sub.updated_at = utcnow()

    def fail_event(self, event_id: str, code: str, *, expected_attempt: int) -> None:
        with self.sessions.begin() as db:
            row = db.scalar(select(ConnectorEvent).where(
                ConnectorEvent.id == event_id,
            ).with_for_update())
            if row is None or row.state != "processing" or row.attempts != expected_attempt:
                return
            row.last_error_code = code[:60]
            row.claim_until = None
            if row.attempts >= 8:
                row.state = "failed"
            else:
                row.state = "retry"
                row.available_at = utcnow() + timedelta(
                    seconds=min(900, 2 ** min(row.attempts, 9))
                )

    def revoke_subscriptions(self, owner: str, grant_id: str) -> list[dict]:
        with self.sessions.begin() as db:
            rows = db.scalars(select(ConnectorSubscription).where(
                ConnectorSubscription.owner_id == owner,
                ConnectorSubscription.grant_id == grant_id,
                ConnectorSubscription.state.in_(["pending", "active", "renewing"]),
            ).with_for_update()).all()
            result = [self._subscription_dto(row) for row in rows]
            for row in rows:
                row.state = "revoked"
                row.claim_until = None
                row.updated_at = utcnow()
            return result



class ConnectorReadService:
    def __init__(
        self,
        repository: ConnectorReadRepository,
        credential_broker,
        push_verifier=None,
        event_consumer=None,
        automation_consumer=None,
    ):
        self.repo = repository
        self.credential_broker = credential_broker
        self.push_verifier = push_verifier
        self.event_consumer = event_consumer
        self.automation_consumer = automation_consumer

    def set_event_consumer(self, consumer) -> None:
        self.event_consumer = consumer

    def set_automation_consumer(self, consumer) -> None:
        self.automation_consumer = consumer

    @staticmethod
    def _expiry(ms: int | None, fallback_hours: int = 24) -> datetime:
        if ms is None:
            return utcnow() + timedelta(hours=fallback_hours)
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)

    @staticmethod
    def _renew_after(provider: str, capability: str, expires_at: datetime) -> datetime:
        now = utcnow()
        if provider == "google" and capability == "email_read":
            return max(
                now,
                min(now + timedelta(hours=24), expires_at - timedelta(hours=24)),
            )
        return max(now, expires_at - timedelta(hours=6))

    async def ingest_gmail_push(
        self,
        authorization: str | None,
        payload: dict,
    ) -> int:
        if not self.repo.settings.connector_reads_enabled:
            raise CoworkerError("connector_reads_disabled", "Connected reads are disabled.", 404)
        if self.push_verifier is None:
            raise CoworkerError("connector_push_unavailable", "Push verification is unavailable.", 503)
        await asyncio.to_thread(self.push_verifier.verify, authorization)
        event = decode_gmail_pubsub(payload)
        if event["subscription"] != self.repo.settings.google_gmail_pubsub_subscription:
            raise CoworkerError("connector_push_unauthorized", "Unexpected push subscription.", 401)
        return await asyncio.to_thread(
            self.repo.enqueue_gmail_event,
            subscription_name=event["subscription"],
            email=event["email"],
            message_id=event["message_id"],
            history_id=event["history_id"],
            payload_sha256=event["payload_sha256"],
        )

    async def ingest_calendar_push(
        self,
        *,
        channel_id: str,
        channel_token: str,
        resource_id: str,
        message_number: str,
        resource_state: str,
    ) -> bool:
        if not self.repo.settings.connector_reads_enabled:
            raise CoworkerError("connector_reads_disabled", "Connected reads are disabled.", 404)
        if (
            not channel_id or len(channel_id) > 512
            or not channel_token or len(channel_token) > 512
            or not resource_id or len(resource_id) > 512
            or not message_number.isdecimal() or len(message_number) > 32
            or resource_state not in {"sync", "exists", "not_exists"}
        ):
            raise CoworkerError("connector_push_invalid", "Invalid Calendar push headers.", 400)
        digest = hashlib.sha256(
            (channel_id + "\n" + resource_id + "\n" + message_number + "\n" + resource_state).encode()
        ).hexdigest()
        accepted = await asyncio.to_thread(
            self.repo.enqueue_calendar_event,
            channel_id=channel_id,
            channel_token=channel_token,
            resource_id=resource_id,
            message_number=message_number,
            resource_state=resource_state,
            payload_sha256=digest,
        )
        if not accepted:
            raise CoworkerError("connector_push_unauthorized", "Unknown Calendar push channel.", 401)
        return True

    async def ingest_microsoft_push(self, payload: dict) -> int:
        if (
            not self.repo.settings.connector_reads_enabled
            or not self.repo.settings.microsoft_actions_enabled
        ):
            raise CoworkerError("connector_reads_disabled", "Connected reads are disabled.", 404)
        if not isinstance(payload, dict) or set(payload) - {"value"}:
            raise CoworkerError("connector_push_invalid", "Invalid Microsoft push payload.", 400)
        values = payload.get("value")
        if not isinstance(values, list) or not 1 <= len(values) <= 100:
            raise CoworkerError("connector_push_invalid", "Invalid Microsoft push payload.", 400)
        accepted = 0
        for item in values:
            if not isinstance(item, dict):
                raise CoworkerError("connector_push_invalid", "Invalid Microsoft push payload.", 400)
            subscription_id = item.get("subscriptionId")
            client_state = item.get("clientState")
            change_type = item.get("changeType")
            resource = item.get("resource")
            if (
                not isinstance(subscription_id, str)
                or not 1 <= len(subscription_id) <= 512
                or not isinstance(client_state, str)
                or not 1 <= len(client_state) <= 512
                or change_type not in {"created", "updated", "deleted"}
                or not isinstance(resource, str)
                or not 1 <= len(resource) <= 1024
            ):
                raise CoworkerError("connector_push_invalid", "Invalid Microsoft push payload.", 400)
            canonical = json.dumps(
                {
                    "subscriptionId": subscription_id,
                    "clientState": client_state,
                    "changeType": change_type,
                    "resource": resource,
                    "resourceData": item.get("resourceData"),
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            payload_sha256 = hashlib.sha256(canonical).hexdigest()
            ok = await asyncio.to_thread(
                self.repo.enqueue_microsoft_event,
                provider_subscription_id=subscription_id,
                client_state=client_state,
                provider_event_id=payload_sha256,
                payload_sha256=payload_sha256,
            )
            if not ok:
                raise CoworkerError("connector_push_unauthorized", "Unknown Microsoft subscription.", 401)
            accepted += 1
        return accepted

    async def subscribe(
        self,
        owner: str,
        grant_id: str,
        *,
        replace_subscription_id: str | None = None,
    ) -> dict:
        await asyncio.to_thread(self.repo.require_work_access, owner, "connector.subscribe")
        grant, adapter, token = await self.credential_broker.issue_read_access(
            owner, grant_id, audience=CONNECTOR_READ_AUDIENCE,
        )
        settings = self.repo.settings
        if not hasattr(adapter, "start_read_watch"):
            raise CoworkerError(
                "connector_subscription_unavailable",
                "This provider does not support event subscriptions in this deployment.",
                503,
            )
        if not settings.connector_webhook_base_url:
            raise CoworkerError(
                "connector_subscription_unconfigured",
                "Connected event delivery is not configured in this deployment.",
                503,
            )
        channel_id = str(uuid4())
        channel_token = secrets.token_urlsafe(32)
        if grant["provider"] == "google":
            if grant["capability"] == "email_read":
                if not all((
                    settings.google_gmail_pubsub_topic,
                    settings.google_gmail_pubsub_subscription,
                    settings.google_gmail_push_audience,
                    settings.google_gmail_push_service_account,
                )):
                    raise CoworkerError(
                        "connector_subscription_unconfigured",
                        "Gmail event delivery is not configured in this deployment.",
                        503,
                    )
                provider_subscription_id = settings.google_gmail_pubsub_subscription
                callback_url = settings.connector_webhook_base_url + "/api/v1/connectors/google/gmail/events"
                token_hash = None
                kind = "gmail_pubsub"
            elif grant["capability"] == "calendar_read":
                provider_subscription_id = channel_id
                callback_url = settings.connector_webhook_base_url + "/api/v1/connectors/google/calendar/events"
                token_hash = _token_hash(channel_token)
                kind = "calendar_webhook"
            else:
                raise CoworkerError("connector_read_unregistered", "This read capability is not registered.", 409)
        elif grant["provider"] == "microsoft":
            if not settings.microsoft_actions_enabled:
                raise CoworkerError(
                    "connection_provider_disabled",
                    "Microsoft connected reads are not enabled in this deployment.",
                    503,
                )
            if grant["capability"] not in {"email_read", "calendar_read"}:
                raise CoworkerError("connector_read_unregistered", "This read capability is not registered.", 409)
            provider_subscription_id = None
            callback_url = settings.connector_webhook_base_url + "/api/v1/connectors/microsoft/events"
            token_hash = _token_hash(channel_token)
            kind = "microsoft_graph_webhook"
        else:
            raise CoworkerError(
                "connector_subscription_unavailable",
                "This provider does not support event subscriptions in this deployment.",
                503,
            )
        reserved = await asyncio.to_thread(
            self.repo.reserve_subscription,
            owner, grant_id, kind=kind,
            provider_subscription_id=provider_subscription_id,
            token_hash=token_hash,
        )
        try:
            provider = await adapter.start_read_watch(
                grant["capability"], token,
                channel_id=channel_id,
                callback_url=callback_url,
                channel_token=channel_token,
                gmail_topic=settings.google_gmail_pubsub_topic,
            )
            expires_at = self._expiry(
                provider.get("expires_at_ms"),
                fallback_hours=48 if grant["provider"] == "microsoft" else (24 if grant["capability"] == "calendar_read" else 168),
            )
            active = await asyncio.to_thread(
                self.repo.activate_subscription,
                owner, reserved["id"],
                provider_subscription_id=(
                    provider.get("provider_subscription_id")
                    or provider_subscription_id
                ),
                provider_resource_id=provider.get("provider_resource_id"),
                expires_at=expires_at,
                renew_after=self._renew_after(grant["provider"], grant["capability"], expires_at),
                replaced_subscription_id=replace_subscription_id,
            )
            return active
        except Exception:
            await asyncio.to_thread(
                self.repo.subscription_failed,
                owner,
                reserved["id"],
                "provider_subscription_failed",
                retry=replace_subscription_id is None,
            )
            raise

    async def revoke(self, owner: str, grant_id: str) -> dict:
        # Local authorization is the security boundary. Revoke it before any
        # optional provider cleanup so a slow/outageing provider can never
        # delay loss of access. Google watches are time-bounded and subsequent
        # callbacks are rejected because the persisted grant/subscription is
        # no longer active.
        await asyncio.to_thread(
            self.repo.revoke_subscriptions, owner, grant_id
        )
        return await asyncio.to_thread(self.repo.revoke, owner, grant_id)

    async def process_event(self, event: dict) -> None:
        # Only the first processing attempt may classify a provider event as
        # stale/out-of-order. Later attempts are recovery after a worker or
        # downstream-consumer failure; the connector cursor may already have
        # advanced, but the same event still needs durable automation admission.
        attempt = event["attempts"]
        if attempt <= 1 and await asyncio.to_thread(
            self.repo.event_is_stale, event
        ):
            await asyncio.to_thread(self.repo.finish_event, event["id"], expected_attempt=attempt, ignored=True)
            return
        try:
            sync_summary = await self.sync(
                event["owner_id"], event["grant_id"], event_claim=(event["id"], attempt),
            )
            bound = await asyncio.to_thread(
                self.repo.bind_event_snapshots,
                event["id"],
                event["owner_id"],
                event["grant_id"],
                list(sync_summary.get("snapshot_ids") or []),
                expected_attempt=attempt,
            )
            if not bound:
                return
        except CoworkerError as error:
            if error.code == "connector_event_claim_lost":
                return
            if error.code in {
                "connector_read_revoked", "connector_read_expired",
                "connection_removed", "not_found", "paid_access_required",
            }:
                await asyncio.to_thread(self.repo.finish_event, event["id"], expected_attempt=attempt, ignored=True)
                return
            await asyncio.to_thread(self.repo.fail_event, event["id"], error.code, expected_attempt=attempt)
            return
        except Exception:
            await asyncio.to_thread(
                self.repo.fail_event, event["id"], "connector_event_sync_failed", expected_attempt=attempt
            )
            return
        if self.automation_consumer is not None:
            try:
                await asyncio.to_thread(self.automation_consumer, event)
            except Exception:
                # Event-triggered execution is durable work, not a best-effort
                # presentation side effect. Leave the provider event retryable
                # until occurrence admission has been durably recorded.
                await asyncio.to_thread(
                    self.repo.fail_event,
                    event["id"],
                    "connector_event_automation_failed",
                    expected_attempt=attempt,
                )
                return
        if self.event_consumer is not None:
            try:
                await asyncio.to_thread(self.event_consumer, event)
            except Exception:
                # PA-10 review-notice delivery is secondary to the accepted
                # PA-06 connector sync. A notice fault must not replay an
                # otherwise successful automation admission.
                pass
        await asyncio.to_thread(self.repo.finish_event, event["id"], expected_attempt=attempt)

    async def renew_subscription(self, value: dict) -> None:
        try:
            await self.subscribe(
                value["owner_id"], value["grant_id"],
                replace_subscription_id=value["id"],
            )
        except Exception:
            await asyncio.to_thread(
                self.repo.subscription_failed,
                value["owner_id"], value["id"], "subscription_renewal_failed",
            )
            return
        # Provider notifications can be delayed or dropped. A successful
        # renewal is also a bounded periodic reconciliation point so manual
        # polling remains a safety net rather than a second scheduler.
        try:
            await self.sync(value["owner_id"], value["grant_id"])
        except Exception:
            pass


    async def sync(
        self,
        owner: str,
        grant_id: str,
        *,
        force_full: bool = False,
        max_items: int = 30,
        event_claim: tuple[str, int] | None = None,
    ) -> dict:
        await asyncio.to_thread(self.repo.require_work_access, owner, "connector.sync")
        grant, adapter, token = await self.credential_broker.issue_read_access(
            owner,
            grant_id,
            audience=CONNECTOR_READ_AUDIENCE,
        )
        if not hasattr(adapter, "read_connected"):
            raise CoworkerError(
                "connector_read_provider_unavailable",
                "This provider does not support connected reads in this deployment.",
                503,
            )
        cursor_state = await asyncio.to_thread(self.repo.cursor, owner, grant_id)
        if force_full and cursor_state["cursor"] is not None:
            cursor_state = await asyncio.to_thread(
                self.repo.reset_cursor, owner, grant_id,
                expected_cursor=cursor_state["cursor"],
                expected_generation=cursor_state["generation"],
                event_claim=event_claim,
            )
        cursor = cursor_state["cursor"]
        recovered = False
        try:
            await asyncio.to_thread(self.repo.require_work_access, owner, "connector.read_dispatch")
            result = await adapter.read_connected(
                grant["capability"],
                token,
                cursor,
                max_items,
            )
        except ConnectorFailure as error:
            if getattr(error, "code", "") != "provider_cursor_invalid" or cursor is None:
                raise CoworkerError(
                    "connector_read_failed",
                    "The connected service could not be synchronized.",
                    503,
                ) from None
            cursor_state = await asyncio.to_thread(
                self.repo.reset_cursor, owner, grant_id,
                expected_cursor=cursor,
                expected_generation=cursor_state["generation"],
                event_claim=event_claim,
            )
            recovered = True
            cursor = cursor_state["cursor"]
            await asyncio.to_thread(self.repo.require_work_access, owner, "connector.read_dispatch")
            result = await adapter.read_connected(
                grant["capability"],
                token,
                None,
                max_items,
            )
        summary = await asyncio.to_thread(
            self.repo.apply_sync,
            owner,
            grant_id,
            cursor,
            result,
            expected_generation=cursor_state["generation"],
            event_claim=event_claim,
        )
        return summary | {
            "provider": grant["provider"],
            "capability": grant["capability"],
            "cursor_recovered": recovered,
        }
