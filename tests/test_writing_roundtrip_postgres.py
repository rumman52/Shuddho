"""Keyed Writing uploads serialize on the existing PostgreSQL owner lock."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import os
from threading import Barrier

import pytest

pytest.importorskip("sqlalchemy")
pytestmark = [pytest.mark.coworker_integration, pytest.mark.skipif(
    not os.getenv("SHUDDHO_TEST_POSTGRES_URL"), reason="Dedicated PostgreSQL test database required",
)]

from sqlalchemy import func, select

from test_coworker_postgres import owner, repository
from services.coworker.errors import CoworkerError
from services.coworker.document_lifecycle_schemas import DocumentTransition, DocumentVersionCreate
from services.coworker.models import Account, AuditEvent, Document, DocumentLifecycleReceipt, DocumentVersion
from services.coworker.schemas import UploadRequest


def test_concurrent_identical_upload_initializations_allocate_one_private_version(repository):
    owner_id = owner(repository)
    body = "Concurrent বাংলা copy".encode()
    request = UploadRequest(filename="same-edit.txt", byte_size=len(body), sha256=hashlib.sha256(body).hexdigest())
    barrier = Barrier(6)

    def initialize(_):
        barrier.wait(timeout=10)
        return repository.create_upload(owner_id, request, "same-writing-attempt")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(initialize, range(6)))
    assert len({item["id"] for item in results}) == 1
    assert len({item["version_id"] for item in results}) == 1
    with repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.owner_id == owner_id)) == 1
        assert db.scalar(select(func.count()).select_from(DocumentVersion).where(DocumentVersion.owner_id == owner_id)) == 1
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.owner_id == owner_id, AuditEvent.action == "upload_initialized")) == 1
        assert db.get(Account, owner_id).storage_bytes == len(body)


def test_concurrent_different_upload_bindings_conflict_without_a_second_charge(repository):
    owner_id = owner(repository)
    barrier = Barrier(2)

    def initialize(text):
        body = text.encode()
        request = UploadRequest(filename="changed-edit.txt", byte_size=len(body), sha256=hashlib.sha256(body).hexdigest())
        barrier.wait(timeout=10)
        try:
            return repository.create_upload(owner_id, request, "conflicting-writing-attempt")
        except CoworkerError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(initialize, ["original", "changed contents"]))
    accepted = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, CoworkerError)]
    assert len(accepted) == len(conflicts) == 1
    assert conflicts[0].code == "idempotency_conflict"
    with repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.owner_id == owner_id)) == 1
        assert db.get(Account, owner_id).storage_bytes == accepted[0]["byte_size"]


def lifecycle_document(repository):
    repository.settings = replace(repository.settings, document_lifecycle_enabled=True)
    owner_id = owner(repository)
    body = b"original saved document"
    item = repository.create_upload(owner_id, UploadRequest(
        filename="draft.txt", byte_size=len(body), sha256=hashlib.sha256(body).hexdigest(),
    ), "lifecycle-original")
    return owner_id, repository.finish_upload(owner_id, item["id"])


def test_concurrent_version_save_retries_publish_one_identity_and_charge_once(repository):
    owner_id, first = lifecycle_document(repository)
    body = "Concurrent বাংলা revision".encode()
    request = DocumentVersionCreate(filename="draft.txt", byte_size=len(body),
                                    sha256=hashlib.sha256(body).hexdigest(), expected_version_id=first["version_id"])
    barrier = Barrier(6)

    def initialize(_):
        barrier.wait(timeout=10)
        return repository.create_document_version(owner_id, first["id"], request, "same-revision-attempt")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(initialize, range(6)))
    identities = {item["version_id"] for item in results}
    assert len(identities) == 1
    version_id = identities.pop()
    finish_barrier = Barrier(6)

    def finish(_):
        finish_barrier.wait(timeout=10)
        return repository.finish_upload(owner_id, first["id"], version_id)

    with ThreadPoolExecutor(max_workers=6) as pool:
        published = list(pool.map(finish, range(6)))
    assert {item["revision"] for item in published} == {first["revision"] + 1}
    replay = repository.create_document_version(owner_id, first["id"], request, "same-revision-attempt")
    assert replay["version_id"] == version_id and replay["state"] == "uploaded"
    with repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion).where(DocumentVersion.document_id == first["id"])) == 2
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.resource_id == first["id"], AuditEvent.action == "document_version_initialized")) == 1
        assert db.get(Account, owner_id).storage_bytes == first["byte_size"] + len(body)


def test_competing_revision_saves_cannot_replace_the_same_expected_base(repository):
    owner_id, first = lifecycle_document(repository)
    barrier = Barrier(2)

    def initialize(value):
        body = value.encode()
        request = DocumentVersionCreate(filename="draft.txt", byte_size=len(body),
                                        sha256=hashlib.sha256(body).hexdigest(), expected_version_id=first["version_id"])
        barrier.wait(timeout=10)
        try:
            return repository.create_document_version(owner_id, first["id"], request, "revision-" + value)
        except CoworkerError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(initialize, ["writer-one", "writer-two"]))
    accepted = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, CoworkerError)]
    assert len(accepted) == len(conflicts) == 1
    assert conflicts[0].code == "document_version_pending"
    assert repository.get_upload(owner_id, first["id"])["version_id"] == first["version_id"]
    with repository.sessions() as db:
        assert db.get(Account, owner_id).storage_bytes == first["byte_size"] + accepted[0]["byte_size"]


def test_concurrent_trash_restore_retries_preserve_expiry_and_one_receipt_each(repository):
    owner_id, first = lifecycle_document(repository)

    def concurrent_transition(item, key, *, restore=False):
        barrier = Barrier(6)
        request = DocumentTransition(expected_version_id=item["version_id"], expected_revision=item["revision"])

        def change(_):
            barrier.wait(timeout=10)
            return repository.transition_document(owner_id, first["id"], request, key, restore=restore)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(change, range(6)))
        assert all(result == results[0] for result in results)
        return results[0]

    trashed = concurrent_transition(first, "one-trash-operation")
    restored = concurrent_transition(trashed, "one-restore-operation", restore=True)
    assert restored["expires_at"] == trashed["expires_at"] == first["expires_at"]
    assert restored["revision"] == first["revision"] + 2
    assert restored["trashed_at"] is None
    with repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentLifecycleReceipt).where(DocumentLifecycleReceipt.document_id == first["id"])) == 2
        assert db.get(Account, owner_id).storage_bytes == first["byte_size"]
