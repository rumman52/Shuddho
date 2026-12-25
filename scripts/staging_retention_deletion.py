from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from services.coworker.auth import Principal
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.models import Account, Artifact, Connection, Document, DocumentVersion, FlyPatchProposal, GitHubInstallation, Step, Task
from services.coworker.errors import CoworkerError
from scripts.staging_prerequisite_preflight import (
    EXPECTED_AUTH_AUDIENCE, EXPECTED_AUTH_ISSUER, EXPECTED_BUCKET, EXPECTED_REGION,
    EXPECTED_S3_ENDPOINT, PreflightFailure, _validate_postgresql_url,
)
from scripts.staging_release_evidence import (
    StagingReleaseEvidenceError, _read_rollout_manifest, parse_time,
    passed as release_passed, require_revision, write_private_json,
)
from services.coworker.schemas import TaskCreate, UploadRequest


class DeletionFailure(RuntimeError):
    pass


def passed(evidence: str) -> dict:
    return {"status": "passed", "evidence": evidence}


def require_guard(settings: Settings) -> None:
    if (os.environ.get("SHUDDHO_STAGING_ALLOW_DELETION_EXERCISE", "").lower() != "true"
            or os.environ.get("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "").lower() != "true"
            or settings.environment != "staging"
            or settings.auth_issuer != EXPECTED_AUTH_ISSUER
            or settings.auth_audience != EXPECTED_AUTH_AUDIENCE
            or settings.storage_backend != "s3"
            or settings.storage_bucket != EXPECTED_BUCKET
            or settings.storage_region != EXPECTED_REGION
            or settings.storage_endpoint != EXPECTED_S3_ENDPOINT):
        raise DeletionFailure("Deletion exercise requires explicit synthetic account and approved staging identity/storage.")
    _validate_postgresql_url(os.getenv("SHUDDHO_COWORKER_DATABASE_URL", ""))
    _validate_postgresql_url(settings.database_url)


def preflight_destination(path: Path) -> None:
    from scripts.staging_pa10_scheduled_profile import (
        ScheduledProfileProbeFailure, require_publishable_evidence_path,
    )
    try:
        require_publishable_evidence_path(path)
    except ScheduledProfileProbeFailure as error:
        raise DeletionFailure(str(error)) from None


def release_scope(settings: Settings, rollout_path: Path) -> dict:
    from scripts.cohort_release_gate import validate_rollout
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS
    rollout, digest = _read_rollout_manifest(rollout_path)
    if (not isinstance(rollout, dict) or validate_rollout(rollout, max_cohort_users=10)
            or not 5 <= rollout["cohort"]["max_users"] <= 10
            or set(rollout["capabilities"]) != RUNTIME_CAPABILITY_KEYS):
        raise DeletionFailure("Deletion exercise requires the exact reviewed pilot rollout.")
    return {"release_id": rollout["release_id"], "source_revision": require_revision(settings.source_revision),
            "rollout_manifest_sha256": digest}


def _canonical_uuid(value: object) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def validate_synthetic_state(settings: Settings, state: object, *, bound: bool,
                             min_age_seconds: int) -> dict:
    fields = {"owner_id", "subject", "document_id", "task_id", "source_key",
              "artifact_key", "orphan_key", "prepared_at"}
    if bound:
        fields.add("release_context")
    if not isinstance(state, dict) or set(state) != fields:
        raise DeletionFailure("Deletion state must contain the exact prepared synthetic schema.")
    subject = state["subject"]
    if (not isinstance(subject, str) or re.fullmatch(r"retention-probe-[0-9a-f]{32}", subject) is None
            or state["owner_id"] != Principal(settings.auth_issuer, subject, 0).account_id):
        raise DeletionFailure("Deletion state does not bind the expected synthetic owner.")
    owner = state["owner_id"]
    if not _canonical_uuid(state["document_id"]) or not _canonical_uuid(state["task_id"]):
        raise DeletionFailure("Deletion state requires canonical synthetic resource IDs.")
    source = state["source_key"]
    parts = source.split("/") if isinstance(source, str) else []
    if (len(parts) != 4 or parts[:2] != [owner, "inputs"] or not _canonical_uuid(parts[2])
            or re.fullmatch(r"[0-9a-f]{64}", parts[3]) is None
            or state["artifact_key"] != f"{owner}/outputs/{state['task_id']}/retention-artifact.txt"
            or not isinstance(state["orphan_key"], str)
            or re.fullmatch(re.escape(owner) + r"/outputs/orphan/[0-9a-f]{32}\.bin", state["orphan_key"]) is None):
        raise DeletionFailure("Deletion state object keys do not bind the exact synthetic owner/resources.")
    prepared = state["prepared_at"]
    now = time.time()
    if (type(prepared) not in {int, float} or not 0 <= prepared <= now
            or not math.isfinite(prepared) or now - prepared < max(300, min_age_seconds)):
        raise DeletionFailure("Synthetic orphan preparation time does not establish the minimum age.")
    return state


def require_prepared_inventory(container: Container, state: dict) -> None:
    """Re-read exact prepared records and bytes before any administrative erasure."""
    owner = state["owner_id"]
    with container.repository.sessions() as db:
        account = db.get(Account, owner)
        documents = list(db.scalars(select(Document).where(Document.owner_id == owner)).all())
        versions = list(db.scalars(select(DocumentVersion).where(DocumentVersion.owner_id == owner)).all())
        tasks = list(db.scalars(select(Task).where(Task.owner_id == owner)).all())
        artifacts = list(db.scalars(select(Artifact).where(Artifact.owner_id == owner)).all())
        if (account is None or account.subject != state["subject"] or account.issuer != container.settings.auth_issuer
                or any(len(rows) != 1 for rows in (documents, versions, tasks, artifacts))
                or any(db.scalar(select(model.id).where(model.owner_id == owner).limit(1)) is not None
                       for model in (FlyPatchProposal, GitHubInstallation, Connection))):
            raise DeletionFailure("Prepared synthetic owner inventory is absent or contains unexpected resources.")
        document, version, task, artifact = documents[0], versions[0], tasks[0], artifacts[0]
        if (document.id != state["document_id"] or document.filename != "retention-probe.txt" or document.deleted
                or version.document_id != document.id or version.object_key != state["source_key"]
                or version.id != state["source_key"].split("/")[2]
                or version.sha256 != state["source_key"].split("/")[-1]
                or version.state != "uploaded"
                or task.id != state["task_id"] or task.state != "completed" or task.agent_run_id is not None
                or task.instruction != "Create a synthetic retention validation output."
                or task.notes != "Synthetic staging probe only. No customer data."
                or not isinstance(task.idempotency_key, str)
                or re.fullmatch(r"retention-task-[0-9a-f]{32}", task.idempotency_key) is None
                or artifact.task_id != task.id or artifact.object_key != state["artifact_key"]
                or artifact.filename != "retention-artifact.txt" or artifact.artifact_class != "task_output"):
            raise DeletionFailure("Prepared synthetic resource metadata does not match its dedicated owner.")
        steps = list(db.scalars(select(Step).where(Step.task_id == task.id)).all())
        if container.retention._step_object_keys(steps) - {state["artifact_key"]}:
            raise DeletionFailure("Synthetic task contains unexpected object references.")
        expected = [(version.object_key, version.sha256, version.byte_size, b"shuddho-retention-source-"),
                    (artifact.object_key, artifact.sha256, artifact.byte_size, b"shuddho-retention-artifact-")]
    objects = container.storage.inventory(owner + "/")
    keys = [obj.key for obj in objects]
    if len(keys) != 3 or set(keys) != {state["source_key"], state["artifact_key"], state["orphan_key"]}:
        raise DeletionFailure("Prepared storage inventory does not contain only the three synthetic objects.")
    for key, digest, byte_size, prefix in expected:
        body = container.storage.get(key, 1024)
        if (len(body) != byte_size or hashlib.sha256(body).hexdigest() != digest
                or re.fullmatch(re.escape(prefix) + rb"[0-9a-f]{32}", body) is None):
            raise DeletionFailure("Prepared object bytes do not match synthetic source/metadata.")
    if container.storage.get(state["orphan_key"], 1024) != b"synthetic-orphan":
        raise DeletionFailure("Prepared orphan is not the expected synthetic fixture.")


def require_absent_object(storage, key: str) -> None:
    """A permission error is not proof of deletion; require typed absence and inventory."""
    from botocore.exceptions import ClientError
    try:
        storage.get(key, 1024)
    except FileNotFoundError:
        pass
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status != 404 or code not in {"NoSuchKey", "NotFound", "404"}:
            raise DeletionFailure("Storage returned an error other than authoritative object absence.") from None
    else:
        raise DeletionFailure("Prepared synthetic object still exists after erasure.")
    if any(item.key == key for item in storage.inventory(key)):
        raise DeletionFailure("Object inventory still contains the erased synthetic object.")


def synthetic_owner(container: Container, subject: str) -> str:
    principal = Principal(
        container.settings.auth_issuer,
        subject,
        int(time.time()) + 3600,
    )
    return container.repository.ensure_account(principal)["account_id"]


def prepare(settings: Settings, state_path: Path, *, rollout_path: Path | None = None) -> dict:
    require_guard(settings)
    preflight_destination(state_path)
    context = None if rollout_path is None else {
        **release_scope(settings, rollout_path), "exercise_started_at": datetime.now(timezone.utc).isoformat(),
    }
    container = Container.create(settings)
    subject = "retention-probe-" + uuid.uuid4().hex
    expected_owner = Principal(settings.auth_issuer, subject, 0).account_id
    source_body = ("shuddho-retention-source-" + uuid.uuid4().hex).encode()
    source_sha = hashlib.sha256(source_body).hexdigest()
    try:
        with container.repository.sessions() as db:
            if db.get(Account, expected_owner) is not None:
                raise DeletionFailure("Synthetic probe owner unexpectedly already exists.")
        owner = synthetic_owner(container, subject)
        if owner != expected_owner:
            raise DeletionFailure("Synthetic owner provisioning did not match its generated identity.")
        upload = container.repository.create_upload(
            owner,
            UploadRequest(
                filename="retention-probe.txt",
                byte_size=len(source_body),
                sha256=source_sha,
            ),
        )
        source = container.repository.get_upload(owner, upload["id"])
        container.storage.put(source["object_key"], source_body, "text/plain")
        container.repository.finish_upload(owner, upload["id"])

        task, _ = container.repository.create_task(
            owner,
            TaskCreate(
                instruction="Create a synthetic retention validation output.",
                notes="Synthetic staging probe only. No customer data.",
                output_language="en",
            ),
            "retention-task-" + uuid.uuid4().hex,
        )
        artifact_body = ("shuddho-retention-artifact-" + uuid.uuid4().hex).encode()
        artifact_key = f"{owner}/outputs/{task['id']}/retention-artifact.txt"
        container.storage.put(artifact_key, artifact_body, "text/plain")
        container.repository.complete(task["id"], [{
            "filename": "retention-artifact.txt",
            "content_type": "text/plain",
            "object_key": artifact_key,
            "byte_size": len(artifact_body),
            "sha256": hashlib.sha256(artifact_body).hexdigest(),
        }])

        orphan_key = f"{owner}/outputs/orphan/{uuid.uuid4().hex}.bin"
        container.storage.put(orphan_key, b"synthetic-orphan", "application/octet-stream")

        state = {
            "owner_id": owner,
            "subject": subject,
            "document_id": upload["id"],
            "task_id": task["id"],
            "source_key": source["object_key"],
            "artifact_key": artifact_key,
            "orphan_key": orphan_key,
            "prepared_at": time.time(),
        }
        if context is not None:
            state["release_context"] = context
        write_private_json(state_path, state)
        observed, state_digest = _read_rollout_manifest(state_path)
        if observed != state:
            raise DeletionFailure("Published state changed before verification.")
        return {
            "state_sha256": state_digest,
            "owner_id": owner,
            "task_id": task["id"],
            "document_id": upload["id"],
            "next": "Wait until the orphan object is older than the configured minimum age, then run verify.",
        }
    finally:
        container.repository.sessions.kw["bind"].dispose()


def verify(
    settings: Settings,
    state_path: Path,
    evidence_path: Path,
    base_evidence: Path | None,
    min_orphan_age_seconds: int,
    *,
    state_sha256: str,
    rollout_path: Path | None = None,
) -> dict:
    require_guard(settings)
    state, observed_digest = _read_rollout_manifest(state_path)
    if (not isinstance(state_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", state_sha256) is None
            or observed_digest != state_sha256):
        raise DeletionFailure("Deletion state must match the independently reviewed prepared state SHA-256.")
    bound = rollout_path is not None
    min_orphan_age_seconds = max(3600 if bound else 300, min_orphan_age_seconds)
    state = validate_synthetic_state(settings, state, bound=bound, min_age_seconds=min_orphan_age_seconds)
    context = None
    if bound:
        expected = release_scope(settings, rollout_path)
        context = state["release_context"]
        if (not isinstance(context, dict) or set(context) != set(expected) | {"exercise_started_at"}
                or any(context.get(key) != value for key, value in expected.items())
                or not parse_time(context.get("exercise_started_at"), "exercise_started_at").timestamp() <= state["prepared_at"]):
            raise DeletionFailure("Prepared deletion exercise does not match the reviewed release.")
    preflight_destination(evidence_path)
    base = {}
    if base_evidence is not None:
        base, _ = _read_rollout_manifest(base_evidence)
        if not isinstance(base, dict):
            raise DeletionFailure("Base staging evidence must be a JSON object.")

    container = Container.create(settings)
    owner = str(state["owner_id"])
    try:
        require_prepared_inventory(container, state)
        # Establish the real storage age and exact orphan set before the
        # first destructive operation, not after erasing the standalone task.
        container.retention.cleanup_orphans(
            prefix=owner + "/", min_age_seconds=min_orphan_age_seconds, dry_run=True,
            expected_keys=frozenset({state["orphan_key"]}),
        )
        task_result = container.retention.erase_task(
            owner, str(state["task_id"]), expected_object_keys=frozenset({state["artifact_key"]}),
        )
        if not task_result["database_erased"] or task_result["objects_failed"]:
            raise DeletionFailure("Task erasure did not complete cleanly.")
        require_absent_object(container.storage, state["artifact_key"])

        with container.repository.sessions() as db:
            if (db.get(Task, str(state["task_id"])) is not None
                    or db.scalar(select(Artifact).where(Artifact.task_id == state["task_id"])) is not None):
                raise DeletionFailure("Task or artifact row still exists after task erasure.")

        preview = container.retention.cleanup_orphans(
            prefix=owner + "/",
            min_age_seconds=min_orphan_age_seconds,
            dry_run=True,
            expected_keys=frozenset({state["orphan_key"]}),
        )
        candidates = {item["key"] for item in preview["candidates"]}
        orphan_key = str(state["orphan_key"])
        source_key = str(state["source_key"])
        if orphan_key not in candidates:
            raise DeletionFailure("Synthetic orphan was not detected by inventory cleanup.")
        if source_key in candidates:
            raise DeletionFailure("Referenced source object was incorrectly classified as an orphan.")

        cleanup = container.retention.cleanup_orphans(
            prefix=orphan_key,
            min_age_seconds=min_orphan_age_seconds,
            dry_run=False,
            expected_keys=frozenset({orphan_key}),
        )
        if cleanup["failed"] or orphan_key not in {item["key"] for item in cleanup["candidates"]}:
            raise DeletionFailure("Orphan cleanup did not complete cleanly.")
        require_absent_object(container.storage, orphan_key)
        if [obj.key for obj in container.storage.inventory(owner + "/")] != [source_key]:
            raise DeletionFailure("Unexpected objects in the synthetic account before account erasure.")
        if hashlib.sha256(container.storage.get(source_key, 1024)).hexdigest() != source_key.split("/")[-1]:
            raise DeletionFailure("Referenced source bytes changed during orphan cleanup.")

        account_result = container.retention.erase_account(owner, expected_object_keys=frozenset({source_key}))
        if not account_result["database_erased"] or account_result["objects_failed"]:
            raise DeletionFailure("Account erasure did not complete cleanly.")
        require_absent_object(container.storage, source_key)

        with container.repository.sessions() as db:
            if db.get(Account, owner) is not None:
                raise DeletionFailure("Account row still exists after account erasure.")
            if db.scalar(select(Document).where(Document.owner_id == owner)) is not None:
                raise DeletionFailure("Owned document row still exists after account erasure.")
            if db.scalar(select(Task).where(Task.owner_id == owner)) is not None:
                raise DeletionFailure("Owned task row still exists after account erasure.")
            if (db.scalar(select(DocumentVersion).where(DocumentVersion.owner_id == owner)) is not None
                    or db.scalar(select(Artifact).where(Artifact.owner_id == owner)) is not None):
                raise DeletionFailure("Owned version or artifact row still exists after account erasure.")

        if container.storage.inventory(owner + "/"):
            raise DeletionFailure("Synthetic owner storage is not empty after erasure.")
        summary = "synthetic task erasure, account erasure, referenced-object protection and age-bounded orphan cleanup all passed"
        base["deletion"] = passed(summary) if context is None else {
            **release_passed(summary, context), "prepared_state_sha256": observed_digest,
        }
        write_private_json(evidence_path, base)
        return {"checks": {"deletion": "passed"}}
    finally:
        container.repository.sessions.kw["bind"].dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run controlled Shuddho retention/deletion and orphan cleanup validation."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prepare_parser = sub.add_parser("prepare")
    prepare_parser.add_argument("--state", type=Path, required=True)
    prepare_parser.add_argument("--rollout", type=Path)

    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--state", type=Path, required=True)
    verify_parser.add_argument("--state-sha256", required=True)
    verify_parser.add_argument("--rollout", type=Path)
    verify_parser.add_argument("--base-evidence", type=Path)
    verify_parser.add_argument("--output", type=Path, required=True)
    verify_parser.add_argument("--min-orphan-age-seconds", type=int, default=3600)

    args = parser.parse_args()
    settings = Settings.from_env()
    try:
        if args.command == "prepare":
            result = prepare(settings, args.state, rollout_path=args.rollout)
            print(json.dumps({"status": "prepared", **result}, indent=2))
        else:
            result = verify(
                settings,
                args.state,
                args.output,
                args.base_evidence,
                max(300, args.min_orphan_age_seconds),
                state_sha256=args.state_sha256,
                rollout_path=args.rollout,
            )
            print(json.dumps({"written": str(args.output), **result}, indent=2))
    except (DeletionFailure, OSError, ValueError, PreflightFailure, StagingReleaseEvidenceError, CoworkerError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
