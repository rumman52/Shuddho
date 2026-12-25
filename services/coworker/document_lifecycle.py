"""Additive document operations over the existing SQL source/version records."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .access_policy import require_work_access
from .document_lifecycle_schemas import DocumentTransition, DocumentVersionCreate
from .errors import CoworkerError
from .models import AgentRun, Document, DocumentLifecycleReceipt, DocumentVersion, Task, utcnow


MAX_DOCUMENT_VERSIONS = 200


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def unavailable() -> CoworkerError:
    return CoworkerError("not_found", "This item was not found in your workspace.", 404)


def version_conflict() -> CoworkerError:
    return CoworkerError("document_version_conflict", "This document changed. Reload its current version before trying again.", 409)


def require_available(version: DocumentVersion) -> None:
    if version.state not in {"awaiting_upload", "uploaded"} or aware(version.expires_at) <= utcnow():
        raise CoworkerError("upload_expired", "This version is no longer available within its retention window.", 410)


def current_document_version(db: Session, document_id: str, owner: str, *, lock: bool = False) -> DocumentVersion | None:
    # A revoked or expired published revision remains the current identity;
    # never silently substitute earlier bytes. Unfinished reservations do not.
    query = select(DocumentVersion).where(
        DocumentVersion.document_id == document_id,
        DocumentVersion.owner_id == owner,
        or_(DocumentVersion.state.in_(["uploaded", "revoked"]), DocumentVersion.published_at.is_not(None)),
    ).order_by(DocumentVersion.version.desc()).limit(1)
    return db.scalar(query.with_for_update() if lock else query)


class DocumentLifecycleRepository:
    def require_document_lifecycle(self) -> None:
        if not self.settings.document_lifecycle_enabled:
            raise CoworkerError("document_lifecycle_unavailable", "Document history and Trash are not enabled in this workspace.", 409)

    def _owned_document(self, db: Session, owner: str, document_id: str, *, allow_trash: bool = False) -> Document:
        document = db.scalar(select(Document).where(
            Document.id == document_id, Document.owner_id == owner,
        ).with_for_update())
        if document is None or document.deleted and (not allow_trash or document.trashed_at is None):
            raise unavailable()
        return document

    def _require_document_idle(self, db: Session, owner: str, document_id: str, *, include_agents: bool = True) -> None:
        ids = set(db.scalars(select(DocumentVersion.id).where(
            DocumentVersion.document_id == document_id, DocumentVersion.owner_id == owner,
        )))
        terminal = {"completed", "failed", "cancelled", "needs_input"}
        readers = [(Task, terminal)]
        if include_agents:
            readers.append((AgentRun, terminal | {"blocked"}))
        for model, finished in readers:
            active = db.scalars(select(model).where(model.owner_id == owner, model.state.not_in(finished)))
            if any(ids.intersection(row.input_versions or ()) for row in active):
                raise CoworkerError("document_in_use", "This source is used by active work. Finish or cancel that work before removing it.", 409)

    def _version_dto(self, document: Document, version: DocumentVersion, current: DocumentVersion | None) -> dict:
        value = self._document_dto(document, version)
        value.update(
            created_at=aware(version.created_at or document.created_at).isoformat(),
            current_version=version.id == current.id if current else False,
            restorable=version.state == "uploaded" and aware(version.expires_at) > utcnow(),
        )
        return value

    def list_document_versions(self, owner: str, document_id: str) -> dict:
        self.require_document_lifecycle()
        with self.sessions() as db:
            document = self._owned_document(db, owner, document_id, allow_trash=True)
            current = current_document_version(db, document_id, owner)
            versions = db.scalars(select(DocumentVersion).where(
                DocumentVersion.document_id == document_id, DocumentVersion.owner_id == owner,
            ).order_by(DocumentVersion.version.desc()).limit(MAX_DOCUMENT_VERSIONS))
            return {"document_id": document_id, "versions": [self._version_dto(document, version, current) for version in versions]}

    def create_document_version(self, owner: str, document_id: str, request: DocumentVersionCreate, idempotency_key: str, *, restored_from_version_id: str | None = None) -> dict:
        self.require_document_lifecycle()
        version_id = str(uuid5(NAMESPACE_URL, f"shuddho:document-version:{owner}:{document_id}:{idempotency_key}"))
        try:
            return self._create_document_version_once(owner, document_id, request, version_id, restored_from_version_id)
        except IntegrityError:
            # PostgreSQL serializes with the owner lock; SQLite may observe the
            # same deterministic insert first. Only retry that exact identity.
            with self.sessions() as db:
                if db.get(DocumentVersion, version_id) is None:
                    raise
            return self._create_document_version_once(owner, document_id, request, version_id, restored_from_version_id)

    def _create_document_version_once(self, owner: str, document_id: str, request: DocumentVersionCreate, version_id: str, source_id: str | None) -> dict:
        fingerprint = hashlib.sha256(json.dumps({
            **request.model_dump(mode="json"), "restored_from_version_id": source_id,
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with self.sessions.begin() as db:
            account = self._account(db, owner)
            document = self._owned_document(db, owner, document_id)
            current = current_document_version(db, document_id, owner)
            existing = db.get(DocumentVersion, version_id)
            if existing is not None:
                if existing.owner_id != owner or existing.document_id != document_id or existing.operation_fingerprint != fingerprint:
                    raise CoworkerError("idempotency_conflict", "This request key already belongs to a different version operation.", 409)
                require_available(existing)
                # Successful response-lost replay is allowed after later
                # revisions; it returns this exact result without republishing.
                if existing.state != "uploaded" and (current is None or current.id != existing.base_version_id):
                    raise version_conflict()
                return self._version_dto(document, existing, current)
            if current is None or current.id != str(request.expected_version_id):
                raise version_conflict()
            require_available(current)
            if current.state != "uploaded":
                raise version_conflict()
            if document.filename != request.filename:
                raise CoworkerError("document_filename_conflict", "Save a version with this document's existing filename.", 409)
            if current.kind in {"csv", "xlsx", "pptx"} and not self.settings.artifact_services_enabled:
                raise CoworkerError("service_unavailable", "Spreadsheet and presentation uploads are not available yet.", 409)
            require_work_access(db, self.settings, owner, operation="document.create")
            if request.byte_size > self.settings.max_upload_bytes or account.storage_bytes + request.byte_size > self.settings.max_account_bytes:
                raise CoworkerError("storage_limit", "Your workspace has reached its file storage limit.", 429)
            pending = db.scalar(select(DocumentVersion.id).where(
                DocumentVersion.document_id == document_id, DocumentVersion.owner_id == owner,
                DocumentVersion.state == "awaiting_upload", DocumentVersion.expires_at > utcnow(),
            ).limit(1))
            if pending:
                raise CoworkerError("document_version_pending", "Another save is still uploading. Finish that save or wait for its upload reservation to expire.", 409)
            count, maximum = db.execute(select(func.count(), func.max(DocumentVersion.version)).where(
                DocumentVersion.document_id == document_id, DocumentVersion.owner_id == owner,
            )).one()
            if count >= MAX_DOCUMENT_VERSIONS:
                raise CoworkerError("document_version_limit", "This document has reached its version limit. Save a separate copy to continue.", 429)
            expires_at = utcnow() + timedelta(hours=1)
            if source_id:
                source = db.scalar(select(DocumentVersion).where(
                    DocumentVersion.id == source_id, DocumentVersion.document_id == document_id, DocumentVersion.owner_id == owner,
                ))
                if source is None:
                    raise unavailable()
                require_available(source)
                if source.state != "uploaded" or source.sha256 != request.sha256 or source.byte_size != request.byte_size:
                    raise version_conflict()
                # Restoration copies verified retained bytes, not a new upload
                # by the owner, and cannot renew their retention window.
                expires_at = source.expires_at
            version = DocumentVersion(
                id=version_id, document_id=document_id, owner_id=owner, version=maximum + 1,
                kind=current.kind, byte_size=request.byte_size, sha256=request.sha256,
                object_key=f"{owner}/inputs/{version_id}/{request.sha256}",
                expires_at=expires_at, base_version_id=current.id,
                restored_from_version_id=source_id, operation_fingerprint=fingerprint,
            )
            db.add(version)
            account.storage_bytes += request.byte_size
            self._audit(db, owner, document_id, "document_version_initialized")
            db.flush()
            return self._version_dto(document, version, current)

    def prepare_document_version_restore(self, owner: str, document_id: str, source_id: str, expected_version_id: str, idempotency_key: str) -> dict:
        self.require_document_lifecycle()
        source = self.get_upload(owner, document_id, source_id)
        if source["state"] != "uploaded":
            raise CoworkerError("upload_incomplete", "This version upload has not completed.", 409)
        request = DocumentVersionCreate(
            filename=source["filename"], byte_size=source["byte_size"], sha256=source["sha256"],
            expected_version_id=expected_version_id,
        )
        version = self.create_document_version(owner, document_id, request, idempotency_key, restored_from_version_id=source_id)
        return {"version": self.get_upload(owner, document_id, version["version_id"]), "source": source}

    def list_trashed_documents(self, owner: str) -> dict:
        self.require_document_lifecycle()
        with self.sessions() as db:
            documents = db.scalars(select(Document).where(
                Document.owner_id == owner, Document.deleted.is_(True), Document.trashed_at.is_not(None),
            ).order_by(Document.trashed_at.desc()).limit(100))
            result = []
            for document in documents:
                current = current_document_version(db, document.id, owner)
                if current is not None:
                    result.append(self._version_dto(document, current, current))
            return {"documents": result}

    def transition_document(self, owner: str, document_id: str, request: DocumentTransition, idempotency_key: str, *, restore: bool = False) -> dict:
        self.require_document_lifecycle()
        receipt_id = str(uuid5(NAMESPACE_URL, f"shuddho:document-lifecycle:{owner}:{document_id}:{idempotency_key}"))
        try:
            return self._transition_document_once(owner, document_id, request, receipt_id, restore)
        except IntegrityError:
            with self.sessions() as db:
                if db.get(DocumentLifecycleReceipt, receipt_id) is None:
                    raise
            return self._transition_document_once(owner, document_id, request, receipt_id, restore)

    def _transition_document_once(self, owner: str, document_id: str, request: DocumentTransition, receipt_id: str, restore: bool) -> dict:
        operation = "restore" if restore else "trash"
        fingerprint = hashlib.sha256(json.dumps({
            **request.model_dump(mode="json"), "operation": operation,
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with self.sessions.begin() as db:
            self._account(db, owner)
            document = self._owned_document(db, owner, document_id, allow_trash=True)
            current = current_document_version(db, document_id, owner)
            receipt = db.get(DocumentLifecycleReceipt, receipt_id)
            if receipt is not None:
                if receipt.owner_id != owner or receipt.document_id != document_id or receipt.fingerprint != fingerprint:
                    raise CoworkerError("idempotency_conflict", "This request key already belongs to a different document operation.", 409)
                if document.lifecycle_revision != receipt.revision:
                    raise version_conflict()
                return self._version_dto(document, current, current)
            if current is None or current.id != str(request.expected_version_id) or document.lifecycle_revision != request.expected_revision:
                raise version_conflict()
            self._require_document_idle(db, owner, document_id)
            if restore:
                if not document.deleted or document.trashed_at is None:
                    raise version_conflict()
                require_available(current)
                if current.state != "uploaded":
                    raise version_conflict()
                count = db.scalar(select(func.count()).select_from(Document).where(Document.owner_id == owner, Document.deleted.is_(False)))
                if count >= 100:
                    raise CoworkerError("document_limit", "Your workspace has 100 source files. Move one to Trash before restoring another.", 429)
                document.deleted = False
                document.trashed_at = None
            else:
                if document.deleted:
                    raise version_conflict()
                document.deleted = True
                document.trashed_at = utcnow()
            # Deliberately leave every version's state, bytes and expiry alone.
            document.lifecycle_revision += 1
            db.add(DocumentLifecycleReceipt(
                id=receipt_id, document_id=document_id, owner_id=owner,
                fingerprint=fingerprint, operation=operation, revision=document.lifecycle_revision,
            ))
            self._audit(db, owner, document_id, f"document_{operation}")
            return self._version_dto(document, current, current)
