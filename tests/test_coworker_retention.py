from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for retention tests")
from sqlalchemy import select

from services.coworker.auth import Principal
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.migrate import upgrade
from services.coworker.models import Account, Artifact, Task
from services.coworker.schemas import TaskCreate, UploadRequest


ISSUER = "https://identity.example.test/auth/v1"


@pytest.fixture
def container(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'workspace.sqlite3'}",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        local_storage_path=tmp_path / "objects",
    )
    upgrade(settings.database_url)
    value = Container.create(settings)
    yield value
    value.repository.sessions.kw["bind"].dispose()


def owner(container, subject="retention-user"):
    principal = Principal(ISSUER, subject, int(time.time()) + 3600)
    return container.repository.ensure_account(principal)["account_id"]


def test_task_erasure_removes_rows_and_output_objects(container):
    account_id = owner(container)
    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(instruction="Create retention test output.", notes="synthetic", output_language="en"),
        "retention-task",
    )
    body = b"synthetic-output"
    key = f"{account_id}/outputs/{task['id']}/artifact.txt"
    container.storage.put(key, body, "text/plain")
    container.repository.complete(task["id"], [{
        "filename": "artifact.txt",
        "content_type": "text/plain",
        "object_key": key,
        "byte_size": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }])

    result = container.retention.erase_task(account_id, task["id"])
    assert result["database_erased"] is True
    assert result["objects_deleted"] == 1
    assert result["objects_failed"] == []
    with container.repository.sessions() as db:
        assert db.get(Task, task["id"]) is None
        assert db.scalar(select(Artifact).where(Artifact.task_id == task["id"])) is None
    with pytest.raises(FileNotFoundError):
        container.storage.get(key, 1024)


def test_account_erasure_removes_owned_rows_and_source_objects(container):
    account_id = owner(container, "erase-account")
    body = b"owned-source"
    digest = hashlib.sha256(body).hexdigest()
    upload = container.repository.create_upload(
        account_id,
        UploadRequest(filename="owned.txt", byte_size=len(body), sha256=digest),
    )
    item = container.repository.get_upload(account_id, upload["id"])
    container.storage.put(item["object_key"], body, "text/plain")
    container.repository.finish_upload(account_id, upload["id"])

    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(instruction="Synthetic task.", notes="erase me", output_language="en"),
        "erase-account-task",
    )
    container.repository.cancel(account_id, task["id"])

    result = container.retention.erase_account(account_id)
    assert result["database_erased"] is True
    assert result["objects_failed"] == []
    with container.repository.sessions() as db:
        assert db.get(Account, account_id) is None
        assert db.scalar(select(Task).where(Task.owner_id == account_id)) is None
    with pytest.raises(FileNotFoundError):
        container.storage.get(item["object_key"], 1024)


def test_live_fly_patch_is_a_retained_object_reference(container):
    from test_fly_repository_coding import _fly_proposal, _fly_workspace
    from services.coworker.models import FlyPatchProposal

    account_id, project_id, _ = _fly_workspace(container)
    proposal = _fly_proposal(container, account_id, project_id)
    with container.repository.sessions() as db:
        key = db.get(FlyPatchProposal, proposal["id"]).patch_object_key
    old_time = time.time() - 400
    os.utime(container.storage.path(key), (old_time, old_time))
    assert key in container.retention.referenced_object_keys()
    result = container.retention.cleanup_orphans(
        prefix=f"{account_id}/fly-patches/", min_age_seconds=300, dry_run=False,
    )
    assert result["candidates"] == []
    assert container.fly_code.get_proposal(account_id, project_id, proposal["id"])["changes"]


def test_account_erasure_removes_fly_rows_and_private_patch_objects(container):
    from test_fly_repository_coding import _approve, _fly_proposal, _fly_workspace
    from services.coworker.models import FlyPatchProposal, FlyPatchReview, FlyWorkspaceManifest

    account_id, project_id, _ = _fly_workspace(container)
    proposal = _fly_proposal(container, account_id, project_id)
    _approve(container, account_id, project_id, proposal)
    foreign_id = owner(container, "keep-another-owner")
    foreign_key = f"{foreign_id}/outputs/preserved.txt"
    container.storage.put(foreign_key, b"other owner", "text/plain")
    result = container.retention.erase_account(account_id)
    assert result["database_erased"] is True
    assert result["objects_failed"] == []
    with container.repository.sessions() as db:
        assert db.get(Account, account_id) is None
        for model in (FlyPatchReview, FlyPatchProposal, FlyWorkspaceManifest):
            assert db.scalar(select(model).where(model.owner_id == account_id)) is None
        assert db.get(Account, foreign_id) is not None
    assert container.storage.inventory(prefix=f"{account_id}/") == []
    assert container.storage.get(foreign_key, 1024) == b"other owner"


def test_worker_maintenance_expires_private_fly_patches_without_owner_reads(container):
    from datetime import timedelta
    from test_fly_repository_coding import _approve, _fly_proposal, _fly_workspace
    from services.coworker.models import FlyPatchProposal, FlyPatchReview
    from services.coworker.time import utcnow

    account_id, project_id, _ = _fly_workspace(container)
    proposal = _fly_proposal(container, account_id, project_id)
    _approve(container, account_id, project_id, proposal)
    with container.repository.sessions.begin() as db:
        row = db.get(FlyPatchProposal, proposal["id"])
        key = row.patch_object_key
        row.expires_at = utcnow() - timedelta(seconds=1)
    assert container.retention.cleanup_expired_code_proposals() == {"expired": 1}
    assert container.retention.cleanup_expired_code_proposals() == {"expired": 0}
    with container.repository.sessions() as db:
        row = db.get(FlyPatchProposal, proposal["id"])
        assert row.state == "expired" and row.patch_object_key == ""
        assert db.get(FlyPatchReview, proposal["id"]).revoked_at is not None
    with pytest.raises(FileNotFoundError):
        container.storage.get(key, 1_000_000)


def test_project_deletion_retires_fly_metadata_but_preserves_source_files(container):
    from test_fly_repository_coding import _approve, _fly_proposal, _fly_workspace
    from services.coworker.models import Document, DocumentVersion, FlyPatchProposal, FlyPatchReview, FlyWorkspaceManifest

    account_id, project_id, payload = _fly_workspace(container)
    proposal = _fly_proposal(container, account_id, project_id)
    _approve(container, account_id, project_id, proposal)
    with container.repository.sessions() as db:
        patch_key = db.get(FlyPatchProposal, proposal["id"]).patch_object_key
        source_key = db.get(DocumentVersion, payload["files"][0]["version_id"]).object_key
    project = container.projects.get(account_id, project_id)
    container.projects.delete(account_id, project_id, project["revision"])
    with container.repository.sessions() as db:
        for model in (FlyPatchReview, FlyPatchProposal, FlyWorkspaceManifest):
            assert db.scalar(select(model).where(model.project_id == project_id)) is None
        assert not db.get(Document, payload["files"][0]["document_id"]).deleted
        assert db.get(DocumentVersion, payload["files"][0]["version_id"]) is not None
    assert patch_key not in container.retention.referenced_object_keys()
    old_time = time.time() - 400
    for key in (patch_key, source_key):
        os.utime(container.storage.path(key), (old_time, old_time))
    result = container.retention.cleanup_orphans(prefix=f"{account_id}/", min_age_seconds=300, dry_run=False)
    assert {item["key"] for item in result["candidates"]} == {patch_key}
    assert container.storage.get(source_key, 1024) == b"value = 1\n"


def test_orphan_cleanup_is_dry_run_first_and_age_bounded(container):
    account_id = owner(container, "orphan-user")
    referenced_body = b"referenced"
    digest = hashlib.sha256(referenced_body).hexdigest()
    upload = container.repository.create_upload(
        account_id,
        UploadRequest(filename="referenced.txt", byte_size=len(referenced_body), sha256=digest),
    )
    item = container.repository.get_upload(account_id, upload["id"])
    container.storage.put(item["object_key"], referenced_body, "text/plain")
    container.repository.finish_upload(account_id, upload["id"])

    orphan = f"{account_id}/outputs/orphan/old.bin"
    recent = f"{account_id}/outputs/orphan/recent.bin"
    container.storage.put(orphan, b"old", "application/octet-stream")
    container.storage.put(recent, b"recent", "application/octet-stream")
    old_time = time.time() - 7200
    os.utime(container.storage.path(orphan), (old_time, old_time))

    preview = container.retention.cleanup_orphans(prefix=account_id, min_age_seconds=3600, dry_run=True)
    keys = {item["key"] for item in preview["candidates"]}
    assert orphan in keys
    assert recent not in keys
    assert item["object_key"] not in keys
    assert preview["deleted"] == 0

    result = container.retention.cleanup_orphans(prefix=account_id, min_age_seconds=3600, dry_run=False)
    assert result["deleted"] == 1
    assert result["failed"] == []
    with pytest.raises(FileNotFoundError):
        container.storage.get(orphan, 100)
    assert container.storage.get(recent, 100) == b"recent"
    assert container.storage.get(item["object_key"], 100) == referenced_body


@pytest.mark.parametrize("dry_run", [True, False])
def test_orphan_scan_preserves_checkpoint_committed_during_inventory(container, monkeypatch, dry_run):
    """A slow listing must not make a newly committed export look unreferenced."""
    account_id = owner(container, "checkpoint-during-inventory")
    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(instruction="Preserve recovered export.", notes="synthetic", output_language="en"),
        "checkpoint-during-inventory-task",
    )
    body = b"export awaiting checkpoint recovery"
    checkpoint_key = f"{account_id}/outputs/{task['id']}/checkpoint.txt"
    orphan_key = f"{account_id}/outputs/abandoned/orphan.txt"
    for key in (checkpoint_key, orphan_key):
        container.storage.put(key, body, "text/plain")
        old_time = time.time() - 7200
        os.utime(container.storage.path(key), (old_time, old_time))

    inventory = container.storage.inventory

    def inventory_with_committed_checkpoint(prefix=""):
        items = inventory(prefix)
        # A separate repository transaction commits while object listing is in
        # flight; no sleep or mocked database state determines this ordering.
        container.repository.save_step(task["id"], "export", {"artifacts": [{
            "filename": "checkpoint.txt", "content_type": "text/plain",
            "object_key": checkpoint_key, "byte_size": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        }]})
        return items

    monkeypatch.setattr(container.storage, "inventory", inventory_with_committed_checkpoint)
    result = container.retention.cleanup_orphans(
        prefix=f"{account_id}/", min_age_seconds=3600, dry_run=dry_run,
    )

    assert {item["key"] for item in result["candidates"]} == {orphan_key}
    assert result["deleted"] == (0 if dry_run else 1)
    assert result["failed"] == []
    assert container.repository.step(task["id"], "export")["artifacts"][0]["object_key"] == checkpoint_key
    assert container.storage.get(checkpoint_key, 1024) == body
    if dry_run:
        assert container.storage.get(orphan_key, 1024) == body
    else:
        with pytest.raises(FileNotFoundError):
            container.storage.get(orphan_key, 1024)


def _export_worker_blocked_after_put(settings, task_id, put_ready, release):
    """Child-process target: persist one blob, then wait to be SIGKILLed."""
    import asyncio

    from services.coworker.container import Container
    from services.coworker.runner import DocumentRunner

    value = Container.create(settings)
    wrapped = value.storage

    class BlockingStore:
        def put(self, key, data, content_type):
            result = wrapped.put(key, data, content_type)
            put_ready.set()
            release.wait(60)
            return result

        def __getattr__(self, name):
            return getattr(wrapped, name)

    value.storage = BlockingStore()
    try:
        # Use the production native renderer so the worker reaches the first PUT.
        asyncio.run(DocumentRunner(value).phase(task_id, "export"))
    finally:
        value.repository.sessions.kw["bind"].dispose()


def test_hard_worker_loss_after_object_put_is_reconciled_without_deleting_checkpointed_outputs(container):
    """A SIGKILL after PUT leaves an orphan; age-bounded cleanup deletes only unreferenced bytes."""
    import asyncio
    import multiprocessing
    import signal

    from test_coworker import FakeModel
    from services.coworker.runner import DocumentRunner

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("Hard worker-loss test requires POSIX fork semantics")

    account_id = owner(container, "orphan-after-worker-loss")
    task, _ = container.repository.create_task(
        account_id,
        TaskCreate(
            instruction="Create a crash-recovery report.",
            notes="This export is synthetic test data.",
            output_language="en",
        ),
        "orphan-after-worker-loss-task",
    )

    # A second, already-checkpointed object under the same owner prefix must
    # survive the sweep even when it is old enough to be an orphan candidate.
    checkpoint_task, _ = container.repository.create_task(
        account_id,
        TaskCreate(
            instruction="Preserve the durable export checkpoint.",
            notes="This object is referenced by a saved export step.",
            output_language="en",
        ),
        "checkpointed-output-preservation-task",
    )
    checkpoint_body = b"durable checkpoint output"
    checkpoint_digest = hashlib.sha256(checkpoint_body).hexdigest()
    checkpoint_key = (
        f"{account_id}/outputs/{checkpoint_task['id']}/"
        f"{checkpoint_digest}/checkpoint.txt"
    )
    container.storage.put(checkpoint_key, checkpoint_body, "text/plain")
    container.repository.save_step(checkpoint_task["id"], "export", {
        "artifacts": [{
            "filename": "checkpoint.txt",
            "content_type": "text/plain",
            "object_key": checkpoint_key,
            "byte_size": len(checkpoint_body),
            "sha256": checkpoint_digest,
        }],
    })

    runner = DocumentRunner(container, FakeModel())
    asyncio.run(runner.phase(task["id"], "extract"))
    asyncio.run(runner.phase(task["id"], "draft"))

    context = multiprocessing.get_context("fork")
    put_ready = context.Event()
    release = context.Event()
    process = context.Process(
        target=_export_worker_blocked_after_put,
        args=(container.settings, task["id"], put_ready, release),
    )
    process.start()
    try:
        assert put_ready.wait(20), "Export worker did not persist an object before the crash boundary"
        prefix = f"{account_id}/outputs/{task['id']}/"
        stored = container.storage.inventory(prefix=prefix)
        assert len(stored) == 1
        orphan_key = stored[0].key
        assert container.repository.step(task["id"], "export") is None

        # SIGKILL bypasses the export exception handler and its best-effort cleanup.
        os.kill(process.pid, signal.SIGKILL)
        process.join(10)
        assert not process.is_alive()
        assert process.exitcode == -signal.SIGKILL
        orphan_body = container.storage.get(orphan_key, 16 * 1024 * 1024)
        assert orphan_body
        assert f"/{hashlib.sha256(orphan_body).hexdigest()}/" in orphan_key
        assert hashlib.sha256(orphan_body).hexdigest() == orphan_key.split("/")[-2]

        # Simulate the object becoming eligible for the existing age-bounded sweep.
        old_time = time.time() - 7200
        os.utime(container.storage.path(orphan_key), (old_time, old_time))
        os.utime(container.storage.path(checkpoint_key), (old_time, old_time))
        preview = container.retention.cleanup_orphans(
            prefix=account_id, min_age_seconds=3600, dry_run=True,
        )
        assert {item["key"] for item in preview["candidates"]} == {orphan_key}
        assert checkpoint_key not in {item["key"] for item in preview["candidates"]}
        assert preview["deleted"] == 0

        result = container.retention.cleanup_orphans(
            prefix=account_id, min_age_seconds=3600, dry_run=False,
        )
        assert result["deleted"] == 1
        assert result["failed"] == []
        with pytest.raises(FileNotFoundError):
            container.storage.get(orphan_key, 1024)
        assert container.storage.get(checkpoint_key, 1024) == checkpoint_body
    finally:
        if process.is_alive():
            os.kill(process.pid, signal.SIGKILL)
            process.join(10)

def test_orphan_cleanup_reports_delete_failure_without_claiming_deletion(container):
    """A failed object deletion is surfaced and never counted as successful cleanup."""
    account_id = owner(container, "orphan-delete-failure")
    key = f"{account_id}/outputs/orphan/delete-fails.bin"
    body = b"preserve when deletion fails"
    container.storage.put(key, body, "application/octet-stream")
    old_time = time.time() - 7200
    os.utime(container.storage.path(key), (old_time, old_time))

    class DeleteFailingStore:
        def __init__(self, delegate):
            self.delegate = delegate

        def delete(self, object_key):
            raise OSError("injected object-store deletion failure")

        def __getattr__(self, name):
            return getattr(self.delegate, name)

    container.retention.storage = DeleteFailingStore(container.storage)
    result = container.retention.cleanup_orphans(
        prefix=account_id,
        min_age_seconds=3600,
        dry_run=False,
    )

    assert {item["key"] for item in result["candidates"]} == {key}
    assert result["deleted"] == 0
    assert result["failed"] == [key]
    assert container.storage.get(key, 1024) == body

    # A failed sweep must remain safely retryable after object-store recovery.
    container.retention.storage = container.storage
    recovered = container.retention.cleanup_orphans(
        prefix=account_id,
        min_age_seconds=3600,
        dry_run=False,
    )
    assert {item["key"] for item in recovered["candidates"]} == {key}
    assert recovered["deleted"] == 1
    assert recovered["failed"] == []
    with pytest.raises(FileNotFoundError):
        container.storage.get(key, 1024)


class _SyntheticS3Listing:
    """Deterministic paginated S3 listing; no external provider is contacted."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def list_objects_v2(self, **kwargs):
        self.calls.append(kwargs)
        token = kwargs.get("ContinuationToken")
        return self.pages[token]


def _s3_listing_store(pages):
    from services.coworker.storage import S3ObjectStore

    client = _SyntheticS3Listing(pages)
    settings = Settings(
        database_url="sqlite:///synthetic-inventory-not-used.db",
        auth_issuer=ISSUER, storage_bucket="synthetic-private-bucket",
        environment="development", storage_backend="s3",
    )
    return S3ObjectStore(settings, client=client), client


def _s3_item(key):
    from datetime import datetime, timezone
    return {"Key": key, "Size": 5, "LastModified": datetime(2026, 10, 19, tzinfo=timezone.utc)}


def test_s3_inventory_complete_multipage_listing_is_preserved():
    store, client = _s3_listing_store({
        None: {"IsTruncated": True, "NextContinuationToken": "page-two",
               "Contents": [_s3_item("owner/docs/first.txt")]},
        "page-two": {"IsTruncated": False,
                     "Contents": [_s3_item("owner/docs/second.txt")]},
    })
    items = store.inventory(prefix="owner/docs")
    assert [item.key for item in items] == [
        "owner/docs/first.txt", "owner/docs/second.txt",
    ]
    assert client.calls == [
        {"Bucket": "synthetic-private-bucket", "Prefix": "owner/docs", "MaxKeys": 1000},
        {"Bucket": "synthetic-private-bucket", "Prefix": "owner/docs",
         "MaxKeys": 1000, "ContinuationToken": "page-two"},
    ]


@pytest.mark.parametrize("bad_token", [None, "", 7])
def test_s3_inventory_incomplete_listing_fails_closed(bad_token):
    store, client = _s3_listing_store({
        None: {"IsTruncated": True, "NextContinuationToken": bad_token,
               "Contents": [_s3_item("owner/orphan.txt")]},
    })
    with pytest.raises(ValueError, match="truncated without continuation token"):
        store.inventory(prefix="owner")
    assert len(client.calls) == 1


def test_s3_inventory_repeated_token_cannot_loop_forever():
    store, client = _s3_listing_store({
        None: {"IsTruncated": True, "NextContinuationToken": "repeat",
               "Contents": [_s3_item("owner/first.txt")]},
        "repeat": {"IsTruncated": True, "NextContinuationToken": "repeat",
                   "Contents": [_s3_item("owner/second.txt")]},
    })
    with pytest.raises(ValueError, match="repeated continuation token"):
        store.inventory(prefix="owner")
    assert len(client.calls) == 2


def test_s3_inventory_duplicate_keys_cannot_inflate_cleanup_counts():
    store, client = _s3_listing_store({
        None: {"IsTruncated": True, "NextContinuationToken": "next",
               "Contents": [_s3_item("owner/once.txt")]},
        "next": {"IsTruncated": False, "Contents": [_s3_item("owner/once.txt")]},
    })
    with pytest.raises(ValueError, match="duplicate object key"):
        store.inventory(prefix="owner")
    assert len(client.calls) == 2


@pytest.mark.parametrize("bad_timestamp", [None, "not-a-timestamp"])
def test_s3_inventory_invalid_object_timestamp_fails_closed(bad_timestamp):
    row = _s3_item("owner/hidden-orphan.txt")
    row["LastModified"] = bad_timestamp
    store, client = _s3_listing_store({
        None: {"IsTruncated": False, "Contents": [row]},
    })
    with pytest.raises(ValueError, match="missing valid LastModified"):
        store.inventory(prefix="owner")
    assert len(client.calls) == 1


@pytest.mark.parametrize("bad_truncation", [None, 0, 1, "false", "true"])
def test_s3_inventory_requires_boolean_page_completion(bad_truncation):
    store, client = _s3_listing_store({
        None: {"IsTruncated": bad_truncation,
               "Contents": [_s3_item("owner/safe.txt")]},
    })
    with pytest.raises(ValueError, match="boolean IsTruncated"):
        store.inventory(prefix="owner")
    assert len(client.calls) == 1


def test_s3_inventory_foreign_prefix_never_reaches_orphan_cleanup():
    store, client = _s3_listing_store({
        None: {"IsTruncated": False, "Contents": [
            _s3_item("owner/expected.txt"),
            _s3_item("other-account/foreign.txt"),
        ]},
    })
    with pytest.raises(ValueError, match="outside requested prefix"):
        store.inventory(prefix="owner/")
    assert len(client.calls) == 1


def test_s3_inventory_second_page_foreign_prefix_rejected():
    store, client = _s3_listing_store({
        None: {"IsTruncated": True, "NextContinuationToken": "next",
               "Contents": [_s3_item("owner/valid.txt")]},
        "next": {"IsTruncated": False,
                 "Contents": [_s3_item("another-account/foreign.txt")]},
    })
    with pytest.raises(ValueError, match="outside requested prefix"):
        store.inventory(prefix="owner/")
    assert len(client.calls) == 2


@pytest.mark.parametrize("operation", ["fsync", "replace"])
@pytest.mark.parametrize("existing", [False, True])
def test_local_storage_failed_put_preserves_object_and_removes_temporary(tmp_path, monkeypatch, operation, existing):
    import errno
    from services.coworker import storage

    store = storage.LocalObjectStore(tmp_path / "objects")
    key = "owner/artifacts/report.txt"
    destination = store.path(key)
    if existing:
        store.put(key, b"original", "text/plain")

    def fail(*args, **kwargs):
        raise OSError(errno.ENOSPC, "injected storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, operation, fail)
        with pytest.raises(OSError, match="injected storage failure"):
            store.put(key, b"replacement", "text/plain")

    assert sorted(p.name for p in destination.parent.iterdir()) == ([destination.name] if existing else [])
    if existing:
        assert destination.read_bytes() == b"original"
    else:
        assert not destination.exists()
    store.put(key, b"replacement", "text/plain")
    assert destination.read_bytes() == b"replacement"
    assert sorted(p.name for p in destination.parent.iterdir()) == [destination.name]


@pytest.mark.parametrize("bad_contents", [{}, "", None, [None], ["owner/safe.txt"]])
def test_s3_inventory_rejects_invalid_contents(bad_contents):
    store, _ = _s3_listing_store({None: {"IsTruncated": False, "Contents": bad_contents}})
    with pytest.raises(ValueError):
        store.inventory()


@pytest.mark.parametrize("field,value", [
    ("Key", 123), ("Key", None), ("Key", True),
    ("Size", True), ("Size", 1.2), ("Size", "5"), ("Size", -1),
])
def test_s3_inventory_rejects_invalid_object_metadata(field, value):
    row = _s3_item("owner/safe.txt")
    row[field] = value
    store, _ = _s3_listing_store({None: {"IsTruncated": False, "Contents": [row]}})
    with pytest.raises(ValueError):
        store.inventory()


def test_s3_inventory_requires_object_size():
    row = _s3_item("owner/safe.txt")
    del row["Size"]
    store, _ = _s3_listing_store({None: {"IsTruncated": False, "Contents": [row]}})
    with pytest.raises(ValueError):
        store.inventory()


@pytest.mark.parametrize("count", [False, 0, 2, "1", 1.0])
def test_s3_inventory_rejects_inconsistent_key_count(count):
    store, _ = _s3_listing_store({None: {
        "IsTruncated": False, "Contents": [_s3_item("owner/safe.txt")], "KeyCount": count,
    }})
    with pytest.raises(ValueError):
        store.inventory()


def test_s3_inventory_valid_empty_and_zero_byte_objects():
    store, _ = _s3_listing_store({None: {"IsTruncated": False, "KeyCount": 0}})
    assert store.inventory() == []
    row = _s3_item("owner/safe.txt")
    row["Size"] = 0
    store, _ = _s3_listing_store({None: {
        "IsTruncated": False, "KeyCount": 1, "Contents": [row],
    }})
    assert [(item.key, item.byte_size) for item in store.inventory(prefix="owner/")] == [
        ("owner/safe.txt", 0),
    ]


def test_staging_verify_refuses_unbound_owner_before_container_creation(tmp_path, monkeypatch):
    import json
    import uuid
    from scripts import staging_retention_deletion as exercise
    subject = "retention-probe-" + uuid.uuid4().hex
    state = {"subject": subject, "owner_id": "a" * 64, "document_id": str(uuid.uuid4()),
             "task_id": str(uuid.uuid4()), "source_key": "not-owned", "artifact_key": "not-owned",
             "orphan_key": "not-owned", "prepared_at": time.time() - 4000}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    monkeypatch.setattr(exercise, "require_guard", lambda *_: None)
    monkeypatch.setattr(exercise.Container, "create", lambda *_: pytest.fail("invalid state must not connect"))
    with pytest.raises(exercise.DeletionFailure, match="synthetic owner"):
        exercise.verify(Settings(database_url="sqlite:///unused", auth_issuer=ISSUER, environment="development"),
                        path, tmp_path / "out.json", None, 3600,
                        state_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def test_retention_cleanup_refuses_changed_expected_candidate_set(container):
    account_id = owner(container, "exact-orphan-test")
    key = f"{account_id}/outputs/orphan/probe.bin"
    extra = key + ".extra"
    for object_key in (key, extra):
        container.storage.put(object_key, b"synthetic", "application/octet-stream")
        old = time.time() - 7200
        os.utime(container.storage.path(object_key), (old, old))
    from services.coworker.errors import CoworkerError
    with pytest.raises(CoworkerError, match="candidate"):
        container.retention.cleanup_orphans(prefix=key, min_age_seconds=3600, dry_run=False,
                                           expected_keys=frozenset({key}))
    assert container.storage.get(key, 1024) == b"synthetic"
    assert container.storage.get(extra, 1024) == b"synthetic"


@pytest.mark.parametrize("code,status,absent", [("NoSuchKey", 404, True), ("AccessDenied", 403, False)])
def test_staging_missing_object_requires_typed_provider_absence(code, status, absent):
    from types import SimpleNamespace
    from botocore.exceptions import ClientError
    from scripts import staging_retention_deletion as exercise
    def missing(*_):
        raise ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject")
    storage = SimpleNamespace(get=missing, inventory=lambda *_: [])
    if absent:
        exercise.require_absent_object(storage, "synthetic/key")
    else:
        with pytest.raises(exercise.DeletionFailure):
            exercise.require_absent_object(storage, "synthetic/key")


@pytest.mark.parametrize("wrong", ["environment", "synthetic", "bucket", "db", "issuer"])
def test_staging_deletion_guard_rejects_wrong_targets(monkeypatch, wrong):
    from types import SimpleNamespace
    from scripts import staging_retention_deletion as exercise
    from scripts.staging_prerequisite_preflight import STAGING_DB_HOST, STAGING_DB_USER
    host = "other.example.test" if wrong == "db" else STAGING_DB_HOST
    url = (f"postgresql://{STAGING_DB_USER}:synthetic@{host}:5432/postgres"
           "?sslmode=verify-full&sslrootcert=infra/supabase-root-2021.pem")
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_DELETION_EXERCISE", "true")
    monkeypatch.setenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "false" if wrong == "synthetic" else "true")
    monkeypatch.setenv("SHUDDHO_COWORKER_DATABASE_URL", url)
    config = SimpleNamespace(environment="production" if wrong == "environment" else "staging",
        auth_issuer="https://other.example.test" if wrong == "issuer" else exercise.EXPECTED_AUTH_ISSUER,
        auth_audience=exercise.EXPECTED_AUTH_AUDIENCE, storage_backend="s3",
        storage_bucket="other" if wrong == "bucket" else exercise.EXPECTED_BUCKET,
        storage_region=exercise.EXPECTED_REGION, storage_endpoint=exercise.EXPECTED_S3_ENDPOINT,
        database_url=url)
    with pytest.raises((exercise.DeletionFailure, exercise.PreflightFailure)):
        exercise.require_guard(config)


def test_staging_retention_qualification_uses_exact_prepared_synthetic_state(container, tmp_path, monkeypatch):
    import json
    import stat
    from dataclasses import replace
    from scripts import staging_retention_deletion as exercise
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS
    from test_cohort_release_gate import rollout

    # This test deliberately uses only the fixture's SQLite and temporary
    # LocalObjectStore; the real staging guard is tested separately.
    monkeypatch.setattr(exercise, "require_guard", lambda _: None)
    monkeypatch.setattr(exercise.Container, "create", lambda _: container)
    config = replace(container.settings, source_revision="a" * 40)
    reviewed = rollout(users=5)
    for key in RUNTIME_CAPABILITY_KEYS:
        reviewed["capabilities"].setdefault(key, False)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(json.dumps(reviewed, indent=2))
    state_path, output = tmp_path / "state.json", tmp_path / "receipt.json"
    base = tmp_path / "base.json"
    base.write_text('{"database":{"status":"passed","evidence":"archival"}}')
    prepared = exercise.prepare(config, state_path, rollout_path=rollout_path)
    raw = state_path.read_bytes()
    state = json.loads(raw)
    assert prepared["state_sha256"] == hashlib.sha256(raw).hexdigest()
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600

    # Independently age the fixture's state clock and orphan mtime.
    real_time = time.time()
    old = real_time - 7200
    monkeypatch.setattr(exercise.time, "time", lambda: real_time + 3601)
    # An apparently old state cannot substitute for the actual object age.
    from services.coworker.errors import CoworkerError
    with pytest.raises(CoworkerError, match="candidate"):
        exercise.verify(config, state_path, output, base, 3600, state_sha256=prepared["state_sha256"],
                        rollout_path=rollout_path)
    with container.repository.sessions() as db:
        assert db.get(Task, state["task_id"]) is not None
    os.utime(container.storage.path(state["orphan_key"]), (old, old))

    # A different digest fails before erasure; the exact prepared account
    # and all three objects still exist even after this invalid invocation.
    with pytest.raises(exercise.DeletionFailure, match="reviewed prepared state"):
        exercise.verify(config, state_path, output, base, 3600, state_sha256="f" * 64,
                        rollout_path=rollout_path)
    assert len(container.storage.inventory(state["owner_id"] + "/")) == 3

    # Additional inventory must be rejected before deleting the task/account.
    unexpected = state["orphan_key"] + ".extra"
    container.storage.put(unexpected, b"extra synthetic object", "application/octet-stream")
    with pytest.raises(exercise.DeletionFailure, match="storage inventory"):
        exercise.verify(config, state_path, output, base, 3600, state_sha256=prepared["state_sha256"],
                        rollout_path=rollout_path)
    assert len(container.storage.inventory(state["owner_id"] + "/")) == 4
    with container.repository.sessions() as db:
        assert db.get(Account, state["owner_id"]) is not None
        assert db.get(Task, state["task_id"]) is not None
    container.storage.delete(unexpected)

    result = exercise.verify(config, state_path, output, base, 3600,
                             state_sha256=prepared["state_sha256"], rollout_path=rollout_path)
    assert result["checks"] == {"deletion": "passed"}
    evidence = json.loads(output.read_bytes())
    assert evidence["deletion"]["prepared_state_sha256"] == prepared["state_sha256"]
    assert evidence["deletion"]["rollout_manifest_sha256"] == hashlib.sha256(rollout_path.read_bytes()).hexdigest()
    assert evidence["deletion"]["source_revision"] == config.source_revision
    assert evidence["deletion"]["status"] == "passed"
    assert evidence["database"]["evidence"] == "archival"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert state_path.read_bytes() == raw
    assert base.read_text() == '{"database":{"status":"passed","evidence":"archival"}}'
    assert not container.storage.inventory(state["owner_id"] + "/")
    with container.repository.sessions() as db:
        assert db.get(Account, state["owner_id"]) is None
        assert db.get(Task, state["task_id"]) is None


def test_scoped_erasure_refuses_unreviewed_object_set_before_database_mutation(container):
    from services.coworker.errors import CoworkerError
    account = owner(container, "synthetic-scope-guard")
    task, _ = container.repository.create_task(account,
        TaskCreate(instruction="Synthetic retention scope test.", notes="synthetic", output_language="en"),
        "retention-scope-task")
    body = b"synthetic-data"
    object_key = f"{account}/outputs/{task['id']}/retention.txt"
    container.storage.put(object_key, body, "text/plain")
    container.repository.complete(task["id"], [{"filename": "retention.txt", "content_type": "text/plain",
        "object_key": object_key, "byte_size": len(body), "sha256": hashlib.sha256(body).hexdigest()}])
    with pytest.raises(CoworkerError, match="reviewed erasure scope"):
        container.retention.erase_task(account, task["id"], expected_object_keys=frozenset())
    with pytest.raises(CoworkerError, match="reviewed erasure scope"):
        container.retention.erase_account(account, expected_object_keys=frozenset())
    with container.repository.sessions() as db:
        assert db.get(Account, account) is not None
        assert db.get(Task, task["id"]) is not None
    assert container.storage.get(object_key, 1024) == body
