"""Owner isolation, exact-version saving, retry safety and retained-byte lifecycle."""
from __future__ import annotations

import hashlib
import shutil
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta, timezone
from uuid import uuid4

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("temporalio")

from alembic import command
from sqlalchemy import MetaData, Table, create_engine, func, select

from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.document_lifecycle_schemas import DocumentTransition, DocumentVersionCreate
from services.coworker.automation_schemas import AutomationCreate
from services.coworker.errors import CoworkerError
from services.coworker.goal_schemas import GoalCreate
from services.coworker.migrate import migration_config, upgrade
from services.coworker.models import Account, AccountEntitlement, AgentRun, Document, DocumentLifecycleReceipt, DocumentVersion, Task, utcnow
from services.coworker.schemas import TaskCreate, UploadRequest
from services.coworker.project_schemas import ProjectCreate, ProjectLink
from test_coworker import ISSUER, account, signed_client


@pytest.fixture(scope="module")
def lifecycle_database(tmp_path_factory):
    path = tmp_path_factory.mktemp("document-lifecycle-schema") / "template.sqlite3"
    upgrade(f"sqlite:///{path}")
    return path


@pytest.fixture
def container(tmp_path, lifecycle_database):
    path = tmp_path / "workspace.sqlite3"
    shutil.copyfile(lifecycle_database, path)
    settings = Settings(database_url=f"sqlite:///{path}", auth_issuer=ISSUER,
                        environment="development", storage_backend="local", local_storage_path=tmp_path / "objects")
    result = Container.create(settings)
    yield result
    result.repository.sessions.kw["bind"].dispose()


def enable(container):
    settings = replace(container.settings, document_lifecycle_enabled=True)
    container.settings = container.repository.settings = settings


def upload(container, body=b"First retained draft", subject="alice"):
    owner = account(container, subject)
    item = container.repository.create_upload(owner, UploadRequest(
        filename="draft.txt", byte_size=len(body), sha256=hashlib.sha256(body).hexdigest(),
    ), "initial-" + str(uuid4()))
    stored = container.repository.get_upload(owner, item["id"])
    container.storage.put(stored["object_key"], body, "text/plain")
    return owner, container.repository.finish_upload(owner, item["id"])


def append(container, owner, previous, body=b"Second retained draft", key="save-second-version"):
    request = DocumentVersionCreate(
        filename=previous["filename"], byte_size=len(body), sha256=hashlib.sha256(body).hexdigest(),
        expected_version_id=previous["version_id"],
    )
    pending = container.repository.create_document_version(owner, previous["id"], request, key)
    stored = container.repository.get_upload(owner, previous["id"], pending["version_id"])
    container.storage.put(stored["object_key"], body, "text/plain")
    return container.repository.finish_upload(owner, previous["id"], pending["version_id"]), request


def transition(item):
    return DocumentTransition(expected_version_id=item["version_id"], expected_revision=item["revision"])


def test_lifecycle_default_off_and_opt_in_capability(container, signed_client):
    owner, first = upload(container)
    client, headers = signed_client
    assert client.get(f"/api/v1/documents/{first['id']}/versions", headers=headers()).status_code == 409
    assert client.get("/api/v1/documents/trash", headers=headers()).status_code == 409
    enable(container)
    flags = client.get("/api/v1/runtime-manifest?editor_route_support=true", headers=headers()).json()["editor_route_support"]
    assert flags["document_versions"] is True and flags["document_trash"] is True
    assert container.repository.get_upload(owner, first["id"])["version_id"] == first["version_id"]


def test_append_retains_identity_and_exact_retry_binding(container, signed_client, monkeypatch):
    enable(container)
    owner, first = upload(container)
    second, request = append(container, owner, first)
    replay = container.repository.create_document_version(owner, first["id"], request, "save-second-version")
    assert replay["version_id"] == second["version_id"]
    assert replay["state"] == "uploaded"
    current = container.repository.list_documents(owner)
    assert len(current) == 1 and current[0]["version_id"] == second["version_id"]
    history = container.repository.list_document_versions(owner, first["id"])["versions"]
    assert [row["version"] for row in history] == [2, 1]
    assert [row["current_version"] for row in history] == [True, False]
    assert all(row["restorable"] for row in history)
    assert all("object_key" not in row and "operation_fingerprint" not in row for row in history)
    with pytest.raises(CoworkerError, match="request key"):
        container.repository.create_document_version(owner, first["id"], request.model_copy(update={"sha256": "0" * 64}), "save-second-version")
    with pytest.raises(CoworkerError) as stale:
        container.repository.create_document_version(owner, first["id"], request, "another-save-key")
    assert stale.value.code == "document_version_conflict"
    client, headers = signed_client
    def unexpected_write(*_args):
        pytest.fail("A response-lost PUT retry must not write the object twice")
    monkeypatch.setattr(container.storage, "put", unexpected_write)
    retry = client.put(f"/api/v1/documents/{first['id']}/versions/{second['version_id']}/content", content=b"Second retained draft", headers=headers())
    assert retry.status_code == 200
    assert retry.json()["version_id"] == second["version_id"]
    initial_retry = client.put(f"/api/v1/documents/{first['id']}/content", content=b"First retained draft", headers=headers())
    assert initial_retry.status_code == 200 and initial_retry.json()["version_id"] == first["version_id"]
    assert initial_retry.json()["current_version"] is False
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 2
        assert db.get(Account, owner).storage_bytes == len(b"First retained draftSecond retained draft")


def test_restore_history_creates_verified_revision_and_preserves_expiry(container, signed_client, monkeypatch):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    client, headers = signed_client
    url = f"/api/v1/documents/{first['id']}/versions/{first['version_id']}/restore"
    response = client.post(url, json={"expected_version_id": second["version_id"]}, headers=headers() | {"Idempotency-Key": "restore-first-version"})
    assert response.status_code == 201, response.text
    restored = response.json()
    assert restored["version"] == 3 and restored["version_id"] not in {first["version_id"], second["version_id"]}
    assert restored["expires_at"] == first["expires_at"]
    assert client.get(f"/api/v1/documents/{first['id']}/content", headers=headers()).content == b"First retained draft"
    monkeypatch.setattr(container.storage, "put", lambda *_args: pytest.fail("Restore retry rewrote verified bytes"))
    retry = client.post(url, json={"expected_version_id": second["version_id"]}, headers=headers() | {"Idempotency-Key": "restore-first-version"})
    assert retry.status_code == 201 and retry.json()["version_id"] == restored["version_id"]
    assert "object_key" not in retry.text


def test_version_upload_api_checks_bytes_before_publishing(container, signed_client):
    enable(container)
    owner, first = upload(container)
    client, headers = signed_client
    body = "পরিবর্তিত নথি".encode()
    request = {"filename": "draft.txt", "byte_size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "expected_version_id": first["version_id"]}
    url = f"/api/v1/documents/{first['id']}/versions"
    assert client.post(url, json=request, headers=headers()).status_code == 422
    pending = client.post(url, json=request, headers=headers() | {"Idempotency-Key": "save-api-bangla-version"})
    assert pending.status_code == 201 and pending.json()["state"] == "awaiting_upload"
    content_url = url + f"/{pending.json()['version_id']}/content"
    mismatch = client.put(content_url, content=b"x" * len(body), headers=headers())
    assert mismatch.status_code == 409
    assert container.repository.get_upload(owner, first["id"])["version_id"] == first["version_id"]
    completed = client.put(content_url, content=body, headers=headers())
    assert completed.status_code == 200 and completed.json()["version"] == 2
    assert completed.json()["current_version"] is True
    assert client.get(content_url, headers=headers()).content == body


def test_restore_cannot_extend_source_expiry_shortened_during_copy(container, signed_client, monkeypatch):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    client, headers = signed_client
    original_put = container.storage.put
    expires_at = utcnow() + timedelta(minutes=5)
    def shorten_during_copy(key, body, content_type):
        original_put(key, body, content_type)
        with container.repository.sessions.begin() as db:
            db.get(DocumentVersion, first["version_id"]).expires_at = expires_at
    monkeypatch.setattr(container.storage, "put", shorten_during_copy)
    restored = client.post(f"/api/v1/documents/{first['id']}/versions/{first['version_id']}/restore", json={"expected_version_id": second["version_id"]}, headers=headers() | {"Idempotency-Key": "restore-expiry-race"})
    assert restored.status_code == 201, restored.text
    assert restored.json()["expires_at"] == expires_at.isoformat()


def test_trash_is_owner_scoped_reversible_and_blocks_reads_and_dispatch(container, signed_client):
    enable(container)
    owner, first = upload(container)
    client, headers = signed_client
    body = transition(first).model_dump(mode="json")
    url = f"/api/v1/documents/{first['id']}"
    trash = client.post(url + "/trash", json=body, headers=headers() | {"Idempotency-Key": "trash-first-draft"})
    assert trash.status_code == 200, trash.text
    trashed = trash.json()
    assert trashed["trashed_at"] and trashed["expires_at"] == first["expires_at"]
    assert client.post(url + "/trash", json=body, headers=headers() | {"Idempotency-Key": "trash-first-draft"}).json() == trashed
    assert client.get(url, headers=headers()).status_code == 404
    assert client.get(url + "/content", headers=headers()).status_code == 404
    assert client.get(url + f"/versions/{first['version_id']}/content", headers=headers()).status_code == 404
    assert client.get(url + "/versions", headers=headers()).status_code == 200  # owned metadata only
    assert client.get(url + "/versions", headers=headers("bob")).status_code == 404
    assert client.get("/api/v1/documents", headers=headers()).json() == {"documents": []}
    assert client.get("/api/v1/documents/trash", headers=headers("bob")).json() == {"documents": []}
    assert client.get("/api/v1/documents/trash", headers=headers()).json()["documents"][0]["id"] == first["id"]
    with pytest.raises(CoworkerError) as dispatch:
        container.repository.create_task(owner, TaskCreate(instruction="Review this document", document_ids=[first["id"]]), "trashed-dispatch")
    assert dispatch.value.status_code == 404
    restored = client.post(url + "/restore", json=transition(trashed).model_dump(mode="json"), headers=headers() | {"Idempotency-Key": "restore-trashed-draft"})
    assert restored.status_code == 200 and restored.json()["trashed_at"] is None
    assert restored.json()["expires_at"] == first["expires_at"]
    assert client.get(url + "/content", headers=headers()).content == b"First retained draft"
    assert client.post(url + "/trash", json=body, headers=headers() | {"Idempotency-Key": "trash-first-draft"}).status_code == 409


def test_trash_active_task_guard_and_new_task_pins_latest(container):
    enable(container)
    owner, first = upload(container)
    task, _ = container.repository.create_task(owner, TaskCreate(instruction="Review document", document_ids=[first["id"]]), "task-uses-first")
    second, _ = append(container, owner, first)
    with container.repository.sessions() as db:
        assert db.get(Task, task["id"]).input_versions == [first["version_id"]]
    with pytest.raises(CoworkerError) as busy:
        container.repository.transition_document(owner, first["id"], transition(second), "trash-active-task")
    assert busy.value.code == "document_in_use"
    container.repository.cancel(owner, task["id"])
    next_task, _ = container.repository.create_task(owner, TaskCreate(instruction="Review latest document", document_ids=[first["id"]]), "task-uses-second")
    with container.repository.sessions() as db:
        assert db.get(Task, next_task["id"]).input_versions == [second["version_id"]]


def test_active_agent_blocks_trash_but_permanent_delete_preserves_revocation(container):
    enable(container)
    owner, first = upload(container)
    run_id = str(uuid4())
    with container.repository.sessions.begin() as db:
        document = db.get(Document, first["id"])
        db.add(AgentRun(id=run_id, owner_id=owner, workspace_id=document.workspace_id,
                        idempotency_key="active-document-agent", fingerprint="b" * 64,
                        goal="Review the selected draft", output_language="en",
                        input_versions=[first["version_id"]], deadline_at=utcnow() + timedelta(minutes=10)))
    with pytest.raises(CoworkerError) as busy:
        container.repository.transition_document(owner, first["id"], transition(first), "trash-active-agent")
    assert busy.value.code == "document_in_use"
    assert container.repository.delete_document(owner, first["id"])["state"] == "deleted"
    with pytest.raises(CoworkerError) as revoked:
        container.repository.get_upload(owner, first["id"])
    assert revoked.value.status_code == 404
    with container.repository.sessions() as db:
        assert db.get(AgentRun, run_id).state == "queued"


def test_entitlement_checked_for_new_versions_but_owned_trash_restore_still_available(container):
    enable(container)
    owner, first = upload(container)
    settings = replace(container.settings, access_policy_enabled=True, entitlement_source="test-authority", entitlement_source_version="v1")
    container.settings = container.repository.settings = settings
    with container.repository.sessions.begin() as db:
        db.add(AccountEntitlement(owner_id=owner, tier="FREE", source="test-authority", source_version="v1",
                                  revision="free-v1", sequence=1, observed_at=utcnow(), expires_at=utcnow() + timedelta(minutes=1)))
    request = DocumentVersionCreate(filename="draft.txt", byte_size=5, sha256=hashlib.sha256(b"later").hexdigest(), expected_version_id=first["version_id"])
    with pytest.raises(CoworkerError) as free:
        container.repository.create_document_version(owner, first["id"], request, "blocked-free-version")
    assert free.value.code == "paid_access_required"
    trashed = container.repository.transition_document(owner, first["id"], transition(first), "trash-after-downgrade")
    restored = container.repository.transition_document(owner, first["id"], transition(trashed), "restore-after-downgrade", restore=True)
    assert restored["version_id"] == first["version_id"] and restored["expires_at"] == first["expires_at"]


def test_pending_save_cannot_publish_after_another_writer_changes_current_version(container):
    enable(container)
    owner, first = upload(container)
    request = DocumentVersionCreate(filename="draft.txt", byte_size=5, sha256=hashlib.sha256(b"later").hexdigest(), expected_version_id=first["version_id"])
    pending = container.repository.create_document_version(owner, first["id"], request, "pending-stale-edit")
    # Existing writers such as Fly use the same DocumentVersion lineage.
    with container.repository.sessions.begin() as db:
        previous = db.get(DocumentVersion, first["version_id"])
        db.add(DocumentVersion(id=str(uuid4()), document_id=first["id"], owner_id=owner,
                               version=3, kind="txt", byte_size=3, sha256="c" * 64,
                               object_key="synthetic/external-write", state="uploaded", expires_at=previous.expires_at))
    with pytest.raises(CoworkerError) as changed:
        container.repository.finish_upload(owner, first["id"], pending["version_id"])
    assert changed.value.code == "document_version_conflict"
    with container.repository.sessions() as db:
        assert db.get(DocumentVersion, pending["version_id"]).state == "awaiting_upload"


def project_briefing_scope(container, owner, document):
    settings = replace(container.settings, projects_enabled=True, conversations_enabled=True, personal_goals_enabled=True,
                       agent_runtime_enabled=True, automations_enabled=True, work_services_enabled=True,
                       intelligent_planner_enabled=True, agent_runtime_v3_enabled=True,
                       context_retrieval_enabled=True)
    settings.validate()
    for service in (container, container.repository, container.projects, container.goals,
                    container.agent, container.automations, container.notifications, container.context):
        service.settings = settings
    project, _ = container.projects.create(owner, ProjectCreate(name="Versioned project"), "version-project")
    container.projects.link(owner, project["id"], ProjectLink(expected_revision=project["revision"],
                            resource_type="document", resource_id=document["id"]))
    goal_request = GoalCreate(objective="Prepare a briefing from the reviewed project draft.",
                              project_id=project["id"],
                              authorized_resources=[{"kind": "document", "reference": document["id"]}])
    return goal_request


def create_briefing(container, owner, goal_request):
    goal, _ = container.goals.create(owner, goal_request, "versioned-project-goal")
    automation, _ = container.automations.create(owner, AutomationCreate(
        goal_id=goal["id"], goal_revision=goal["revision"], run_profile="briefing",
        schedule={"kind": "daily", "hour": 8, "minute": 30, "weekdays": []},
        expires_at=utcnow() + timedelta(days=1),
    ), "versioned-project-briefing")
    return automation


@pytest.mark.parametrize("pending_state", ["awaiting_upload", "expired"])
def test_project_goals_and_briefings_keep_published_source_during_unfinished_edit(container, pending_state):
    enable(container)
    owner, first = upload(container)
    request = DocumentVersionCreate(filename="draft.txt", byte_size=5, sha256=hashlib.sha256(b"later").hexdigest(), expected_version_id=first["version_id"])
    pending = container.repository.create_document_version(owner, first["id"], request, "project-pending-edit")
    if pending_state == "expired":
        with container.repository.sessions.begin() as db:
            version = db.get(DocumentVersion, pending["version_id"])
            version.state = "expired"
            version.expires_at = utcnow() - timedelta(minutes=3)
    goal_request = project_briefing_scope(container, owner, first)
    automation = create_briefing(container, owner, goal_request)
    occurrence = container.automations.accept_occurrence(automation["id"], automation["revision"], utcnow())
    assert occurrence["state"] == "accepted", occurrence
    with container.repository.sessions() as db:
        assert db.get(AgentRun, occurrence["run_id"]).input_versions == [first["version_id"]]


@pytest.mark.parametrize("state", ["expired", "revoked", "purged"])
def test_project_goals_and_briefings_never_fall_back_from_unavailable_published_latest(container, state):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    goal_request = project_briefing_scope(container, owner, second)
    automation = create_briefing(container, owner, goal_request)
    with container.repository.sessions.begin() as db:
        db.get(DocumentVersion, second["version_id"]).state = state
    with pytest.raises(CoworkerError) as unavailable:
        container.goals.create(owner, goal_request, "goal-after-publication-loss")
    assert unavailable.value.code == "project_document_unavailable"
    occurrence = container.automations.accept_occurrence(automation["id"], automation["revision"], utcnow())
    assert occurrence["state"] == "blocked" and occurrence["run_id"] is None
    assert occurrence["reason"] == "project_document_unavailable"


def test_fly_publication_updates_document_history_and_cannot_fall_back_after_purge(container):
    from test_fly_repository_coding import _approve, _fly_proposal, _fly_workspace

    enable(container)
    owner, project_id, original = _fly_workspace(container)
    source = container.repository.get_upload(owner, original["files"][0]["document_id"])
    proposal = _fly_proposal(container, owner, project_id)
    _approve(container, owner, project_id, proposal)
    applied = container.fly_code.apply(owner, project_id, proposal["id"], proposal["review_sha256"])
    current = container.repository.get_upload(owner, source["id"])
    assert current["version_id"] == applied["files"][0]["version_id"]
    assert current["revision"] == source["revision"] + 1 and current["version"] == 2
    with container.repository.sessions.begin() as db:
        version = db.get(DocumentVersion, current["version_id"])
        assert version.created_at is not None and version.published_at is not None
        version.state = "purged"
    with pytest.raises(CoworkerError) as unavailable:
        container.repository.get_upload(owner, source["id"])
    assert unavailable.value.code == "upload_expired"
    history = container.repository.list_document_versions(owner, source["id"])["versions"]
    assert history[0]["version_id"] == current["version_id"] and history[0]["current_version"] is True
    assert history[0]["restorable"] is False and history[1]["restorable"] is True


@pytest.mark.parametrize("state", ["uploaded", "revoked"])
def test_retention_preserves_publication_identity_for_markerless_older_writer(container, state):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    with container.repository.sessions.begin() as db:
        legacy = db.get(DocumentVersion, second["version_id"])
        legacy.state = state
        legacy.published_at = None
        legacy.expires_at = utcnow() - timedelta(minutes=3)
    trashed = container.repository.transition_document(owner, first["id"], transition(second), "trash-legacy-writer-source")
    keys = container.repository.expired_uploads()
    assert len(keys) == 1
    container.repository.upload_cleaned(keys[0])
    with container.repository.sessions() as db:
        latest = db.get(DocumentVersion, second["version_id"])
        assert latest.published_at is not None and latest.state == "purged"
    listed = container.repository.list_trashed_documents(owner)["documents"][0]
    assert listed["version_id"] == second["version_id"] and listed["restorable"] is False
    with pytest.raises(CoworkerError) as unavailable:
        container.repository.transition_document(owner, first["id"], transition(trashed), "restore-purged-legacy-writer", restore=True)
    assert unavailable.value.code == "upload_expired"


@pytest.mark.parametrize("state", ["expired", "revoked", "purged"])
def test_unavailable_versions_never_restored_or_downloaded(container, signed_client, state):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    with container.repository.sessions.begin() as db:
        version = db.get(DocumentVersion, first["version_id"])
        version.state = state
    client, headers = signed_client
    url = f"/api/v1/documents/{first['id']}/versions/{first['version_id']}"
    assert client.get(url + "/content", headers=headers()).status_code == 410
    assert client.post(url + "/restore", json={"expected_version_id": second["version_id"]}, headers=headers() | {"Idempotency-Key": "restore-unavailable"}).status_code == 410
    history = container.repository.list_document_versions(owner, first["id"])["versions"]
    assert history[1]["restorable"] is False
    with container.repository.sessions.begin() as db:
        db.get(DocumentVersion, second["version_id"]).state = state
    assert client.get(f"/api/v1/documents/{first['id']}/content", headers=headers()).status_code == 410


def test_foreign_document_and_version_ids_are_hidden(container, signed_client):
    enable(container)
    owner, first = upload(container)
    _, foreign = upload(container, subject="bob")
    client, headers = signed_client
    url = f"/api/v1/documents/{first['id']}"
    assert client.get(url + "/versions", headers=headers("bob")).status_code == 404
    assert client.get(url + f"/versions/{foreign['version_id']}/content", headers=headers()).status_code == 404
    assert client.post(url + f"/versions/{foreign['version_id']}/restore", json={"expected_version_id": first["version_id"]}, headers=headers() | {"Idempotency-Key": "foreign-restore-attempt"}).status_code == 404
    assert client.post(url + "/trash", json=transition(first).model_dump(mode="json"), headers=headers("bob") | {"Idempotency-Key": "foreign-trash-attempt"}).status_code == 404


def test_expired_trash_is_not_revived_and_permanent_delete_stays_permanent(container):
    enable(container)
    owner, first = upload(container)
    trashed = container.repository.transition_document(owner, first["id"], transition(first), "trash-expiring-document")
    with container.repository.sessions.begin() as db:
        db.get(DocumentVersion, first["version_id"]).expires_at = utcnow() - timedelta(minutes=3)
    assert container.repository.list_trashed_documents(owner)["documents"][0]["restorable"] is False
    with pytest.raises(CoworkerError) as expired:
        container.repository.transition_document(owner, first["id"], transition(trashed), "restore-expired-document", restore=True)
    assert expired.value.code == "upload_expired"
    keys = container.repository.expired_uploads()
    assert len(keys) == 1
    container.storage.delete(keys[0])
    container.repository.upload_cleaned(keys[0])
    with pytest.raises(CoworkerError):
        container.repository.transition_document(owner, first["id"], transition(trashed), "restore-purged-document", restore=True)
    _, second = upload(container, b"Permanent deletion")
    trashed_second = container.repository.transition_document(owner, second["id"], transition(second), "trash-second-document")
    container.repository.delete_document(owner, second["id"])
    with pytest.raises(CoworkerError) as deleted:
        container.repository.transition_document(owner, second["id"], transition(trashed_second), "restore-deleted-document", restore=True)
    assert deleted.value.status_code == 404
    assert second["id"] not in {row["id"] for row in container.repository.list_trashed_documents(owner)["documents"]}


def test_pending_revision_cleanup_preserves_document_and_trash_retention(container):
    enable(container)
    owner, first = upload(container)
    request = DocumentVersionCreate(filename="draft.txt", byte_size=5, sha256=hashlib.sha256(b"later").hexdigest(), expected_version_id=first["version_id"])
    pending = container.repository.create_document_version(owner, first["id"], request, "unfinished-version")
    with container.repository.sessions.begin() as db:
        db.get(DocumentVersion, pending["version_id"]).expires_at = utcnow() - timedelta(minutes=3)
    keys = container.repository.expired_uploads()
    assert len(keys) == 1
    assert container.repository.get_upload(owner, first["id"])["version_id"] == first["version_id"]
    container.repository.transition_document(owner, first["id"], transition(first), "trash-retained-document")
    assert container.repository.expired_uploads() == keys  # only abandoned pending object, never retained bytes
    with container.repository.sessions() as db:
        assert db.get(DocumentVersion, first["version_id"]).state == "uploaded"
        assert db.get(Account, owner).storage_bytes == len(b"First retained draft")


def test_restore_checks_storage_integrity_and_rechecks_revocation(container, signed_client, monkeypatch):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    client, headers = signed_client
    original_get = container.storage.get
    def revoke_while_reading(key, limit):
        result = original_get(key, limit)
        with container.repository.sessions.begin() as db:
            db.get(DocumentVersion, first["version_id"]).state = "revoked"
        return result
    monkeypatch.setattr(container.storage, "get", revoke_while_reading)
    restore = client.post(f"/api/v1/documents/{first['id']}/versions/{first['version_id']}/restore", json={"expected_version_id": second["version_id"]}, headers=headers() | {"Idempotency-Key": "restore-revoked-mid-read"})
    assert restore.status_code == 410
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion).where(DocumentVersion.state == "uploaded")) == 1
    monkeypatch.setattr(container.storage, "get", lambda *_args: b"corrupt source bytes")
    assert client.get(f"/api/v1/documents/{first['id']}/versions/{second['version_id']}/content", headers=headers()).status_code == 503


def test_account_erasure_removes_version_bytes_trash_and_idempotency_receipts(container):
    enable(container)
    owner, first = upload(container)
    second, _ = append(container, owner, first)
    container.repository.transition_document(owner, first["id"], transition(second), "trash-before-erasure")
    result = container.retention.erase_account(owner)
    assert result["database_erased"] is True and result["objects_deleted"] == 2
    with container.repository.sessions() as db:
        assert db.get(Account, owner) is None
        assert db.scalar(select(func.count()).select_from(Document)) == 0
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 0
        assert db.scalar(select(func.count()).select_from(DocumentLifecycleReceipt)) == 0


def test_retention_skips_account_erased_after_candidate_snapshot(container, monkeypatch):
    enable(container)
    owner, first = upload(container)
    container.repository.transition_document(owner, first["id"], transition(first), "trash-before-cleanup-race")
    with container.repository.sessions.begin() as db:
        db.get(DocumentVersion, first["version_id"]).expires_at = utcnow() - timedelta(minutes=3)
    original_sessions = container.repository.sessions
    class EraseAfterCandidateScan:
        @contextmanager
        def __call__(self):
            with original_sessions() as db:
                yield db
            container.retention.erase_account(owner)

        def begin(self):
            return original_sessions.begin()
    monkeypatch.setattr(container.repository, "sessions", EraseAfterCandidateScan())
    assert container.repository.expired_uploads() == []
    with original_sessions() as db:
        assert db.get(Account, owner) is None


def test_additive_migration_preserves_old_version_and_permanent_tombstone(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'old-lifecycle.sqlite3'}"
    command.upgrade(migration_config(database_url), "0074_chat_access_and_capacity")
    engine = create_engine(database_url)
    metadata = MetaData()
    tables = {name: Table(name, metadata, autoload_with=engine) for name in ("cw_accounts", "cw_workspaces", "cw_documents", "cw_document_versions")}
    owner, workspace, document_id, version_id = "a" * 64, str(uuid4()), str(uuid4()), str(uuid4())
    now, expiry = utcnow(), utcnow() - timedelta(minutes=1)
    with engine.begin() as db:
        db.execute(tables["cw_accounts"].insert().values(id=owner, issuer="https://identity.example.test", subject="legacy", storage_bytes=4, preferences={}, created_at=now))
        db.execute(tables["cw_workspaces"].insert().values(id=workspace, owner_id=owner, name="Legacy"))
        db.execute(tables["cw_documents"].insert().values(id=document_id, owner_id=owner, workspace_id=workspace, filename="old.txt", created_at=now, deleted=True))
        db.execute(tables["cw_document_versions"].insert().values(id=version_id, document_id=document_id, owner_id=owner, version=1, kind="txt", byte_size=4, sha256="a" * 64, object_key="legacy-private-key", state="uploaded", expires_at=expiry))
    upgrade(database_url)
    from sqlalchemy.orm import Session
    with Session(engine) as db:
        document, version = db.get(Document, document_id), db.get(DocumentVersion, version_id)
        assert document.deleted is True and document.trashed_at is None and document.lifecycle_revision == 1
        assert version.id == version_id and version.sha256 == "a" * 64 and version.state == "uploaded"
        assert version.expires_at.replace(tzinfo=expiry.tzinfo) == expiry
        assert version.created_at == document.created_at
        assert version.published_at is not None
        assert version.operation_fingerprint is None
    engine.dispose()


def test_trash_receipt_survives_timezone_change(container, monkeypatch):
    enable(container)
    owner, first = upload(container)
    # A new ORM row carries the writer's offset, while database readback may
    # return the same instant in the session timezone.
    local_now = utcnow().astimezone(timezone(timedelta(hours=6)))
    monkeypatch.setattr("services.coworker.document_lifecycle.utcnow", lambda: local_now)
    change = container.repository.transition_document
    result = change(owner, first["id"], transition(first), "trash-offset")
    assert result["trashed_at"] == local_now.astimezone(timezone.utc).isoformat()
