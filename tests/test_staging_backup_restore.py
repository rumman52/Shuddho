from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for backup/restore tests")

from scripts import staging_backup_restore as backup
from scripts.staging_release_freeze import EXPECTED_SCHEMA_REVISION
from services.coworker.storage import LocalObjectStore


def test_stable_hash_is_deterministic_and_non_plaintext():
    first = backup.stable_hash("db-host|5432|coworker")
    second = backup.stable_hash("db-host|5432|coworker")
    assert first == second
    assert "db-host" not in first
    assert len(first) == 64


def test_require_guard_is_fail_closed(monkeypatch):
    monkeypatch.delenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", raising=False)
    with pytest.raises(backup.BackupRestoreFailure, match="SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE"):
        backup.require_guard("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE")
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    backup.require_guard("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE")


@pytest.fixture
def restore_state(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(
        json.dumps({"release_id": "backup-restore-test-release"}),
        encoding="utf-8",
    )
    database = backup.stable_hash("source-db")
    storage = backup.stable_hash("source-storage")
    state = {
        "release_context": backup.prepared_release_context(settings, rollout_path),
        "owner_id": "owner",
        "document_id": "doc",
        "version_id": "ver",
        "task_id": "task",
        "sha256": "a" * 64,
        "byte_size": 10,
        "source_fingerprints": {"database": database, "storage": storage},
    }
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    return settings, rollout_path, state


@pytest.mark.parametrize(
    "fingerprints",
    [
        None,
        {},
        {"database": "1" * 64},
        {"storage": "2" * 64},
        {"database": "1" * 63, "storage": "2" * 64},
        {"database": "1" * 64, "storage": "G" * 64},
        {"database": "1" * 64, "storage": "A" * 64},
        {"database": 1, "storage": "2" * 64},
    ],
)
def test_verify_rejects_invalid_source_fingerprints_before_target_access(
    monkeypatch, tmp_path, restore_state, fingerprints,
):
    settings, rollout_path, state = restore_state
    state["source_fingerprints"] = fingerprints
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    evidence_path = tmp_path / "evidence.json"
    monkeypatch.setattr(
        backup.Container, "create", lambda _settings: pytest.fail("restore target opened")
    )

    with pytest.raises(backup.BackupRestoreFailure, match="source environment fingerprints"):
        backup.verify(
            settings, state_path, "backup-run-1", "restore-run-1", rollout_path, evidence_path, None
        )

    assert not evidence_path.exists()


@pytest.mark.parametrize(
    ("same_resource", "error"),
    [
        ("database", "isolated restored PostgreSQL"),
        ("storage", "isolated restored object-storage"),
    ],
)
def test_verify_rejects_each_original_resource(
    monkeypatch, tmp_path, restore_state, same_resource, error,
):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    evidence_path = tmp_path / "evidence.json"
    target = {"database": backup.stable_hash("target-db"), "storage": backup.stable_hash("target-storage")}
    target[same_resource] = state["source_fingerprints"][same_resource]
    monkeypatch.setattr(backup, "environment_fingerprints", lambda _container: target)
    disposed = []

    class Sessions:
        kw = {"bind": SimpleNamespace(dispose=lambda: disposed.append(True))}

    fake = SimpleNamespace(repository=SimpleNamespace(sessions=Sessions()), storage=SimpleNamespace())
    monkeypatch.setattr(backup.Container, "create", lambda _settings: fake)

    with pytest.raises(backup.BackupRestoreFailure, match=error):
        backup.verify(
            settings,
            state_path,
            "backup-run-1",
            "restore-run-1",
            rollout_path,
            evidence_path,
            None,
        )

    assert disposed == [True]
    assert not evidence_path.exists()


def test_verify_requires_non_empty_backup_and_restore_references(monkeypatch, tmp_path):
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    with pytest.raises(backup.BackupRestoreFailure, match="Both backup and restore"):
        backup.verify(
            SimpleNamespace(),
            tmp_path / "unused.json",
            "",
            "restore-run-1",
            tmp_path / "rollout.json",
            tmp_path / "evidence.json",
            None,
        )

def test_prepare_requires_original_snapshot_before_opening_staging_or_seeding(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout = tmp_path / "rollout.json"
    rollout.write_text(json.dumps({"release_id": "baseline-required-release"}))
    state_path = tmp_path / "state.json"
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    monkeypatch.setattr(
        backup.Container, "create",
        lambda _: pytest.fail("Must validate original-state backup before opening staging"),
    )
    with pytest.raises(backup.BackupRestoreFailure, match="original.*baseline"):
        backup.prepare(settings, state_path, rollout)
    assert not state_path.exists()


def _install_prepare_fakes(monkeypatch, calls):
    class Sessions:
        kw = {"bind": SimpleNamespace(dispose=lambda: calls.append("dispose"))}

    class Repository:
        sessions = Sessions()

        def create_upload(self, owner, request):
            calls.append("create_upload")
            return {"id": "00000000-0000-4000-8000-000000000001", "version_id": "00000000-0000-4000-8000-000000000002"}

        def get_upload(self, owner, upload_id):
            calls.append("get_upload")
            return {"object_key": "private-object"}

        def finish_upload(self, owner, upload_id):
            calls.append("finish_upload")

        def create_task(self, owner, request, request_key):
            calls.append("create_task")
            return {"id": "task-id"}, None

        def cancel(self, owner, task_id):
            calls.append("cancel")

    class Storage:
        def put(self, object_key, payload, content_type):
            calls.append("storage_put")

    fake = SimpleNamespace(repository=Repository(), storage=Storage())
    monkeypatch.setattr(
        backup,
        "resolve_owner",
        lambda: calls.append("resolve_owner") or "synthetic-owner",
    )
    monkeypatch.setattr(
        backup.Container,
        "create",
        lambda _settings: calls.append("container_create") or fake,
    )
    monkeypatch.setattr(
        backup,
        "environment_fingerprints",
        lambda _container: {
            "database": backup.stable_hash("source-db"),
            "storage": backup.stable_hash("source-storage"),
        },
    )


def _install_original_baseline_fakes(monkeypatch, *, changed_source=False):
    source = {
        "revision": "0070", "schema_sha256": "c" * 64,
        "tables": {"cw_alembic_version": {"rows": 1, "sha256": "d" * 64}},
    }
    summary = {
        "status": "preseed_verified", "source_schema_revision": "0070",
        "postgres_archive_sha256": "a" * 64,
        "postgres_schema_sha256": "c" * 64,
        "object_manifest_sha256": "b" * 64,
        "postgres_table_count": 84, "postgres_row_count": 1,
        "source_database_fingerprint": backup.stable_hash("source-db"),
        "source_storage_fingerprint": backup.stable_hash("source-storage"),
        "object_count": 0, "object_total_bytes": 0,
    }
    monkeypatch.setattr(backup, "attest_preseed_baseline", lambda *_: (summary, source))
    monkeypatch.setattr(
        backup, "read_original_attestation",
        lambda _path, _summary: {**summary, "attested_at": "2026-11-21T08:00:00+00:00"},
    )
    monkeypatch.setattr(
        backup, "restored_database_inventory",
        lambda _: {**source, "schema_sha256": "changed"} if changed_source else source,
    )
    monkeypatch.setattr(backup, "private_object_inventory", lambda _: [])
    return {
        "original_postgres_verification": Path("fake-original-verification.json"),
        "original_postgres_archive": Path("fake-original.dump"),
        "original_object_archive": Path("fake-empty-baseline"),
        "original_baseline_attestation": Path("fake-original-attestation.json"),
    }


def test_prepare_rejects_existing_state_before_staging_mutations(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(
        __import__("json").dumps({"release_id": "backup-restore-test-release"}),
        encoding="utf-8",
    )
    state_path = tmp_path / "state.json"
    state_path.write_text('{"existing":true}', encoding="utf-8")
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")

    with pytest.raises(backup.StagingReleaseEvidenceError, match="Refusing to overwrite"):
        backup.prepare(settings, state_path, rollout_path)

    assert calls == []


def test_prepare_rejects_invalid_rollout_before_staging_mutations(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "missing-rollout.json"
    state_path = tmp_path / "state.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")

    with pytest.raises(backup.StagingReleaseEvidenceError, match="Could not read rollout manifest"):
        backup.prepare(settings, state_path, rollout_path)

    assert calls == []


def test_prepare_rejects_missing_state_directory_before_staging_mutations(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(
        __import__("json").dumps({"release_id": "backup-restore-test-release"}),
        encoding="utf-8",
    )
    state_path = tmp_path / "missing" / "state.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")

    with pytest.raises(backup.StagingReleaseEvidenceError):
        backup.prepare(settings, state_path, rollout_path)

    assert calls == []


def test_prepare_does_not_seed_records_if_source_identity_read_fails(
    monkeypatch, tmp_path, restore_state,
):
    settings, rollout_path, _state = restore_state
    state_path = tmp_path / "state.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)

    def fail_identity_read(_container):
        raise backup.BackupRestoreFailure("source identity unavailable")

    monkeypatch.setattr(backup, "environment_fingerprints", fail_identity_read)
    baseline_paths = _install_original_baseline_fakes(monkeypatch)

    with pytest.raises(backup.BackupRestoreFailure, match="source identity unavailable"):
        backup.prepare(settings, state_path, rollout_path, **baseline_paths)

    assert calls == ["container_create", "dispose"]
    assert not state_path.exists()


def test_prepare_preflights_state_destination_before_staging_mutations(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(
        json.dumps({"release_id": "backup-restore-test-release"}),
        encoding="utf-8",
    )
    state_path = tmp_path / "state.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")

    baseline_paths = _install_original_baseline_fakes(monkeypatch)
    original_writer = backup.write_private_json
    write_phases = []

    def record_write(path, value):
        write_phases.append(("preflight" if not calls else "after_remote", path))
        original_writer(path, value)

    monkeypatch.setattr(backup, "write_private_json", record_write)

    result = backup.prepare(settings, state_path, rollout_path, **baseline_paths)

    assert write_phases[0][0] == "preflight"
    assert write_phases[0][1] != state_path
    assert write_phases[-1] == ("after_remote", state_path)
    assert result["document_id"] == "00000000-0000-4000-8000-000000000001"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["release_context"]["release_id"] == "backup-restore-test-release"
    assert state["preseed_baseline"]["status"] == "preseed_verified"
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".state.json.*.preflight"))


def test_original_attest_refuses_changed_source_before_receipt_or_owner_api(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    output = tmp_path / "original-attestation.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    paths = _install_original_baseline_fakes(monkeypatch, changed_source=True)
    paths.pop("original_baseline_attestation")

    with pytest.raises(backup.PreseedBaselineFailure, match="changed"):
        backup.attest_original(settings, output, **paths)
    assert calls == ["container_create", "dispose"]
    assert not output.exists()


def test_original_attest_protects_receipt_and_proves_unmodified_live_baseline(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    output = tmp_path / "original-attestation.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    paths = _install_original_baseline_fakes(monkeypatch)
    paths.pop("original_baseline_attestation")

    result = backup.attest_original(settings, output, **paths)
    assert result["status"] == "preseed_verified"
    receipt = json.loads(output.read_text())
    assert receipt["schema_version"] == 1
    assert receipt["status"] == "preseed_verified"
    assert receipt["baseline"]["object_count"] == 0
    assert receipt["baseline"]["source_schema_revision"] == "0070"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert calls == ["container_create", "dispose"]


def test_later_prepare_accepts_migrated_rows_only_with_earlier_attestation(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(json.dumps({"release_id": "post-migration-probe"}))
    state = tmp_path / "prepared.json"
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")
    paths = _install_original_baseline_fakes(monkeypatch, changed_source=True)
    monkeypatch.setattr(
        backup, "restored_database_inventory",
        lambda _: pytest.fail("Cannot require original 0070 rows after approved 0072 migration"),
    )

    result = backup.prepare(settings, state, rollout_path, **paths)
    assert result["task_id"] == "task-id"
    assert json.loads(state.read_text())["preseed_baseline"]["status"] == "preseed_verified"
    assert "create_upload" in calls


def test_verify_demands_original_baseline_before_reading_task_rows(monkeypatch, tmp_path, restore_state):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state))
    target = {
        "database": backup.stable_hash("other-db"),
        "storage": backup.stable_hash("other-storage"),
    }
    monkeypatch.setattr(backup, "environment_fingerprints", lambda _: target)
    disposed = []
    fake = SimpleNamespace(
        repository=SimpleNamespace(sessions=SimpleNamespace(
            kw={"bind": SimpleNamespace(dispose=lambda: disposed.append(True))},
        )),
    )
    monkeypatch.setattr(backup.Container, "create", lambda _: fake)
    monkeypatch.setattr(
        backup, "restored_database_inventory",
        lambda _: pytest.fail("Target SQL rows must not be read without original baseline"),
    )
    with pytest.raises(backup.BackupRestoreFailure, match="original.*baseline"):
        backup.verify(
            settings, state_path, "backup-ref", "restore-ref",
            rollout_path, tmp_path / "receipt.json", None,
            postgres_verification=tmp_path / "task-verification.json",
            postgres_archive=tmp_path / "task.dump",
            object_archive=tmp_path / "task-objects",
            object_restore_receipt=tmp_path / "task-restore.json",
        )
    assert disposed == [True]
    assert not (tmp_path / "receipt.json").exists()


def test_prepare_rejects_symlink_state_path_before_staging_mutations(monkeypatch, tmp_path):
    settings = SimpleNamespace(source_revision="a" * 40)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(
        json.dumps({"release_id": "backup-restore-test-release"}),
        encoding="utf-8",
    )
    target_path = tmp_path / "existing.json"
    target_path.write_text('{"existing":true}', encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_path.symlink_to(target_path)
    calls = []
    _install_prepare_fakes(monkeypatch, calls)
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_BACKUP_RESTORE_EXERCISE", "true")

    with pytest.raises(backup.StagingReleaseEvidenceError, match="Refusing to overwrite"):
        backup.prepare(settings, state_path, rollout_path)

    assert calls == []
    assert target_path.read_text(encoding="utf-8") == '{"existing":true}'




def test_full_archive_receipts_are_mandatory_before_restored_sql_reads(monkeypatch, tmp_path, restore_state):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    target = {"database": backup.stable_hash("different-db"),
              "storage": backup.stable_hash("different-storage")}
    monkeypatch.setattr(backup, "environment_fingerprints", lambda _container: target)

    disposed = []
    class Sessions:
        kw = {"bind": SimpleNamespace(dispose=lambda: disposed.append(True))}

    fake = SimpleNamespace(repository=SimpleNamespace(sessions=Sessions()), storage=SimpleNamespace())
    monkeypatch.setattr(backup.Container, "create", lambda _: fake)
    monkeypatch.setattr(
        backup, "restored_database_inventory",
        lambda _: pytest.fail("Unqualified restore may not inspect database rows"),
    )

    with pytest.raises(backup.BackupRestoreFailure, match="mandatory"):
        backup.verify(
            settings, state_path, "reference", "reference", rollout_path,
            tmp_path / "receipt.json", None,
        )
    assert disposed == [True]
    assert not (tmp_path / "receipt.json").exists()


def test_restored_database_readback_is_repeatable_read_and_read_only(monkeypatch):
    from scripts import staging_postgres_backup as postgres

    operations = []
    class Database:
        def execute(self, command):
            operations.append(command)
        def rollback(self):
            operations.append("rollback")

    dbapi = Database()
    class Proxy:
        driver_connection = dbapi
        def close(self):
            operations.append("close")

    class Engine:
        def raw_connection(self):
            return Proxy()

    fake = SimpleNamespace(repository=SimpleNamespace(
        sessions=SimpleNamespace(kw={"bind": Engine()}),
    ))
    expected = {"revision": "0070", "tables": {"cw_alembic_version": {"rows": 1}}}
    monkeypatch.setattr(postgres, "inventory", lambda connection:
                        operations.append("inventory") or expected
                        if connection is dbapi else pytest.fail("unrelated connection"))
    assert backup.restored_database_inventory(fake) == expected
    assert operations == [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        "inventory", "rollback", "close",
    ]



@pytest.mark.parametrize(("api_ready", "storage_fault", "error"), [
    pytest.param(False, None, None, id="missing-api-readback"),
    pytest.param(True, None, None, id="complete"),
    pytest.param(True, "missing", "inventory did not match", id="missing-non-probe-object"),
    pytest.param(True, "extra", "inventory did not match", id="unexpected-object"),
    pytest.param(True, "corrupt", "SHA-256 mismatch", id="changed-non-probe-bytes"),
    pytest.param(True, "drift", "inventory changed during readback", id="inventory-drift"),
])
def test_isolated_restore_requires_complete_bucket_and_authenticated_api_readback(
    monkeypatch, tmp_path, restore_state, api_ready, storage_fault, error,
):
    """A passing restore requires fresh database, bucket and owner API evidence."""
    from contextlib import contextmanager

    settings, rollout_path, state = restore_state
    settings.auth_issuer = "https://identity.example.test/auth/v1"
    settings.auth_audience = "authenticated"
    bytes_to_restore = b"restored-private-probe\n"
    expected_sha = hashlib.sha256(bytes_to_restore).hexdigest()
    state.update(
        owner_id="owner",
        document_id="11111111-1111-4111-8111-111111111111",
        task_id="22222222-2222-4222-8222-222222222222",
        sha256=expected_sha,
        byte_size=len(bytes_to_restore),
    )
    baseline = {
        "status": "preseed_verified",
        "source_database_fingerprint": state["source_fingerprints"]["database"],
        "source_storage_fingerprint": state["source_fingerprints"]["storage"],
    }
    state["preseed_baseline"] = baseline
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state))
    evidence = tmp_path / "evidence.json"

    class ReadonlyDatabase:
        def get(self, model, owner):
            assert owner == state["owner_id"]
            return SimpleNamespace()

        def scalar(self, query):
            model = query.column_descriptions[0]["entity"]
            if model is backup.Workspace:
                return SimpleNamespace()
            if model is backup.Document:
                return SimpleNamespace()
            if model is backup.DocumentVersion:
                return SimpleNamespace(
                    state="uploaded", sha256=expected_sha,
                    byte_size=len(bytes_to_restore), object_key="synthetic-private-object",
                )
            if model is backup.Task:
                return SimpleNamespace(state="cancelled")
            pytest.fail("Unexpected restored database model")

        def scalars(self, query):
            assert query.column_descriptions[0]["entity"] is backup.TaskEvent
            return SimpleNamespace(all=lambda: [SimpleNamespace()])

    @contextmanager
    def sessions():
        yield ReadonlyDatabase()

    sessions.kw = {"bind": SimpleNamespace(dispose=lambda: None)}
    other_key = "additional-private-object"
    payloads = {
        "synthetic-private-object": bytes_to_restore,
        other_key: b"second archived private object\n",
    }
    archive_objects = [
        {"key": key, "byte_size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
        for key, payload in payloads.items()
    ]
    storage = LocalObjectStore(tmp_path / "isolated-objects")
    for key, payload in payloads.items():
        storage.put(key, payload, "application/octet-stream")
    if storage_fault == "missing":
        storage.delete(other_key)
    if storage_fault == "extra":
        storage.put("unexpected-private-object", b"extraneous", "application/octet-stream")
    if storage_fault == "corrupt":
        storage.put(other_key, b"!" + payloads[other_key][1:], "application/octet-stream")

    storage_reads = []
    original_get = storage.get

    def read_object(key, limit):
        storage_reads.append(key)
        body = original_get(key, limit)
        if storage_fault == "drift" and key == other_key:
            storage.delete(key)
        return body

    monkeypatch.setattr(storage, "get", read_object)
    fake = SimpleNamespace(
        repository=SimpleNamespace(sessions=sessions),
        storage=storage,
    )
    monkeypatch.setattr(backup.Container, "create", lambda _: fake)
    monkeypatch.setattr(
        backup, "environment_fingerprints",
        lambda _: {"database": backup.stable_hash("isolated-db"),
                   "storage": backup.stable_hash("isolated-bucket")},
    )
    monkeypatch.setattr(
        backup, "attest_preseed_baseline", lambda *_args: (baseline, {"revision": "0070"}),
    )
    monkeypatch.setattr(backup, "read_original_attestation", lambda *_args: baseline)
    source_inventory = {"revision": "0072_merge_0071_heads", "tables": {}}
    monkeypatch.setattr(backup, "restored_database_inventory", lambda _: source_inventory)
    monkeypatch.setattr(
        backup, "attest_archives",
        lambda *_args: (
            {"status": "verified"}, source_inventory, archive_objects,
        ),
    )
    file_paths = {
        "postgres_verification": tmp_path / "later-verification.json",
        "postgres_archive": tmp_path / "later.dump",
        "object_archive": tmp_path / "later-objects",
        "object_restore_receipt": tmp_path / "later-receipt.json",
        "original_postgres_verification": tmp_path / "original-verification.json",
        "original_postgres_archive": tmp_path / "original.dump",
        "original_object_archive": tmp_path / "original-empty-objects",
        "original_baseline_attestation": tmp_path / "original-attestation.json",
    }
    monkeypatch.delenv("SHUDDHO_STAGING_RESTORED_API_BASE_URL", raising=False)
    monkeypatch.delenv("SHUDDHO_STAGING_API_BASE_URL", raising=False)
    monkeypatch.delenv("SHUDDHO_STAGING_TOKEN_A", raising=False)
    monkeypatch.delenv("SHUDDHO_STAGING_TOKEN_B", raising=False)

    if not api_ready:
        with pytest.raises(backup.BackupRestoreFailure, match="Restored API readback requires"):
            backup.verify(
                settings, state_path, "backup-123", "restore-456",
                rollout_path, evidence, None, **file_paths,
            )
        assert not storage_reads
        assert not evidence.exists()
        return

    for key, value in {
        "SHUDDHO_STAGING_API_BASE_URL": "https://shuddho-api-staging.onrender.com",
        "SHUDDHO_STAGING_RESTORED_API_BASE_URL": "https://restored.example.test",
        "SHUDDHO_STAGING_TOKEN_A": "private-A-token",
        "SHUDDHO_STAGING_TOKEN_B": "private-B-token",
    }.items():
        monkeypatch.setenv(key, value)

    opened_clients = []

    class MockClient:
        def __init__(self, **kwargs):
            opened_clients.append(True)
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False
            assert kwargs["base_url"] == "https://restored.example.test"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    calls = []

    def fake_access(_client, token_a, token_b, **kwargs):
        calls.append((token_a, token_b, kwargs))
        return {
            "status": "verified",
            "owner_a_document_sha256": kwargs["document_sha256"],
            "owner_a_document_bytes": kwargs["document_size"],
        }

    monkeypatch.setattr(backup.httpx, "Client", MockClient)
    monkeypatch.setattr(backup, "attest_restored_api_access", fake_access)
    monkeypatch.setattr(backup, "read_private_authorization", lambda _: {"schema_version": 1})
    approved_sha = hashlib.sha256(b"https://restored.example.test").hexdigest()

    def check_private_target(receipt, **kwargs):
        assert receipt == {"schema_version": 1}
        assert kwargs["source_api_origin"] == "https://shuddho-api-staging.onrender.com"
        assert kwargs["restored_api_origin"] == "https://restored.example.test"
        assert kwargs["target_database_fingerprint"] == backup.stable_hash("isolated-db")
        assert kwargs["target_storage_fingerprint"] == backup.stable_hash("isolated-bucket")
        assert kwargs["source_revision"] == settings.source_revision
        return approved_sha

    monkeypatch.setattr(backup, "preflight_restored_destination", check_private_target)

    # A fully restored database and valid managed tokens never justify
    # connecting to a public HTTPS API if the protected decision is missing.
    with pytest.raises(backup.BackupRestoreFailure, match="authorization is required"):
        backup.verify(
            settings, state_path, "backup-123", "restore-456",
            rollout_path, evidence, None, **file_paths,
        )
    assert not opened_clients and not calls and not evidence.exists()

    def refuse_approval(_receipt, **_kwargs):
        raise backup.AuthorizationEvidenceFailure("Synthetic approval is wrong.")

    monkeypatch.setattr(backup, "preflight_restored_destination", refuse_approval)
    with pytest.raises(backup.BackupRestoreFailure, match="does not match"):
        backup.verify(
            settings, state_path, "backup-123", "restore-456",
            rollout_path, evidence, None,
            authorization_path=tmp_path / "synthetic-decision.json",
            **file_paths,
        )
    assert not opened_clients and not calls and not evidence.exists()

    monkeypatch.setattr(backup, "preflight_restored_destination", check_private_target)
    with pytest.raises(backup.BackupRestoreFailure, match="reviewed v3 candidate"):
        backup.verify(
            settings, state_path, "backup-123", "restore-456",
            rollout_path, evidence, None,
            authorization_path=tmp_path / "synthetic-decision.json", **file_paths,
        )
    assert not opened_clients and not calls and not evidence.exists()
    prior = tmp_path / "prior.json"
    candidate = {
        "status": "passed",
        "release_id": state["release_context"]["release_id"],
        "source_revision": settings.source_revision,
        "build_digest": "a" * 64, "runtime_identity_sha256": "b" * 64,
        "runtime_manifest_sha256": "c" * 64,
        "schema_revision": EXPECTED_SCHEMA_REVISION,
        "model_provider": "deepseek", "model_id": "deepseek-flash",
        "task_queue": "shuddho-documents-v1",
    }
    prior.write_text(json.dumps(candidate))
    prior.chmod(0o600)
    storage_reads.clear()
    if error is not None:
        with pytest.raises(backup.BackupRestoreFailure, match=error) as exc:
            backup.verify(
                settings, state_path, "backup-123", "restore-456",
                rollout_path, evidence, prior,
                authorization_path=tmp_path / "synthetic-decision.json",
                **file_paths,
            )
        assert other_key not in str(exc.value)
        assert not evidence.exists()
        return
    backup.verify(
        settings, state_path, "backup-123", "restore-456",
        rollout_path, evidence, prior,
        authorization_path=tmp_path / "synthetic-decision.json",
        **file_paths,
    )
    assert len(calls) == 1
    assert calls[0][2]["approved_restored_origin_sha256"] == approved_sha
    assert calls[0][2]["expected_owner_id"] == state["owner_id"]
    assert calls[0][2]["source_revision"] == settings.source_revision
    assert calls[0][2]["expected_runtime"] == candidate
    assert sorted(storage_reads) == sorted(payloads)
    saved_text = evidence.read_text()
    assert all(key not in saved_text for key in payloads)
    saved = json.loads(saved_text)
    assert saved["backup_restore"]["status"] == "passed"
    assert saved["archive_integrity"]["restored_api_access"]["status"] == "verified"
    assert saved["archive_integrity"]["probe_object_sha256"] == expected_sha
    assert saved["archive_integrity"]["probe_object_bytes"] == len(bytes_to_restore)


@pytest.mark.parametrize("mutation", ["direct_symlink", "duplicate_nested_fingerprint"])
def test_verify_rejects_unsafe_prepared_state_before_target_access(
    monkeypatch, tmp_path, restore_state, mutation,
):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    if mutation == "direct_symlink":
        target = tmp_path / "real-prepared.json"
        target.write_text(json.dumps(state), encoding="utf-8")
        state_path.symlink_to(target)
    else:
        raw = json.dumps(state)
        raw = raw.replace(
            '"source_fingerprints": {',
            '"source_fingerprints": {"database":"f' + "f" * 63 + '",',
        )
        state_path.write_text(raw, encoding="utf-8")

    monkeypatch.setattr(
        backup.Container, "create",
        lambda _: pytest.fail("Untrusted prepared receipt reached restored target"),
    )
    with pytest.raises(backup.ArchiveAttestationFailure):
        backup.verify(
            settings, state_path, "backup-a", "restore-b",
            rollout_path, tmp_path / "output.json", None,
        )
    assert not (tmp_path / "output.json").exists()


@pytest.mark.parametrize("mutation", ["direct_symlink", "duplicate_key"])
def test_verify_rejects_unsafe_base_evidence_before_target_access(
    monkeypatch, tmp_path, restore_state, mutation,
):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    base_evidence = tmp_path / "base.json"
    if mutation == "direct_symlink":
        actual = tmp_path / "other.json"
        actual.write_text('{"source":"approved"}', encoding="utf-8")
        base_evidence.symlink_to(actual)
    else:
        base_evidence.write_text('{"status":"pass","status":"failed"}', encoding="utf-8")

    monkeypatch.setattr(
        backup.Container, "create",
        lambda _: pytest.fail("Untrusted prior release evidence reached restored target"),
    )
    with pytest.raises(backup.ArchiveAttestationFailure):
        backup.verify(
            settings, state_path, "backup-a", "restore-b",
            rollout_path, tmp_path / "output.json", base_evidence,
        )
    assert not (tmp_path / "output.json").exists()


def test_verify_refuses_existing_output_before_touching_restored_target(
    monkeypatch, tmp_path, restore_state,
):
    settings, rollout_path, state = restore_state
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    output = tmp_path / "output.json"
    output.write_text('{"previous":"immutable"}', encoding="utf-8")
    monkeypatch.setattr(
        backup.Container, "create",
        lambda _: pytest.fail("Existing private receipt must block restored target access"),
    )
    with pytest.raises(backup.StagingReleaseEvidenceError, match="Refusing to overwrite"):
        backup.verify(
            settings, state_path, "backup-a", "restore-b",
            rollout_path, output, None,
        )
    assert output.read_text(encoding="utf-8") == '{"previous":"immutable"}'

