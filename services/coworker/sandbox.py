from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from datetime import timedelta
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import func, or_, select

from scripts.fly_stdio_profile import (
    EXECUTOR_CONTRACT as STDIO_EXECUTOR_CONTRACT, PROFILE as STDIO_PROFILE,
    canonical_bytes, parse_stdio_plan, validate_stdio_receipt,
)

from .errors import CoworkerError
from .access_policy import require_work_access
from .interactive_artifacts import (
    create_preview_token,
    validate_static_preview_html,
    verify_preview_token,
)
from .models import (
    Account, AgentCodeProposal, AgentCodeReview, AgentRun, Artifact, AuditEvent, DocumentVersion,
    FlyPatchProposal, FlyWorkspaceManifest, Project, SandboxExecution, SandboxSession, Workspace, utcnow,
)
from .repository import aware, iso, not_found
from .sandbox_schemas import SandboxExecutionCreate, SandboxSessionCreate


TERMINAL_SANDBOX_STATES = {"cancelled", "completed", "expired", "failed"}
ACTIVE_SANDBOX_STATES = {"prepared", "queued", "running"}
SANDBOX_POLICY_VERSION = "sandbox-control-v1"


def _digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


REPOSITORY_EXECUTOR_CONTRACT = "bwrap-python311-unittest-v2"
REPOSITORY_CONTRACTS = {"python_unittest": REPOSITORY_EXECUTOR_CONTRACT, STDIO_PROFILE: STDIO_EXECUTOR_CONTRACT}
_STDIO_PLAN_TEXT_FIELDS = (
    "case_manifest_path", "case_manifest_sha256", "plan_sha256", "entrypoint", "case_manifest_version_id",
)


def _execution_test_identity(execution: SandboxExecution) -> tuple[str | None, dict | None]:
    """Read only server-derived identity; never copy oracle input or expectations."""
    if execution.kind != "repository_test":
        return None, None
    spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
    result = execution.result if isinstance(execution.result, dict) else {}
    profile = spec.get("fly_test_profile", result.get("test_profile"))
    if profile is None:
        contract = spec.get("repository_executor_contract", result.get("executor_contract"))
        profile = next((name for name, value in REPOSITORY_CONTRACTS.items() if value == contract), None)
    if not isinstance(profile, str) or profile not in REPOSITORY_CONTRACTS:
        return None, None
    if profile != STDIO_PROFILE:
        return profile, None
    plan = spec.get("fly_stdio", result.get("stdio_plan"))
    if (not isinstance(plan, dict)
            or any(type(plan.get(key)) is not str for key in _STDIO_PLAN_TEXT_FIELDS)
            or type(plan.get("declared_cases")) is not int or not 1 <= plan["declared_cases"] <= 8
            or not isinstance(plan.get("case_ids"), list) or len(plan["case_ids"]) != plan["declared_cases"]
            or any(type(value) is not str for value in plan["case_ids"])):
        return profile, None
    return profile, {**{key: plan[key] for key in _STDIO_PLAN_TEXT_FIELDS},
                     "case_ids": list(plan["case_ids"]), "declared_cases": plan["declared_cases"]}


def _scrubbed_execution_spec(execution: SandboxExecution) -> dict:
    profile, plan = _execution_test_identity(execution)
    # Existing Python/unittest histories retain their exact scrub marker.
    # Only the new profile keeps its bounded non-secret identity on cancellation.
    scrubbed = {"source_scrubbed": True}
    if profile == STDIO_PROFILE:
        scrubbed["fly_test_profile"] = profile
        if plan is not None:
            scrubbed["fly_stdio"] = plan
    return scrubbed


def _repository_stdio_plan(files: list[dict], runners: list[dict], cpu_seconds: int) -> dict:
    try:
        path = runners[0]["files"][0]
        manifest = next(item for item in files if item["path"] == path)
        return parse_stdio_plan(manifest["content"], [item["path"] for item in files], path,
                                cpu_seconds=cpu_seconds)
    except (ValueError, TypeError, KeyError, IndexError, StopIteration, UnicodeError):
        raise CoworkerError("fly_stdio_manifest_invalid", "Select a valid, nonempty stdin/stdout case manifest within the suite CPU budget.", 422) from None


def _stdio_metadata(files: list[dict], plan: dict) -> dict:
    manifest = next(item for item in files if item["path"] == plan["case_manifest_path"])
    return {key: plan[key] for key in ("case_manifest_path", "case_manifest_sha256", "plan_sha256", "entrypoint")} | {
        "case_manifest_version_id": manifest["version_id"],
        "case_ids": [case["id"] for case in plan["cases"]], "declared_cases": len(plan["cases"]),
    }


def _repository_contract(spec: dict) -> str | None:
    profile = spec.get("fly_test_profile", "python_unittest")
    return REPOSITORY_CONTRACTS.get(profile) if isinstance(profile, str) else None


def _build_repository_test_source(files: list[dict], runners: list[dict], wall_seconds: int,
                                  *, cpu_seconds: int | None = None) -> str:
    """Serialize verified inputs; executable harness code is owned by the worker.

    Node/TypeScript profiles are intentionally unavailable until their exact
    image, memory policy and result contract are independently qualified.
    """
    from .fly_workspace import validate_fly_path

    if not isinstance(files, list) or not 1 <= len(files) <= 12:
        raise CoworkerError("fly_workspace_file_invalid", "Select 1–12 Fly files for testing.", 422)
    normalized_files = []
    total_bytes = 0
    seen = set()
    for item in files:
        path = validate_fly_path(item.get("path", ""))
        content = item.get("content")
        if path in seen or not isinstance(content, str):
            raise CoworkerError("fly_workspace_file_invalid", "A Fly test file is duplicated or not text.", 422)
        seen.add(path)
        raw = content.encode("utf-8")
        if b"\x00" in raw or len(raw) > 262144:
            raise CoworkerError("fly_workspace_file_invalid", "A Fly test file is binary or oversized.", 422)
        total_bytes += len(raw)
        if total_bytes > 524288:
            raise CoworkerError("fly_workspace_too_large", "The Fly test snapshot exceeds its byte limit.", 413)
        normalized_files.append({
            "path": path,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "byte_size": len(raw),
            "content_b64": base64.b64encode(raw).decode("ascii"),
        })
    if not isinstance(runners, list) or len(runners) != 1 or not isinstance(runners[0], dict):
        raise CoworkerError("fly_test_runner_invalid", "Select one supported Python test profile.", 422)
    runner = runners[0]
    profile = runner.get("kind")
    paths = runner.get("files")
    if (
        set(runner) != {"kind", "files"}
        or not isinstance(profile, str) or profile not in REPOSITORY_CONTRACTS
        or not isinstance(paths, list) or not 1 <= len(paths) <= (1 if profile == STDIO_PROFILE else 12)
        or any(not isinstance(path, str) or path not in seen
               or (profile == "python_unittest" and not path.endswith(".py")) for path in paths)
        or len(paths) != len(set(paths))
    ):
        raise CoworkerError("fly_test_runner_invalid", "Select exact workspace inputs for the supported test profile.", 422)
    if profile == STDIO_PROFILE:
        _repository_stdio_plan(files, runners, cpu_seconds)
    return json.dumps({
        "version": 3 if profile == STDIO_PROFILE else 2,
        "files": sorted(normalized_files, key=lambda item: item["path"]),
        "runners": [{"kind": profile, "files": sorted(paths)}],
        "wall_seconds": max(1, min(int(wall_seconds), 120)),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validated_repository_result(value: object, exit_code: int) -> dict:
    from pydantic import ValidationError
    from .sandbox_schemas import SandboxRepositoryTestResult

    try:
        result = SandboxRepositoryTestResult.model_validate(value).model_dump()
    except (ValidationError, TypeError, ValueError):
        raise CoworkerError("sandbox_repository_result_invalid", "The repository test receipt is missing or invalid.", 409) from None
    passed = result["outcome"] == "passed"
    if passed != (exit_code == 0) or (passed and (
        result["tests_run"] <= result["skipped"] or result["failures"] or result["errors"]
    )):
        raise CoworkerError("sandbox_repository_result_invalid", "The repository test receipt does not prove completed tests.", 409)
    return result


def _validated_stdio_result(value: object, plan: dict, snapshot_sha256: str, attempt: int,
                            limits: dict, exit_code: int, elapsed_ms: int) -> dict:
    try:
        result = validate_stdio_receipt(value, plan, snapshot_sha256, attempt, limits["output_bytes"])
        if (type(exit_code) is not int or type(elapsed_ms) is not int
                or not 0 <= elapsed_ms <= limits["wall_seconds"] * 1000
                or sum(case["elapsed_ms"] for case in result["cases"]) > elapsed_ms
                or (result["outcome"] == "passed") != (exit_code == 0)):
            raise ValueError("The functional result does not match its suite limits or outcome")
        return result
    except (ValueError, TypeError, KeyError):
        raise CoworkerError("sandbox_repository_result_invalid", "The functional receipt does not prove the complete original cases within their limits.", 409) from None


class SandboxRepository:
    """Durable PA-08 control plane for separately isolated execution.

    The API process never executes generated code. Source remains untrusted and
    may be leased only to the separately authenticated sandbox worker. Results
    are accepted only with the exact isolation contract and are still marked
    untrusted for downstream consumers.
    """

    def __init__(self, sessions, settings, storage):
        self.sessions = sessions
        self.settings = settings
        self.storage = storage

    def _require_enabled(self) -> None:
        if not self.settings.code_execution_enabled:
            raise CoworkerError(
                "sandbox_disabled",
                "Sandboxed computation is not enabled in this deployment.",
                503,
            )

    def _policy(self) -> dict:
        return {
            "version": SANDBOX_POLICY_VERSION,
            "network": "none",
            "dependencies": [],
            "mounts": [],
            "host_filesystem": False,
            "docker_socket": False,
            "production_secrets": False,
            "connector_credentials": False,
            "privileged_api_bridge": False,
            "resource_limits": {
                "wall_seconds": self.settings.sandbox_wall_seconds,
                "cpu_seconds": self.settings.sandbox_cpu_seconds,
                "memory_mb": self.settings.sandbox_memory_mb,
                "disk_mb": self.settings.sandbox_disk_mb,
                "output_bytes": self.settings.sandbox_max_output_bytes,
            },
            "artifacts": {
                "interactive_html": {
                    "path": "/tmp/shuddho-preview.html",
                    "content_type": "text/html; charset=utf-8",
                    "max_bytes": self.settings.sandbox_artifact_max_bytes,
                },
            },
            "executor": {
                "contract": "bwrap-python311-v1",
                "network_namespace": "private_empty",
                "filesystem": "minimal_readonly_runtime",
                "environment": "cleared",
                "packages": "stdlib_only",
            },
        }

    def _repository_policy(self, contract: str = REPOSITORY_EXECUTOR_CONTRACT) -> dict:
        policy = self._policy()
        policy["executor"]["contract"] = contract
        return policy

    def _repository_sources(self, db, owner: str, project_id: str, manifest,
                            patch_proposal_id: str | None) -> list[dict]:
        from .fly_workspace import FlyWorkspaceService

        if patch_proposal_id is not None:
            proposal = db.scalar(select(FlyPatchProposal).where(
                FlyPatchProposal.id == patch_proposal_id,
                FlyPatchProposal.owner_id == owner,
                FlyPatchProposal.project_id == project_id,
                FlyPatchProposal.state == "applied",
            ))
            if (proposal is None or proposal.applied_revision != manifest.revision
                    or proposal.applied_manifest_sha256 != manifest.sha256):
                raise CoworkerError("fly_repository_proposal_mismatch", "Tests require the exact applied Fly patch.", 409)
        return FlyWorkspaceService(self.sessions, self.settings, self.storage, github=None).validate_manifest_sources(
            db, owner, project_id, manifest, lock=True, verify_bytes=True,
        )

    def _repository_claim_denial(self, db, execution: SandboxExecution) -> str | None:
        if execution.kind != "repository_test":
            return None
        if not self.settings.fly_repository_execution_enabled:
            return "fly_repository_execution_disabled"
        spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
        # AuditEvent's Account FK also takes KEY SHARE at completion. Acquire
        # that owner lock before Project, matching Account -> Project erasure
        # and edits without serializing unrelated workers against one another.
        if db.scalar(select(Account.id).where(
            Account.id == execution.owner_id,
        ).with_for_update(read=True, key_share=True)) is None:
            return "fly_repository_source_mismatch"
        project = db.scalar(select(Project).where(
            Project.id == execution.fly_project_id, Project.owner_id == execution.owner_id,
            Project.deleted.is_(False),
        ).with_for_update())
        manifest = db.scalar(select(FlyWorkspaceManifest).where(
            FlyWorkspaceManifest.project_id == execution.fly_project_id,
            FlyWorkspaceManifest.owner_id == execution.owner_id,
        ).with_for_update())
        if (project is None or manifest is None
                or manifest.revision != execution.fly_workspace_revision
                or manifest.sha256 != execution.fly_manifest_sha256
                or _repository_contract(spec) is None
                or spec.get("repository_executor_contract") != _repository_contract(spec)
                or spec.get("fly_project_id") != execution.fly_project_id
                or spec.get("fly_workspace_revision") != execution.fly_workspace_revision
                or spec.get("fly_manifest_sha256") != execution.fly_manifest_sha256
                or spec.get("fly_patch_proposal_id") != execution.fly_patch_proposal_id
                or spec.get("fly_request_fingerprint") != execution.fly_request_fingerprint):
            return "fly_repository_source_mismatch"
        try:
            files = self._repository_sources(db, execution.owner_id, execution.fly_project_id,
                manifest, execution.fly_patch_proposal_id)
            expected = _build_repository_test_source(files, spec.get("fly_test_runners"),
                self.settings.sandbox_wall_seconds, cpu_seconds=self.settings.sandbox_cpu_seconds)
            if spec["fly_test_runners"][0]["kind"] != spec.get("fly_test_profile", "python_unittest"):
                return "fly_repository_source_mismatch"
            if _repository_contract(spec) == STDIO_EXECUTOR_CONTRACT:
                plan = _repository_stdio_plan(files, spec["fly_test_runners"], self.settings.sandbox_cpu_seconds)
                if spec.get("fly_stdio") != _stdio_metadata(files, plan):
                    return "fly_repository_source_mismatch"
        except CoworkerError as error:
            return error.code
        except Exception:
            return "fly_repository_source_unavailable"
        if (spec.get("source") != expected
                or execution.source_sha256 != hashlib.sha256(expected.encode("utf-8")).hexdigest()
                or execution.source_bytes != len(expected.encode("utf-8"))):
            return "fly_repository_source_mismatch"
        return None

    @staticmethod
    def _repository_evidence(execution: SandboxExecution) -> dict:
        if execution.kind != "repository_test":
            return {}
        spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
        return {
            "fly_project_id": execution.fly_project_id,
            "fly_workspace_revision": execution.fly_workspace_revision,
            "fly_manifest_sha256": execution.fly_manifest_sha256,
            "fly_patch_proposal_id": execution.fly_patch_proposal_id,
            "test_runners": spec.get("fly_test_runners", []),
            "test_profile": spec.get("fly_test_profile", "python_unittest"),
            "stdio_plan": spec.get("fly_stdio"),
            # Arbitrary project Python shares the framework interpreter. Its
            # receipt is an untrusted report, not authenticated test completion.
            "test_result_verified": False,
            "test_evidence_trust": "untrusted_framework_report",
        }

    def _reject_repository_execution(self, db, execution, session, now, code: str,
                                     *, cleanup_required: bool) -> None:
        execution.result = {**self._repository_evidence(execution), "execution_kind": execution.kind,
                            "output_trust": "untrusted"}
        execution.state = "failed"
        execution.error_code = code
        execution.request_spec = _scrubbed_execution_spec(execution)
        execution.finished_at = now
        execution.lease_until = None
        execution.claimed_by = None
        session.state = "failed"
        session.cleanup_state = "required" if cleanup_required else "not_required"
        session.updated_at = now
        db.add(AuditEvent(id=str(uuid4()), owner_id=execution.owner_id,
                         resource_id=session.id, action="fly_repository_tests.source_rejected"))

    def _expire_stale_sessions(self, db, owner: str | None = None) -> None:
        now = utcnow()
        query = select(SandboxSession).where(
            SandboxSession.state.not_in(tuple(TERMINAL_SANDBOX_STATES)),
            SandboxSession.expires_at <= now,
        )
        if owner is not None:
            query = query.where(SandboxSession.owner_id == owner)
        rows = db.scalars(query.order_by(SandboxSession.id).with_for_update()).all()
        for row in rows:
            row.state = "expired"
            row.cancel_requested = True
            row.cleanup_state = "not_required"
            row.updated_at = now
            for execution in db.scalars(select(SandboxExecution).where(
                SandboxExecution.session_id == row.id,
                SandboxExecution.state.in_(("prepared", "running")),
            ).order_by(SandboxExecution.id).with_for_update()).all():
                if execution.state == "running":
                    row.cleanup_state = "required"
                execution.state = "failed"
                execution.error_code = "session_expired"
                execution.request_spec = _scrubbed_execution_spec(execution)
                execution.finished_at = now
                execution.lease_until = None
                execution.claimed_by = None
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=row.owner_id,
                resource_id=row.id,
                action="sandbox_session.expired",
            ))

    def _session_dto(self, row: SandboxSession) -> dict:
        state = row.state
        if state not in TERMINAL_SANDBOX_STATES and aware(row.expires_at) <= utcnow():
            state = "expired"
        return {
            "id": row.id,
            "purpose": row.purpose,
            "runtime": row.runtime,
            "state": state,
            "cancel_requested": row.cancel_requested,
            "cleanup_state": row.cleanup_state,
            "created_at": iso(row.created_at),
            "updated_at": iso(row.updated_at),
            "expires_at": iso(row.expires_at),
            "policy": dict(row.execution_policy or {}),
            "execution": {
                "executor_attached": state == "running",
                "code_executed": row.cleanup_state == "verified_destroyed",
                "planner_tool_registered": False,
                "source_trust": "untrusted",
            },
        }

    @staticmethod
    def _execution_dto(row: SandboxExecution) -> dict:
        profile, plan = _execution_test_identity(row)
        return {
            "id": row.id,
            "sequence": row.sequence,
            "kind": row.kind,
            "test_profile": profile,
            "stdio_plan": plan,
            "source_sha256": row.source_sha256,
            "source_bytes": row.source_bytes,
            "state": row.state,
            "error_code": row.error_code,
            "attempts": int(row.attempts or 0),
            "result": dict(row.result or {}),
            "created_at": iso(row.created_at),
            "started_at": iso(row.started_at) if row.started_at else None,
            "finished_at": iso(row.finished_at) if row.finished_at else None,
            "fly_project_id": row.fly_project_id,
            "fly_workspace_revision": row.fly_workspace_revision,
            "fly_manifest_sha256": row.fly_manifest_sha256,
            "fly_patch_proposal_id": row.fly_patch_proposal_id,
        }

    def create(self, owner: str, request: SandboxSessionCreate, idempotency_key: str) -> tuple[dict, bool]:
        self._require_enabled()
        fingerprint = _digest({"purpose": request.purpose, "runtime": request.runtime})
        # Maintenance takes worker session/execution locks. Commit it before
        # owner admission so Account never waits on a worker row (interactive
        # completion acquires Account after its execution/session locks).
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
        with self.sessions.begin() as db:
            # Every path creating a session shares this owner capacity lock.
            account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
            workspace_id = db.scalar(select(Workspace.id).where(Workspace.owner_id == owner))
            if account is None or workspace_id is None:
                raise not_found()
            previous = db.scalar(select(SandboxSession).where(
                SandboxSession.owner_id == owner,
                SandboxSession.idempotency_key == idempotency_key,
            ))
            if previous is not None:
                if previous.fingerprint != fingerprint:
                    raise CoworkerError(
                        "idempotency_conflict",
                        "This request key belongs to a different sandbox session.",
                        409,
                    )
                return self._session_dto(previous), False
            active = db.scalar(select(func.count()).select_from(SandboxSession).where(
                SandboxSession.owner_id == owner,
                SandboxSession.state.in_(tuple(ACTIVE_SANDBOX_STATES)),
                SandboxSession.expires_at > utcnow(),
            )) or 0
            if active >= self.settings.max_active_sandbox_sessions:
                raise CoworkerError(
                    "sandbox_session_limit",
                    "Close an active sandbox session before starting another.",
                    429,
                )
            now = utcnow()
            require_work_access(db, self.settings, owner, operation="sandbox.create")
            row = SandboxSession(
                id=str(uuid4()),
                owner_id=owner,
                workspace_id=workspace_id,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                purpose=request.purpose,
                runtime=request.runtime,
                state="prepared",
                execution_policy=self._policy(),
                cancel_requested=False,
                cleanup_state="pending",
                created_at=now,
                updated_at=now,
                expires_at=now + timedelta(seconds=self.settings.sandbox_session_ttl_seconds),
            )
            db.add(row)
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=row.id,
                action="sandbox_session.prepared",
            ))
            db.flush()
            return self._session_dto(row), True

    def _reviewed_code_claim_denial(self, db, execution: SandboxExecution, session: SandboxSession, now) -> str | None:
        """Recheck exact human consent before any proposal-linked worker use.

        The trusted SQL FK is assigned by the server, never from request_spec.
        Existing direct-user source has no proposal FK and retains its current
        independent sandbox policy. This guard cannot create an execution.
        """
        proposal_id = execution.agent_code_proposal_id
        if proposal_id is None:
            return None
        if (
            not self.settings.code_proposal_dispatch_enabled
            or not self.settings.agent_runtime_v3_enabled
            or not self.settings.agent_sandbox_tool_enabled
            or not self.settings.code_execution_enabled
            or execution.kind != "python"
            or session.purpose != "code_task"
            or execution.owner_id != session.owner_id
            or not isinstance(session.execution_policy, dict)
            or session.execution_policy != self._policy()
        ):
            return "code_review_ineligible"
        # Serialize against owner review/revoke: run -> proposal -> review.
        # The worker already owns its execution and session row locks.
        run_id = db.scalar(select(AgentCodeProposal.run_id).where(
            AgentCodeProposal.id == proposal_id,
            AgentCodeProposal.owner_id == execution.owner_id,
        ))
        if run_id is None:
            return "code_review_ineligible"
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == run_id,
            AgentRun.owner_id == execution.owner_id,
            AgentRun.workspace_id == session.workspace_id,
        ).with_for_update())
        if run is None:
            return "code_review_ineligible"
        proposal = db.scalar(select(AgentCodeProposal).where(
            AgentCodeProposal.id == proposal_id,
            AgentCodeProposal.run_id == run.id,
            AgentCodeProposal.owner_id == execution.owner_id,
        ).with_for_update())
        if proposal is None:
            return "code_review_ineligible"
        review = db.scalar(select(AgentCodeReview).where(
            AgentCodeReview.proposal_id == proposal_id,
            AgentCodeReview.run_id == run.id,
            AgentCodeReview.owner_id == execution.owner_id,
        ).with_for_update())
        # Approval may have expired while Run/Proposal/Review was contested.
        now = utcnow()
        if (
            review is None
            or review.decision != "approve"
            or review.revoked_at is not None
            or aware(review.expires_at) <= now
            or proposal.state != "unreviewed"
            or aware(proposal.expires_at) <= now
            or review.review_sha256 != proposal.review_sha256
        ):
            return "code_review_ineligible"
        try:
            from .agent_repository import AgentRepository
            from .code_proposal_schemas import (
                CodeProposalEnvelope, canonicalize_transport_code_proposal,
            )
            envelope = canonicalize_transport_code_proposal(
                CodeProposalEnvelope.model_validate(proposal.snapshot)
            )
            spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
            # New trusted dispatches store only an immutable proposal link.
            # Fetch source from the still-live, locked proposal; revocation
            # erases that single DB copy before any subsequent worker claim.
            referenced_source = (
                spec.get("reviewed_source_ref") is True
                and "source" not in spec
            )
            source = envelope.source if referenced_source else spec.get("source")
            if (
                envelope.review_sha256() != proposal.review_sha256
                or envelope.source != source
                or envelope.source_sha256 != execution.source_sha256
                or len(envelope.source.encode("utf-8")) != execution.source_bytes
                or envelope.owner_id != execution.owner_id
                # The present isolated worker has no reviewed private-input
                # mount implementation. Never claim source-only execution
                # as though attached input bytes were present.
                or envelope.input_versions
            ):
                return "code_review_ineligible"
            limits = envelope.limits
            current = self._policy()["resource_limits"]
            if (
                current["cpu_seconds"] > limits.cpu_seconds
                or current["wall_seconds"] > limits.wall_seconds
                or current["memory_mb"] > limits.memory_mb
                or current["disk_mb"] > limits.disk_mb
                or current["output_bytes"] > limits.stdout_bytes
            ):
                return "code_review_ineligible"
            AgentRepository(self.sessions, self.settings)._verify_persisted_code_review_source(
                db, run, proposal,
            )
        except (CoworkerError, ValueError, TypeError, UnicodeError, AttributeError):
            return "code_review_ineligible"
        return None

    @staticmethod
    def _reject_reviewed_claim(db, execution: SandboxExecution, session: SandboxSession, now, reason: str) -> None:
        was_running = execution.state == "running" and execution.claimed_by is not None
        execution.state = "failed"
        execution.error_code = reason
        execution.request_spec = _scrubbed_execution_spec(execution)
        execution.finished_at = now
        execution.lease_until = None
        execution.claimed_by = None
        session.state = "failed"
        session.cleanup_state = "required" if was_running else "not_required"
        session.updated_at = now
        db.add(AuditEvent(
            id=str(uuid4()), owner_id=execution.owner_id,
            resource_id=session.id, action="sandbox_execution.review_claim_rejected",
        ))

    def claim_executions(
        self, worker_id: str, limit: int = 1, supported_kinds: list[str] | tuple[str, ...] | None = None,
        repository_executor_contract: str | None = None,
        repository_executor_contracts: list[str] | None = None,
    ) -> list[dict]:
        self._require_enabled()
        if not worker_id or len(worker_id) > 64:
            raise CoworkerError("sandbox_worker_invalid", "The sandbox worker identity is invalid.", 403)
        supported = tuple(supported_kinds or ("python",))
        if not supported or len(set(supported)) != len(supported) or not set(supported).issubset({"python", "repository_test"}):
            raise CoworkerError("sandbox_worker_capability_invalid", "The sandbox worker advertised unsupported execution kinds.", 422)
        contracts = repository_executor_contracts
        if contracts is None:
            contracts = [repository_executor_contract] if repository_executor_contract is not None else []
        elif (type(contracts) is not list or not 1 <= len(contracts) <= len(REPOSITORY_CONTRACTS)):
            raise CoworkerError("sandbox_worker_capability_invalid", "Advertise a bounded list of exact repository executor contracts.", 422)
        if (any(type(value) is not str or value not in REPOSITORY_CONTRACTS.values() for value in contracts)
                or len(set(contracts)) != len(contracts)
                or (repository_executor_contract is not None and (
                    repository_executor_contract != REPOSITORY_EXECUTOR_CONTRACT
                    or repository_executor_contract not in contracts))):
            raise CoworkerError("sandbox_worker_capability_invalid", "The sandbox worker advertised inconsistent repository contracts.", 422)
        if not contracts:
            supported = tuple(kind for kind in supported if kind != "repository_test")
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db)
            now = utcnow()
            exhausted = db.scalars(
                select(SandboxExecution)
                .join(SandboxSession, SandboxSession.id == SandboxExecution.session_id)
                .where(
                    SandboxExecution.state == "running",
                    SandboxExecution.lease_until.is_not(None),
                    SandboxExecution.lease_until < now,
                    SandboxExecution.attempts >= self.settings.sandbox_execution_max_attempts,
                    SandboxSession.state.not_in(tuple(TERMINAL_SANDBOX_STATES)),
                )
                .with_for_update(of=SandboxSession, skip_locked=True)
            ).all()
            for execution in exhausted:
                execution = db.scalar(select(SandboxExecution).where(
                    SandboxExecution.id == execution.id,
                ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
                now = utcnow()
                if (execution is None or execution.state != "running"
                        or execution.lease_until is None or aware(execution.lease_until) >= now
                        or execution.attempts < self.settings.sandbox_execution_max_attempts):
                    continue
                session = db.get(SandboxSession, execution.session_id)
                execution.state = "failed"
                execution.error_code = "sandbox_worker_lost"
                execution.request_spec = _scrubbed_execution_spec(execution)
                execution.finished_at = now
                execution.lease_until = None
                execution.claimed_by = None
                if session is not None:
                    session.state = "failed"
                    session.cleanup_state = "required"
                    session.updated_at = now
                    db.add(AuditEvent(
                        id=str(uuid4()),
                        owner_id=execution.owner_id,
                        resource_id=session.id,
                        action="sandbox_execution.worker_lost",
                    ))
            rows = db.scalars(
                select(SandboxExecution)
                .join(SandboxSession, SandboxSession.id == SandboxExecution.session_id)
                .where(
                    SandboxSession.cancel_requested.is_(False),
                    SandboxSession.expires_at > now,
                    SandboxSession.state.not_in(tuple(TERMINAL_SANDBOX_STATES)),
                    SandboxExecution.attempts < self.settings.sandbox_execution_max_attempts,
                    SandboxExecution.state.in_(("prepared", "running")),
                    SandboxExecution.kind.in_(supported),
                    # Filter before LIMIT: an older worker must neither consume
                    # a new-profile attempt nor starve behind its queue rows.
                    or_(SandboxExecution.kind != "repository_test",
                        SandboxExecution.request_spec["repository_executor_contract"].as_string().in_(contracts)),
                    or_(SandboxExecution.lease_until.is_(None), SandboxExecution.lease_until < now),
                )
                .order_by(SandboxExecution.created_at)
                .limit(max(1, min(limit, 10)))
                .with_for_update(of=SandboxSession, skip_locked=True)
            ).all()
            candidates: list[tuple[SandboxExecution, SandboxSession, dict]] = []
            source_deadlines = {}
            for execution in rows:
                # The join locks only Session. Re-read Execution after its own
                # lock so a stale join snapshot cannot steal a renewed claim.
                execution = db.scalar(select(SandboxExecution).where(
                    SandboxExecution.id == execution.id,
                ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
                now = utcnow()
                if (execution is None or execution.state not in {"prepared", "running"}
                        or execution.kind not in supported
                        or (execution.kind == "repository_test" and (
                            not isinstance(execution.request_spec, dict)
                            or execution.request_spec.get("repository_executor_contract") not in contracts))
                        or execution.attempts >= self.settings.sandbox_execution_max_attempts
                        or (execution.lease_until is not None and aware(execution.lease_until) >= now)):
                    continue
                session = db.get(SandboxSession, execution.session_id)
                if session is None:
                    continue
                try:
                    require_work_access(db, self.settings, execution.owner_id, operation="sandbox.execute")
                except CoworkerError as error:
                    if error.code == "entitlement_unavailable":
                        execution.lease_until = now + timedelta(seconds=30)
                        continue
                    if error.code != "paid_access_required":
                        raise
                    execution.state, execution.error_code, execution.finished_at = "failed", error.code, now
                    execution.request_spec = _scrubbed_execution_spec(execution)
                    execution.lease_until = None
                    execution.claimed_by = None
                    session.state, session.cleanup_state = "failed", "required"
                    session.updated_at = now
                    continue
                # Expiry may pass after candidate selection but before this
                # fresh per-execution clock. Persist the parent transition
                # before consuming an attempt, preserving cleanup obligations.
                if (session.state not in TERMINAL_SANDBOX_STATES
                        and not session.cancel_requested
                        and aware(session.expires_at) <= now):
                    self._worker_stop_reason(execution, session, now)
                    continue
                # The query selected all rows before this loop. An earlier
                # sibling may have failed source integrity and closed the
                # shared session *during this same transaction*. Never let a
                # later candidate reset it to running or receive source.
                if (
                    session.state in TERMINAL_SANDBOX_STATES
                    or session.cancel_requested
                    or aware(session.expires_at) <= now
                ):
                    if execution.state in {"prepared", "running"}:
                        if execution.state == "running":
                            session.cleanup_state = "required"
                        execution.state = "failed"
                        execution.error_code = "sandbox_session_closed"
                        execution.request_spec = _scrubbed_execution_spec(execution)
                        execution.finished_at = now
                        execution.lease_until = None
                        execution.claimed_by = None
                        session.updated_at = now
                    continue
                if execution.agent_code_proposal_id is not None:
                    # An earlier candidate/audit can already hold Account.
                    # Reviewed dispatch/planner locks Run -> Account. Never
                    # wait in reverse; defer a busy Run without consuming an
                    # attempt or treating current approval as revoked.
                    run_id = db.scalar(select(AgentCodeProposal.run_id).where(
                        AgentCodeProposal.id == execution.agent_code_proposal_id,
                        AgentCodeProposal.owner_id == execution.owner_id,
                    ))
                    run_query = select(AgentRun.id).where(
                        AgentRun.id == run_id, AgentRun.owner_id == execution.owner_id,
                    )
                    if (run_id is not None and db.scalar(run_query) is not None
                            and db.scalar(run_query.with_for_update(skip_locked=True)) is None):
                        continue
                if execution.state == "running" and execution.lease_until and aware(execution.lease_until) < now:
                    db.add(AuditEvent(
                        id=str(uuid4()),
                        owner_id=execution.owner_id,
                        resource_id=session.id,
                        action="sandbox_execution.lease_recovered",
                    ))
                execution.state = "running"
                execution.attempts = int(execution.attempts or 0) + 1
                execution.claimed_by = worker_id
                execution.lease_until = now + timedelta(seconds=self.settings.sandbox_worker_lease_seconds)
                execution.started_at = execution.started_at or now
                session.state = "running"
                session.cleanup_state = "pending"
                session.updated_at = now
                # Authority is consumed when the worker claims an execution,
                # not when a request was first prepared. Never hand the
                # sandbox altered stored source even when its length matches.
                spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
                expected_policy = self._repository_policy(_repository_contract(spec)) if execution.kind == "repository_test" else self._policy()
                source_limit = (
                    self.settings.fly_max_repository_execution_source_bytes
                    if execution.kind == "repository_test"
                    else self.settings.sandbox_max_source_bytes
                )
                if (
                    execution.agent_code_proposal_id is not None
                    and spec.get("reviewed_source_ref") is True
                ):
                    rejection = self._reviewed_code_claim_denial(db, execution, session, now)
                    if rejection is not None:
                        self._reject_reviewed_claim(db, execution, session, now, rejection)
                        continue
                    proposal = db.get(AgentCodeProposal, execution.agent_code_proposal_id)
                    source = proposal.snapshot.get("source") if (
                        proposal is not None and isinstance(proposal.snapshot, dict)
                    ) else None
                else:
                    source = spec.get("source")
                fly_metadata_valid = True
                if execution.kind == "repository_test":
                    rejection = self._repository_claim_denial(db, execution)
                    if rejection is not None:
                        self._reject_repository_execution(db, execution, session, now, rejection,
                            cleanup_required=execution.attempts > 1)
                        continue
                    current_project = db.scalar(select(Project).where(
                        Project.id == execution.fly_project_id,
                        Project.owner_id == execution.owner_id,
                        Project.deleted.is_(False),
                    ))
                    current_manifest = db.scalar(select(FlyWorkspaceManifest).where(
                        FlyWorkspaceManifest.owner_id == execution.owner_id,
                        FlyWorkspaceManifest.project_id == execution.fly_project_id,
                    ))
                    fly_metadata_valid = (
                        current_project is not None
                        and current_manifest is not None
                        and current_manifest.revision == execution.fly_workspace_revision
                        and current_manifest.sha256 == execution.fly_manifest_sha256
                        and self.settings.fly_repository_execution_enabled
                        and execution.agent_code_proposal_id is None
                        and isinstance(execution.fly_project_id, str)
                        and isinstance(execution.fly_workspace_revision, int)
                        and execution.fly_workspace_revision > 0
                        and isinstance(execution.fly_manifest_sha256, str)
                        and len(execution.fly_manifest_sha256) == 64
                        and execution.fly_request_fingerprint == spec.get("fly_request_fingerprint")
                        and spec.get("fly_project_id") == execution.fly_project_id
                        and spec.get("fly_workspace_revision") == execution.fly_workspace_revision
                        and spec.get("fly_manifest_sha256") == execution.fly_manifest_sha256
                        and spec.get("fly_patch_proposal_id") == execution.fly_patch_proposal_id
                        and isinstance(spec.get("fly_test_runners"), list)
                    )
                    if fly_metadata_valid:
                        # These exact versions are already locked/verified.
                        # Their natural expiry still advances during later
                        # candidates, even while row mutation is excluded.
                        source_deadline = db.scalar(select(func.min(DocumentVersion.expires_at)).where(
                            DocumentVersion.owner_id == execution.owner_id,
                            DocumentVersion.id.in_([item["version_id"] for item in current_manifest.files]),
                        ))
                        fly_metadata_valid = source_deadline is not None
                        if source_deadline is not None:
                            source_deadlines[execution.id] = aware(source_deadline)
                try:
                    encoded = source.encode("utf-8") if isinstance(source, str) else None
                except UnicodeError:
                    encoded = None
                if (
                    not fly_metadata_valid
                    or not isinstance(source, str)
                    or not source
                    or encoded is None
                    or len(encoded) > source_limit
                    or execution.source_bytes != len(encoded)
                    or execution.source_sha256 != hashlib.sha256(encoded).hexdigest()
                    or spec.get("source_trust") != "untrusted"
                    or spec.get("policy_version") != SANDBOX_POLICY_VERSION
                    or not isinstance(session.execution_policy, dict)
                    or session.execution_policy != expected_policy
                    or session.fingerprint != _digest({
                        "purpose": session.purpose,
                        "runtime": session.runtime,
                    })
                ):
                    execution.state = "failed"
                    execution.error_code = "sandbox_source_integrity_failed"
                    execution.request_spec = _scrubbed_execution_spec(execution)
                    execution.finished_at = now
                    execution.lease_until = None
                    execution.claimed_by = None
                    session.state = "failed"
                    # A previous worker can still be tearing down after its
                    # lease expires; never claim cleanup is unnecessary then.
                    session.cleanup_state = (
                        "required" if execution.attempts > 1 else "not_required"
                    )
                    session.updated_at = now
                    db.add(AuditEvent(
                        id=str(uuid4()),
                        owner_id=execution.owner_id,
                        resource_id=session.id,
                        action="sandbox_execution.source_integrity_rejected",
                    ))
                    continue
                rejection = self._reviewed_code_claim_denial(db, execution, session, now)
                if rejection is not None:
                    self._reject_reviewed_claim(db, execution, session, now, rejection)
                    continue
                candidates.append((execution, session, {
                    "id": execution.id,
                    "sequence": execution.sequence,
                    "kind": execution.kind,
                    "runtime": session.runtime,
                    "purpose": session.purpose,
                    "source": source,
                    "source_sha256": execution.source_sha256,
                    "source_bytes": execution.source_bytes,
                    "attempt": execution.attempts,
                    "expires_at": iso(session.expires_at),
                    "policy": dict(session.execution_policy or {}),
                }))
            # A later candidate may wait on workspace/review authority after
            # an earlier one was checked. Publish the whole batch against one
            # current clock, with every candidate's rows still locked.
            now = utcnow()
            claimed: list[dict] = []
            for execution, session, value in candidates:
                if execution.id in source_deadlines and source_deadlines[execution.id] <= now:
                    self._reject_repository_execution(
                        db, execution, session, now, "fly_workspace_source_expired", cleanup_required=True,
                    )
                    continue
                if (session.state in TERMINAL_SANDBOX_STATES or session.cancel_requested
                        or aware(session.expires_at) <= now):
                    self._worker_stop_reason(execution, session, now)
                    continue
                execution.lease_until = now + timedelta(seconds=self.settings.sandbox_worker_lease_seconds)
                session.updated_at = now
                claimed.append(value)
            return claimed

    @staticmethod
    def _lock_worker_execution(db, execution_id: str) -> tuple[SandboxExecution, SandboxSession]:
        # Read only immutable binding columns before locking. Loading an ORM
        # execution here could retain stale state after a competing worker.
        binding = db.execute(select(SandboxExecution.session_id, SandboxExecution.owner_id).where(
            SandboxExecution.id == execution_id,
        )).first()
        if binding is None:
            raise not_found()
        session = db.scalar(select(SandboxSession).where(
            SandboxSession.id == binding.session_id,
            SandboxSession.owner_id == binding.owner_id,
        ).with_for_update())
        if session is None:
            raise not_found()
        execution = db.scalar(select(SandboxExecution).where(
            SandboxExecution.id == execution_id,
            SandboxExecution.session_id == session.id,
            SandboxExecution.owner_id == session.owner_id,
        ).with_for_update().execution_options(populate_existing=True))
        if execution is None:
            raise not_found()
        return execution, session

    @staticmethod
    def _require_worker_claim(execution, worker_id: str, attempt: int | None, now) -> None:
        if (
            execution.state != "running"
            or execution.claimed_by != worker_id
            or execution.lease_until is None
            or aware(execution.lease_until) <= now
            or (execution.kind == "repository_test" and (
                type(attempt) is not int or attempt != execution.attempts))
        ):
            raise CoworkerError(
                "sandbox_worker_claim_invalid",
                "This sandbox execution is not actively owned by this worker.",
                409,
            )

    @staticmethod
    def _worker_stop_reason(execution, session, now) -> str | None:
        if session.cancel_requested or session.state == "cancelled":
            if execution.state in {"prepared", "running"}:
                execution.state = "cancelled"
                execution.error_code = "session_cancelled"
                execution.request_spec = _scrubbed_execution_spec(execution)
                execution.finished_at = now
                execution.lease_until = None
                execution.claimed_by = None
            session.cleanup_state = "required"
            return "session_cancelled"
        if aware(session.expires_at) <= now:
            session.state = "expired"
            session.cancel_requested = True
            session.cleanup_state = "required"
            session.updated_at = now
            if execution.state in {"prepared", "running"}:
                execution.state = "failed"
                execution.error_code = "session_expired"
                execution.request_spec = _scrubbed_execution_spec(execution)
                execution.finished_at = now
                execution.lease_until = None
                execution.claimed_by = None
            return "session_expired"
        if session.state in TERMINAL_SANDBOX_STATES:
            # A different execution can fail the shared session after
            # this worker acquired its lease. A terminal session must
            # never renew that lease, even if cancellation/expiry is false.
            if execution.state in {"prepared", "running"}:
                execution.state = "failed"
                execution.error_code = "sandbox_session_closed"
                execution.request_spec = _scrubbed_execution_spec(execution)
                execution.finished_at = now
                execution.lease_until = None
                execution.claimed_by = None
            session.cleanup_state = "required"
            session.updated_at = now
            return "session_closed"
        return None

    def worker_control(self, worker_id: str, execution_id: str, *, attempt: int | None = None) -> dict:
        self._require_enabled()
        with self.sessions.begin() as db:
            execution, session = self._lock_worker_execution(db, execution_id)
            now = utcnow()
            stopped = self._worker_stop_reason(execution, session, now)
            if stopped is not None:
                return {"action": "stop", "reason": stopped}
            self._require_worker_claim(execution, worker_id, attempt, now)
            rejection = self._reviewed_code_claim_denial(db, execution, session, now)
            if rejection is not None:
                self._reject_reviewed_claim(db, execution, session, now, rejection)
                session.cleanup_state = "required"
                return {"action": "stop", "reason": "code_review_revoked"}
            rejection = self._repository_claim_denial(db, execution)
            if rejection is not None:
                self._reject_repository_execution(db, execution, session, now, rejection, cleanup_required=True)
                return {"action": "stop", "reason": "repository_source_revoked"}
            now = utcnow()
            stopped = self._worker_stop_reason(execution, session, now)
            if stopped is not None:
                return {"action": "stop", "reason": stopped}
            self._require_worker_claim(execution, worker_id, attempt, now)
            execution.lease_until = now + timedelta(seconds=self.settings.sandbox_worker_lease_seconds)
            session.updated_at = now
            return {"action": "continue", "lease_until": iso(execution.lease_until)}

    def _validated_artifact(self, session: SandboxSession, observation: dict, exit_code: int):
        artifact = observation.get("artifact")
        if exit_code != 0:
            if artifact is not None:
                raise CoworkerError(
                    "sandbox_artifact_invalid",
                    "Failed sandbox executions cannot publish artifacts.",
                    409,
                )
            return None
        if session.purpose != "interactive_artifact":
            if artifact is not None:
                raise CoworkerError(
                    "sandbox_artifact_invalid",
                    "This sandbox purpose cannot publish an interactive artifact.",
                    409,
                )
            return None
        if not isinstance(artifact, dict) or artifact.get("kind") != "interactive_html":
            raise CoworkerError(
                "sandbox_artifact_missing",
                "Interactive sandbox execution did not produce its required preview artifact.",
                409,
            )
        body_b64 = artifact.get("body_b64")
        declared_sha = artifact.get("sha256")
        declared_bytes = artifact.get("byte_size")
        if (
            not isinstance(body_b64, str)
            or not isinstance(declared_sha, str)
            or type(declared_bytes) is not int
        ):
            raise CoworkerError("sandbox_artifact_invalid", "Interactive artifact metadata is invalid.", 409)
        try:
            body = base64.b64decode(body_b64, validate=True)
        except (binascii.Error, ValueError):
            raise CoworkerError("sandbox_artifact_invalid", "Interactive artifact encoding is invalid.", 409) from None
        if (
            len(body) != declared_bytes
            or len(body) > self.settings.sandbox_artifact_max_bytes
            or hashlib.sha256(body).hexdigest() != declared_sha
        ):
            raise CoworkerError(
                "sandbox_artifact_integrity_failed",
                "Interactive artifact bytes did not match their verified manifest.",
                409,
            )
        validate_static_preview_html(body, self.settings.sandbox_artifact_max_bytes)
        return body, declared_sha

    def complete_execution(self, worker_id: str, execution_id: str, observation: dict) -> dict:
        # Reject a late worker result only *after* persisting the terminal state.
        # Raising from inside sessions.begin() rolls back source scrubbing and
        # lease revocation, leaving a cancelled/expired job incorrectly running.
        outcome = self._complete_execution(worker_id, execution_id, observation)
        if outcome.get("_rejected_session_closed") is True:
            raise CoworkerError(
                "sandbox_session_closed",
                "The sandbox session closed before this result could be accepted.",
                409,
            )
        return outcome

    @staticmethod
    def _reject_closed_completion(db, execution, session, now) -> bool:
        if (
            session.cancel_requested
            or session.state in TERMINAL_SANDBOX_STATES
            or aware(session.expires_at) <= now
        ):
            cancelled = session.cancel_requested or session.state == "cancelled"
            expired = session.state == "expired" or aware(session.expires_at) <= now
            execution.state = "cancelled" if cancelled else "failed"
            execution.error_code = (
                "session_cancelled" if cancelled
                else "session_expired" if expired
                else "sandbox_session_closed"
            )
            execution.request_spec = _scrubbed_execution_spec(execution)
            execution.finished_at = now
            execution.lease_until = None
            execution.claimed_by = None
            session.cleanup_state = "required"
            if aware(session.expires_at) <= now:
                session.state = "expired"
                session.cancel_requested = True
            elif cancelled:
                # A cancellation flag may race ahead of the session state.
                session.state = "cancelled"
                session.cancel_requested = True
            # Otherwise preserve the failed/completed/expired terminal
            # session state set by the competing execution.
            session.updated_at = now
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=execution.owner_id,
                resource_id=session.id,
                action="sandbox_execution.late_completion_rejected",
            ))
            return True
        return False

    def _complete_execution(self, worker_id: str, execution_id: str, observation: dict) -> dict:
        self._require_enabled()
        with self.sessions.begin() as db:
            execution, session = self._lock_worker_execution(db, execution_id)
            spec = execution.request_spec if isinstance(execution.request_spec, dict) else {}
            binding = spec.get("completion_binding")
            if (execution.kind == "repository_test" and execution.state in {"succeeded", "failed"}
                    and isinstance(binding, dict) and (execution.result or {}).get("test_result_verified") is True
                    and execution.result.get("executor_contract") == STDIO_EXECUTOR_CONTRACT):
                # Identical retries read the already committed receipt. No
                # source is released and no authority/finality is renewed.
                if (binding.get("worker_id") == worker_id
                        and type(observation.get("attempt")) is int
                        and binding.get("attempt") == observation["attempt"]
                        and hmac.compare_digest(binding.get("sha256", ""), self._stdio_completion_digest(observation))):
                    return self._execution_dto(execution)
                raise CoworkerError("sandbox_worker_claim_invalid", "This completion does not match the committed worker receipt.", 409)
            now = utcnow()
            self._require_worker_claim(execution, worker_id, observation.get("attempt"), now)
            if self._reject_closed_completion(db, execution, session, now):
                # Commit terminalization before the public method raises 409.
                return {"_rejected_session_closed": True}
            rejection = self._reviewed_code_claim_denial(db, execution, session, now)
            if rejection is not None:
                self._reject_reviewed_claim(db, execution, session, now, rejection)
                session.cleanup_state = "required"
                return {"_rejected_session_closed": True}
            rejection = self._repository_claim_denial(db, execution)
            if rejection is not None:
                self._reject_repository_execution(db, execution, session, now, rejection, cleanup_required=True)
                return {"_rejected_session_closed": True}
            expected_contract = (
                _repository_contract(spec)
                if execution.kind == "repository_test"
                else "bwrap-python311-v1"
            )
            expected_policy = self._repository_policy(expected_contract) if execution.kind == "repository_test" else self._policy()
            if (
                session.execution_policy != expected_policy
                or observation.get("policy_version") != SANDBOX_POLICY_VERSION
                or observation.get("executor_contract") != expected_contract
                or observation.get("sandbox_destroyed") is not True
                or observation.get("network_isolated") is not True
                or observation.get("filesystem_isolated") is not True
                or observation.get("environment_sanitized") is not True
            ):
                raise CoworkerError(
                    "sandbox_isolation_evidence_invalid",
                    "Sandbox completion did not prove the required isolation contract.",
                    409,
                )
            stdout = observation.get("stdout")
            stderr = observation.get("stderr")
            if not isinstance(stdout, str) or not isinstance(stderr, str):
                raise CoworkerError("sandbox_result_invalid", "Sandbox output is invalid.", 409)
            if (
                len(stdout.encode("utf-8")) > self.settings.sandbox_max_output_bytes
                or len(stderr.encode("utf-8")) > self.settings.sandbox_max_output_bytes
            ):
                raise CoworkerError("sandbox_output_limit", "Sandbox output exceeded the configured byte limit.", 409)
            exit_code = observation.get("exit_code")
            elapsed_ms = observation.get("elapsed_ms")
            if (
                type(exit_code) is not int
                or not -255 <= exit_code <= 255
                or type(elapsed_ms) is not int
                or not 0 <= elapsed_ms <= self.settings.sandbox_wall_seconds * 1000
            ):
                raise CoworkerError("sandbox_result_invalid", "Sandbox result metadata is invalid.", 409)
            validated_artifact = self._validated_artifact(session, observation, exit_code)
            repository_test = None
            if execution.kind == "repository_test":
                if expected_contract == STDIO_EXECUTOR_CONTRACT:
                    # The guard above rebuilt this exact source from locked,
                    # verified immutable workspace bytes, including the oracle.
                    snapshot = json.loads(spec["source"])
                    files = [{"path": item["path"], "content": base64.b64decode(item["content_b64"]).decode("utf-8")}
                             for item in snapshot["files"]]
                    limits = session.execution_policy["resource_limits"]
                    plan = _repository_stdio_plan(files, snapshot["runners"], limits["cpu_seconds"])
                    repository_test = _validated_stdio_result(observation.get("repository_test"), plan,
                        execution.source_sha256, execution.attempts, limits, exit_code, elapsed_ms)
                    if len(stdout.encode("utf-8")) + len(stderr.encode("utf-8")) + len(canonical_bytes(repository_test)) > limits["output_bytes"]:
                        raise CoworkerError("sandbox_output_limit", "The functional receipt and diagnostics exceed the suite output limit.", 409)
                else:
                    repository_test = _validated_repository_result(observation.get("repository_test"), exit_code)
            elif observation.get("repository_test") is not None:
                raise CoworkerError("sandbox_result_invalid", "Python executions cannot publish a repository receipt.", 409)
            artifact_manifest = None
            stored_object = None
            if validated_artifact is not None:
                artifact_body, artifact_sha = validated_artifact
                account = db.scalar(select(Account).where(
                    Account.id == execution.owner_id,
                ).with_for_update())
                if account is None:
                    raise not_found()
                now = utcnow()
                self._require_worker_claim(execution, worker_id, observation.get("attempt"), now)
                if self._reject_closed_completion(db, execution, session, now):
                    return {"_rejected_session_closed": True}
                if account.storage_bytes + len(artifact_body) > self.settings.max_account_bytes:
                    raise CoworkerError(
                        "storage_limit",
                        "Your workspace has reached its file storage limit.",
                        429,
                    )
                artifact_id = str(uuid5(
                    NAMESPACE_URL,
                    "shuddho:sandbox-artifact:" + execution.id + ":" + artifact_sha,
                ))
                filename = "interactive-preview.html"
                object_key = (
                    f"{execution.owner_id}/outputs/sandbox/"
                    f"{execution.id}/{artifact_sha}.html"
                )
                try:
                    self.storage.put(
                        object_key,
                        artifact_body,
                        "text/html; charset=utf-8",
                    )
                except Exception:
                    raise CoworkerError(
                        "sandbox_artifact_storage",
                        "The interactive artifact could not be stored privately.",
                        503,
                    ) from None
                stored_object = object_key
            else:
                # The completion audit has an Account FK. Take its implicit
                # lock explicitly before the final clock; reviewed execution
                # already owns Run, preserving Run -> Account ordering.
                if db.scalar(select(Account.id).where(
                    Account.id == execution.owner_id,
                ).with_for_update(read=True, key_share=True)) is None:
                    raise not_found()
            # Database authority locks and private storage can both outlast
            # the lease/session window. Publish metadata only after this check.
            accepted = False
            try:
                now = utcnow()
                self._require_worker_claim(execution, worker_id, observation.get("attempt"), now)
                if self._reject_closed_completion(db, execution, session, now):
                    return {"_rejected_session_closed": True}
                accepted = True
            finally:
                if not accepted and stored_object is not None:
                    try:
                        self.storage.delete(stored_object)
                    except Exception:
                        # No metadata/accounting was published. The existing
                        # orphan reconciliation sweep retries private cleanup.
                        pass
            if validated_artifact is not None:
                expires_at = now + timedelta(seconds=self.settings.sandbox_artifact_ttl_seconds)
                db.add(Artifact(
                    id=artifact_id,
                    task_id=None,
                    sandbox_execution_id=execution.id,
                    owner_id=execution.owner_id,
                    artifact_class="sandbox_interactive",
                    filename=filename,
                    content_type="text/html; charset=utf-8",
                    object_key=object_key,
                    sha256=artifact_sha,
                    byte_size=len(artifact_body),
                    created_at=now,
                    expires_at=expires_at,
                ))
                account.storage_bytes += len(artifact_body)
                artifact_manifest = {
                    "id": artifact_id,
                    "filename": filename,
                    "content_type": "text/html; charset=utf-8",
                    "byte_size": len(artifact_body),
                    "sha256": artifact_sha,
                    "artifact_class": "sandbox_interactive",
                    "preview_available": True,
                    "expires_at": iso(expires_at),
                }

            execution.result = {
                **self._repository_evidence(execution),
                "exit_code": exit_code,
                "stdout": stdout,
                "stderr": stderr,
                "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
                "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest(),
                "elapsed_ms": elapsed_ms,
                "policy_version": SANDBOX_POLICY_VERSION,
                "executor_contract": expected_contract,
                "execution_kind": execution.kind,
                "sandbox_destroyed": True,
                "network_isolated": True,
                "filesystem_isolated": True,
                "environment_sanitized": True,
                "output_trust": "untrusted",
                "artifact": artifact_manifest,
            }
            if repository_test is not None:
                execution.result["repository_test"] = repository_test
                if expected_contract == STDIO_EXECUTOR_CONTRACT:
                    execution.result["test_result_verified"] = True
                    execution.result["test_evidence_trust"] = "trusted_stdio_supervisor"
            execution.state = "succeeded" if exit_code == 0 else "failed"
            execution.error_code = None if exit_code == 0 else "sandbox_nonzero_exit"
            execution.request_spec = {**_scrubbed_execution_spec(execution), **({"completion_binding": {
                "worker_id": worker_id, "attempt": execution.attempts,
                "sha256": self._stdio_completion_digest(observation),
            }} if expected_contract == STDIO_EXECUTOR_CONTRACT else {})}
            execution.finished_at = now
            execution.lease_until = None
            execution.claimed_by = None
            session.state = (
                ("completed" if exit_code == 0 else "failed")
                if execution.kind == "repository_test"
                else "prepared"
            )
            session.cleanup_state = "verified_destroyed"
            session.updated_at = now
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=execution.owner_id,
                resource_id=session.id,
                action="sandbox_execution.completed" if exit_code == 0 else "sandbox_execution.failed",
            ))
            return self._execution_dto(execution)

    @staticmethod
    def _stdio_completion_digest(observation: dict) -> str:
        from pydantic import ValidationError
        from .sandbox_schemas import SandboxWorkerCompletion

        try:
            return _digest(SandboxWorkerCompletion.model_validate(observation).model_dump())
        except (ValidationError, ValueError, TypeError):
            raise CoworkerError("sandbox_repository_result_invalid", "The exact functional completion receipt is invalid.", 409) from None

    def fail_execution(self, worker_id: str, execution_id: str, error_code: str, sandbox_destroyed: bool,
                       *, attempt: int | None = None) -> dict:
        self._require_enabled()
        allowed = {
            "sandbox_timeout",
            "sandbox_output_limit",
            "sandbox_resource_limit",
            "sandbox_runner_unavailable",
            "sandbox_policy_invalid",
            "sandbox_source_integrity_failed",
            "sandbox_repository_result_invalid",
            "sandbox_execution_failed",
            "sandbox_artifact_missing",
            "sandbox_artifact_invalid",
            "sandbox_artifact_unsafe",
            "sandbox_artifact_limit",
            "sandbox_artifact_encoding",
            "sandbox_artifact_integrity_failed",
            "worker_interrupted",
        }
        if error_code not in allowed or sandbox_destroyed is not True:
            raise CoworkerError("sandbox_failure_invalid", "Sandbox failure evidence is invalid.", 409)
        with self.sessions.begin() as db:
            execution, session = self._lock_worker_execution(db, execution_id)
            if db.scalar(select(Account.id).where(
                Account.id == execution.owner_id,
            ).with_for_update(read=True, key_share=True)) is None:
                raise not_found()
            now = utcnow()
            self._require_worker_claim(execution, worker_id, attempt, now)
            stopped = self._worker_stop_reason(execution, session, now)
            repository_evidence = self._repository_evidence(execution)
            if stopped is None:
                execution.state = "failed"
                execution.error_code = error_code
            execution.request_spec = _scrubbed_execution_spec(execution)
            execution.finished_at = now
            execution.lease_until = None
            execution.claimed_by = None
            expected_contract = (
                session.execution_policy["executor"]["contract"]
                if execution.kind == "repository_test"
                else "bwrap-python311-v1"
            )
            execution.result = {
                **repository_evidence,
                "executor_contract": expected_contract,
                "execution_kind": execution.kind,
                "sandbox_destroyed": True,
                "output_trust": "untrusted",
            }
            if stopped is None:
                session.state = "failed" if execution.kind == "repository_test" else "prepared"
                session.cleanup_state = "verified_destroyed"
            session.updated_at = now
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=execution.owner_id,
                resource_id=session.id,
                action="sandbox_execution.failed",
            ))
            return self._execution_dto(execution)

    def list(self, owner: str) -> list[dict]:
        self._require_enabled()
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
            rows = db.scalars(select(SandboxSession).where(
                SandboxSession.owner_id == owner,
            ).order_by(SandboxSession.created_at.desc()).limit(50)).all()
            return [self._session_dto(row) for row in rows]

    def get(self, owner: str, session_id: str) -> dict:
        self._require_enabled()
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
            row = db.scalar(select(SandboxSession).where(
                SandboxSession.id == session_id,
                SandboxSession.owner_id == owner,
            ))
            if row is None:
                raise not_found()
            return self._session_dto(row)

    def dispatch_reviewed_proposal(
        self, owner: str, run_id: str, proposal_id: str, expected_review_sha256: str,
    ) -> tuple[dict, bool]:
        """Atomically prepare ONE server-linked execution after exact human consent.

        Does not execute code in the API or bypass the existing worker claim
        checks. New sessions and executions become worker-visible together only
        after commit; the proposal FK and uniqueness index are database-owned.
        """
        self._require_enabled()
        if not self.settings.code_proposal_dispatch_enabled:
            raise CoworkerError(
                "reviewed_dispatch_disabled",
                "Reviewed generated-code dispatch is not enabled in this deployment.",
                503,
            )
        from .agent_repository import ACTIVE_RUN_STATES, AgentRepository
        from .code_proposal_schemas import CodeProposalEnvelope, canonicalize_transport_code_proposal

        now = utcnow()
        with self.sessions.begin() as db:
            # Human review and revoke lock in run -> proposal -> review order.
            # These sessions/executions do not exist until our commit, so no
            # worker can hold a conflicting lock on them during preparation.
            run = db.scalar(select(AgentRun).where(
                AgentRun.id == run_id, AgentRun.owner_id == owner,
            ).with_for_update())
            if run is None:
                raise not_found()
            # Erasure holds Account and may delete only terminal runs. Reject a
            # closed run before waiting for that account, avoiding Run->Account
            # versus Account->Run during deletion. Later checks still validate
            # the exact approval, deadline and admitted source snapshot.
            if run.state not in ACTIVE_RUN_STATES:
                raise CoworkerError("code_run_closed", "This Agent run cannot accept code proposals.", 409)
            # Planner reservation already locks Run -> Account. Preserve that
            # order while serializing capacity with direct/Fly admissions;
            # those paths never wait on AgentRun while holding Account.
            account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
            if account is None:
                raise not_found()
            proposal = db.scalar(select(AgentCodeProposal).where(
                AgentCodeProposal.id == proposal_id,
                AgentCodeProposal.run_id == run.id,
                AgentCodeProposal.owner_id == owner,
            ).with_for_update())
            if proposal is None:
                raise not_found()
            if not hmac.compare_digest(proposal.review_sha256, expected_review_sha256):
                raise CoworkerError(
                    "code_proposal_changed", "The exact reviewed proposal changed.", 409,
                )
            review = db.scalar(select(AgentCodeReview).where(
                AgentCodeReview.proposal_id == proposal.id,
                AgentCodeReview.owner_id == owner,
                AgentCodeReview.run_id == run.id,
            ).with_for_update())
            # Re-read the clock *after* acquiring the run/proposal/review
            # locks: a delayed transaction cannot revive expired consent.
            now = utcnow()
            if (
                review is None
                or review.decision != "approve"
                or review.revoked_at is not None
                or not hmac.compare_digest(review.review_sha256, proposal.review_sha256)
                or aware(review.expires_at) <= now
                or proposal.state != "unreviewed"
                or aware(proposal.expires_at) <= now
                or run.cancel_requested
                or aware(run.deadline_at) <= now
            ):
                raise CoworkerError(
                    "code_review_ineligible",
                    "A current, exact owner approval is required to dispatch Python.", 409,
                )
            AgentRepository(self.sessions, self.settings)._verify_persisted_code_review_source(
                db, run, proposal,
            )
            try:
                envelope = canonicalize_transport_code_proposal(
                    CodeProposalEnvelope.model_validate(proposal.snapshot)
                )
            except (ValueError, TypeError):
                raise CoworkerError(
                    "code_proposal_invalid", "The reviewed Python source is invalid.", 409,
                ) from None
            if envelope.input_versions:
                # No reviewed private-input copy/mount exists in the worker.
                raise CoworkerError(
                    "code_inputs_unsupported",
                    "Reviewed private inputs cannot yet be mounted into this sandbox.", 409,
                )
            if (
                len(envelope.source.encode("utf-8")) > self.settings.sandbox_max_source_bytes
                or envelope.source_sha256 != hashlib.sha256(envelope.source.encode("utf-8")).hexdigest()
            ):
                raise CoworkerError(
                    "code_proposal_changed", "The exact source bytes no longer match.", 409,
                )
            current_policy = self._policy()
            bounds = current_policy["resource_limits"]
            limits = envelope.limits
            if (
                bounds["cpu_seconds"] > limits.cpu_seconds
                or bounds["wall_seconds"] > limits.wall_seconds
                or bounds["memory_mb"] > limits.memory_mb
                or bounds["disk_mb"] > limits.disk_mb
                or bounds["output_bytes"] > limits.stdout_bytes
            ):
                raise CoworkerError(
                    "code_resource_limit", "The effective sandbox exceeds the owner's reviewed limits.", 409,
                )
            existing = db.scalar(select(SandboxExecution).where(
                SandboxExecution.agent_code_proposal_id == proposal.id,
                SandboxExecution.owner_id == owner,
            ))
            if existing is not None:
                # Replay returns only durable metadata, never restarts or
                # reclaims the same consequential execution.
                return {"execution": self._execution_dto(existing),
                        "session_id": existing.session_id,
                        "execution_authorized": True, "code_executed": existing.state == "succeeded"}, False
            count = db.scalar(select(func.count()).select_from(SandboxSession).where(
                SandboxSession.owner_id == owner,
                SandboxSession.state.in_(tuple(ACTIVE_SANDBOX_STATES)),
                SandboxSession.expires_at > now,
            )) or 0
            if count >= self.settings.max_active_sandbox_sessions:
                raise CoworkerError(
                    "sandbox_session_limit", "Close another session before dispatch.", 429,
                )
            expires = min(
                now + timedelta(seconds=self.settings.sandbox_session_ttl_seconds),
                aware(proposal.expires_at), aware(review.expires_at), aware(run.deadline_at),
            )
            if expires <= now:
                raise CoworkerError("code_review_expired", "The reviewed execution window expired.", 409)
            require_work_access(db, self.settings, owner, operation="sandbox.dispatch")
            session = SandboxSession(
                id=str(uuid4()), owner_id=owner, workspace_id=run.workspace_id,
                idempotency_key="cw10:" + proposal.id,
                fingerprint=_digest({"purpose": "code_task", "runtime": "python311"}),
                purpose="code_task", runtime="python311", state="prepared",
                execution_policy=current_policy, cancel_requested=False,
                cleanup_state="pending", created_at=now, updated_at=now,
                expires_at=expires,
            )
            # Persist the parent inside this uncommitted transaction before
            # flushing the FK-linked child. SQLAlchemy has no explicit ORM
            # relationship here, so one combined flush may insert the child
            # first in SQLite. Neither row is visible to a worker yet.
            db.add(session)
            db.flush()
            execution = SandboxExecution(
                id=str(uuid4()), session_id=session.id, owner_id=owner,
                sequence=1, kind="python", agent_code_proposal_id=proposal.id,
                source_sha256=envelope.source_sha256,
                source_bytes=len(envelope.source.encode("utf-8")),
                request_spec={
                    "reviewed_source_ref": True, "source_trust": "untrusted",
                    "policy_version": SANDBOX_POLICY_VERSION,
                },
                state="prepared",
            )
            db.add(execution)
            db.flush()
            # Reuse the *same* guarded worker contract before committing
            # any runnable source; runtime guard repeats it at claim/heartbeat.
            rejection = self._reviewed_code_claim_denial(db, execution, session, now)
            if rejection is not None:
                raise CoworkerError(rejection, "The reviewed proposal is not eligible.", 409)
            db.add(AuditEvent(
                id=str(uuid4()), owner_id=owner, resource_id=proposal.id,
                action="agent.code_proposal.reviewed_dispatch_prepared",
            ))
            db.flush()
            return {
                "execution": self._execution_dto(execution),
                "session_id": session.id,
                "execution_authorized": True,
                "code_executed": False,
            }, True

    def prepare_repository_execution(
        self,
        owner: str,
        project_id: str,
        manifest_revision: int,
        manifest_sha256: str,
        patch_proposal_id: str | None,
        files: list[dict],
        runners: list[dict],
        idempotency_key: str,
    ) -> dict:
        self._require_enabled()
        if not self.settings.fly_repository_execution_enabled:
            raise CoworkerError("fly_repository_execution_disabled", "Fly repository test execution is not enabled.", 503)
        if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
            raise CoworkerError("idempotency_key_invalid", "Provide a valid Fly test idempotency key.", 422)
        source = _build_repository_test_source(files, runners, self.settings.sandbox_wall_seconds,
                                                cpu_seconds=self.settings.sandbox_cpu_seconds)
        profile = runners[0]["kind"]
        contract = REPOSITORY_CONTRACTS[profile]
        encoded = source.encode("utf-8")
        if len(encoded) > self.settings.fly_max_repository_execution_source_bytes:
            raise CoworkerError("fly_repository_snapshot_too_large", "The isolated Fly test snapshot exceeds its source limit.", 413)
        request_fingerprint = _digest({
            "project_id": project_id,
            "manifest_revision": manifest_revision,
            "manifest_sha256": manifest_sha256,
            "patch_proposal_id": patch_proposal_id,
            "runners": runners,
            "files": [{"path": item["path"], "sha256": hashlib.sha256(item["content"].encode("utf-8")).hexdigest()} for item in files],
        })
        session_key = "flytest:" + hashlib.sha256(f"{project_id}:{idempotency_key}".encode("utf-8")).hexdigest()[:48]
        # Expiry maintenance must release worker row locks before Account is
        # acquired: interactive completion takes those locks in the reverse
        # direction when charging its output bytes.
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
        with self.sessions.begin() as db:
            account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
            project = db.scalar(select(Project).where(
                Project.id == project_id,
                Project.owner_id == owner,
                Project.deleted.is_(False),
            ).with_for_update())
            manifest = db.scalar(select(FlyWorkspaceManifest).where(
                FlyWorkspaceManifest.owner_id == owner,
                FlyWorkspaceManifest.project_id == project_id,
            ).with_for_update())
            workspace_id = db.scalar(select(Workspace.id).where(Workspace.owner_id == owner))
            if account is None or project is None or workspace_id is None:
                raise not_found()
            if (
                manifest is None
                or manifest.revision != manifest_revision
                or manifest.sha256 != manifest_sha256
            ):
                raise CoworkerError("fly_workspace_revision_conflict", "The Fly workspace changed before test execution was prepared.", 409)
            verified_files = self._repository_sources(db, owner, project_id, manifest, patch_proposal_id)
            verified_source = _build_repository_test_source(verified_files, runners, self.settings.sandbox_wall_seconds,
                                                            cpu_seconds=self.settings.sandbox_cpu_seconds)
            if source != verified_source:
                raise CoworkerError("fly_repository_source_mismatch", "The test snapshot does not match the exact private workspace.", 409)
            # The project lock serializes admission. A replay only reads its
            # immutable request binding and receipt; it must not wait on the
            # worker's session while holding Project/Manifest, since workers
            # acquire Execution/Session before revalidating that workspace.
            previous = db.scalar(select(SandboxSession).where(
                SandboxSession.owner_id == owner,
                SandboxSession.idempotency_key == session_key,
            ))
            if previous is not None:
                existing = db.scalar(select(SandboxExecution).where(
                    SandboxExecution.session_id == previous.id,
                    SandboxExecution.owner_id == owner,
                ))
                if existing is None or existing.fly_request_fingerprint != request_fingerprint:
                    raise CoworkerError("idempotency_conflict", "This Fly test key was already used for a different workspace snapshot.", 409)
                return {
                    "session_id": previous.id,
                    "session": self._session_dto(previous),
                    "execution": self._execution_dto(existing),
                    "idempotent": True,
                }
            # Account/project/source lock waits must not consume the new
            # session's TTL or count sessions which expired during that wait.
            now = utcnow()
            active = db.scalar(select(func.count()).select_from(SandboxSession).where(
                SandboxSession.owner_id == owner,
                SandboxSession.state.in_(tuple(ACTIVE_SANDBOX_STATES)),
                SandboxSession.expires_at > now,
            )) or 0
            if active >= self.settings.max_active_sandbox_sessions:
                raise CoworkerError("sandbox_session_limit", "Close an active sandbox session before starting Fly tests.", 429)
            require_work_access(db, self.settings, owner, operation="sandbox.dispatch")
            session = SandboxSession(
                id=str(uuid4()),
                owner_id=owner,
                workspace_id=workspace_id,
                idempotency_key=session_key,
                fingerprint=_digest({"purpose": "code_task", "runtime": "python311"}),
                purpose="code_task",
                runtime="python311",
                state="prepared",
                execution_policy=self._repository_policy(contract),
                cancel_requested=False,
                cleanup_state="pending",
                created_at=now,
                updated_at=now,
                expires_at=now + timedelta(seconds=self.settings.sandbox_session_ttl_seconds),
            )
            db.add(session)
            db.flush()
            execution = SandboxExecution(
                id=str(uuid4()),
                session_id=session.id,
                owner_id=owner,
                sequence=1,
                kind="repository_test",
                source_sha256=hashlib.sha256(encoded).hexdigest(),
                source_bytes=len(encoded),
                request_spec={
                    "source": source,
                    "source_trust": "untrusted",
                    "policy_version": SANDBOX_POLICY_VERSION,
                    "repository_executor_contract": contract,
                    "fly_test_profile": profile,
                    **({"fly_stdio": _stdio_metadata(verified_files, _repository_stdio_plan(
                        verified_files, runners, self.settings.sandbox_cpu_seconds))} if profile == STDIO_PROFILE else {}),
                    "fly_request_fingerprint": request_fingerprint,
                    "fly_project_id": project_id,
                    "fly_workspace_revision": manifest_revision,
                    "fly_manifest_sha256": manifest_sha256,
                    "fly_patch_proposal_id": patch_proposal_id,
                    "fly_test_runners": runners,
                },
                state="prepared",
                fly_project_id=project_id,
                fly_workspace_revision=manifest_revision,
                fly_manifest_sha256=manifest_sha256,
                fly_patch_proposal_id=patch_proposal_id,
                fly_request_fingerprint=request_fingerprint,
            )
            db.add(execution)
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=session.id,
                action="fly_repository_tests.prepared",
            ))
            db.flush()
            return {
                "session_id": session.id,
                "session": self._session_dto(session),
                "execution": self._execution_dto(execution),
                "idempotent": False,
            }

    def prepare_execution(self, owner: str, session_id: str, request: SandboxExecutionCreate) -> dict:
        self._require_enabled()
        encoded = request.source.encode("utf-8")
        if len(encoded) > self.settings.sandbox_max_source_bytes:
            raise CoworkerError(
                "sandbox_source_too_large",
                "Sandbox source exceeded the configured byte limit.",
                413,
            )
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
            session = db.scalar(select(SandboxSession).where(
                SandboxSession.id == session_id,
                SandboxSession.owner_id == owner,
            ).with_for_update())
            if session is None:
                raise not_found()
            if aware(session.expires_at) <= utcnow():
                raise CoworkerError("sandbox_session_expired", "This sandbox session expired.", 410)
            if session.state in TERMINAL_SANDBOX_STATES or session.cancel_requested:
                raise CoworkerError("sandbox_session_closed", "This sandbox session is no longer active.", 409)
            count = db.scalar(select(func.count()).select_from(SandboxExecution).where(
                SandboxExecution.session_id == session_id,
            )) or 0
            if count >= self.settings.sandbox_max_executions_per_session:
                raise CoworkerError(
                    "sandbox_execution_limit",
                    "This sandbox session reached its execution-request limit.",
                    429,
                )
            sequence = (db.scalar(select(func.max(SandboxExecution.sequence)).where(
                SandboxExecution.session_id == session_id,
            )) or 0) + 1
            require_work_access(db, self.settings, owner, operation="sandbox.prepare")
            row = SandboxExecution(
                id=str(uuid4()),
                session_id=session_id,
                owner_id=owner,
                sequence=sequence,
                kind="python",
                source_sha256=hashlib.sha256(encoded).hexdigest(),
                source_bytes=len(encoded),
                request_spec={
                    "source": request.source,
                    "source_trust": "untrusted",
                    "policy_version": SANDBOX_POLICY_VERSION,
                },
                state="prepared",
            )
            db.add(row)
            session.updated_at = utcnow()
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=session.id,
                action="sandbox_execution.prepared",
            ))
            db.flush()
            return self._execution_dto(row) | {
                "policy": dict(session.execution_policy or {}),
                "executor_attached": False,
                "code_executed": False,
            }

    def list_executions(self, owner: str, session_id: str) -> list[dict]:
        self._require_enabled()
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
            exists = db.scalar(select(SandboxSession.id).where(
                SandboxSession.id == session_id,
                SandboxSession.owner_id == owner,
            ))
            if exists is None:
                raise not_found()
            rows = db.scalars(select(SandboxExecution).where(
                SandboxExecution.session_id == session_id,
                SandboxExecution.owner_id == owner,
            ).order_by(SandboxExecution.sequence.desc()).limit(50)).all()
            return [self._execution_dto(row) for row in rows]

    def get_execution(self, owner: str, execution_id: str) -> dict:
        self._require_enabled()
        with self.sessions.begin() as db:
            self._expire_stale_sessions(db, owner)
            row = db.scalar(select(SandboxExecution).where(
                SandboxExecution.id == execution_id,
                SandboxExecution.owner_id == owner,
            ))
            if row is None:
                raise not_found()
            session = db.scalar(select(SandboxSession.id).where(
                SandboxSession.id == row.session_id,
                SandboxSession.owner_id == owner,
            ))
            if session is None:
                raise not_found()
            return self._execution_dto(row)

    def preview_url(self, owner: str, artifact_id: str) -> dict:
        self._require_enabled()
        now = utcnow()
        with self.sessions.begin() as db:
            artifact = db.scalar(select(Artifact).where(
                Artifact.id == artifact_id,
                Artifact.owner_id == owner,
                Artifact.artifact_class == "sandbox_interactive",
                Artifact.sandbox_execution_id.is_not(None),
            ))
            if artifact is None:
                raise not_found()
            if artifact.expires_at is None or aware(artifact.expires_at) <= now:
                raise CoworkerError(
                    "sandbox_artifact_expired",
                    "This interactive artifact expired.",
                    410,
                )
            remaining = max(1, int((aware(artifact.expires_at) - now).total_seconds()))
            ttl = min(self.settings.sandbox_preview_url_ttl_seconds, remaining)
            expires_epoch = int(time.time()) + ttl
            token = create_preview_token(
                self.settings.sandbox_preview_secret,
                artifact.id,
                artifact.sha256,
                expires_epoch,
            )
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=owner,
                resource_id=artifact.id,
                action="sandbox_artifact.preview_link_created",
            ))
            return {
                "artifact_id": artifact.id,
                "url": (
                    self.settings.sandbox_preview_origin
                    + f"/sandbox-preview/{artifact.id}?token={quote(token, safe='')}"
                ),
                "expires_at": expires_epoch,
                "sandbox": {
                    "scripts": False,
                    "network": False,
                    "forms": False,
                    "privileged_api_bridge": False,
                    "workspace_credentials": False,
                },
            }

    def preview_content(self, artifact_id: str, token: str) -> bytes:
        self._require_enabled()
        now = utcnow()
        with self.sessions.begin() as db:
            artifact = db.scalar(select(Artifact).where(
                Artifact.id == artifact_id,
                Artifact.artifact_class == "sandbox_interactive",
                Artifact.sandbox_execution_id.is_not(None),
            ))
            if artifact is None:
                raise not_found()
            if artifact.expires_at is None or aware(artifact.expires_at) <= now:
                raise CoworkerError(
                    "sandbox_artifact_expired",
                    "This interactive artifact expired.",
                    410,
                )
            verify_preview_token(
                self.settings.sandbox_preview_secret,
                artifact.id,
                artifact.sha256,
                token,
                max_future_seconds=self.settings.sandbox_preview_url_ttl_seconds,
            )
            body = self.storage.get(
                artifact.object_key,
                min(artifact.byte_size, self.settings.sandbox_artifact_max_bytes),
            )
            if (
                len(body) != artifact.byte_size
                or hashlib.sha256(body).hexdigest() != artifact.sha256
            ):
                raise CoworkerError(
                    "sandbox_artifact_integrity_failed",
                    "This interactive artifact could not be verified.",
                    503,
                )
            validate_static_preview_html(body, self.settings.sandbox_artifact_max_bytes)
            db.add(AuditEvent(
                id=str(uuid4()),
                owner_id=artifact.owner_id,
                resource_id=artifact.id,
                action="sandbox_artifact.previewed",
            ))
            return body

    def _cancel_owned(self, owner: str, session_id: str) -> dict:
        with self.sessions.begin() as db:
            row = db.scalar(select(SandboxSession).where(
                SandboxSession.id == session_id,
                SandboxSession.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if row.state not in TERMINAL_SANDBOX_STATES:
                now = utcnow()
                row.state = "cancelled"
                row.cancel_requested = True
                row.cleanup_state = "not_required"
                row.updated_at = now
                for execution in db.scalars(select(SandboxExecution).where(
                    SandboxExecution.session_id == row.id,
                    SandboxExecution.state.in_(("prepared", "running")),
                ).with_for_update()).all():
                    if execution.state == "running":
                        row.cleanup_state = "required"
                    execution.state = "cancelled"
                    execution.error_code = "session_cancelled"
                    execution.request_spec = _scrubbed_execution_spec(execution)
                    execution.finished_at = now
                    execution.lease_until = None
                    execution.claimed_by = None
                db.add(AuditEvent(
                    id=str(uuid4()),
                    owner_id=owner,
                    resource_id=row.id,
                    action="sandbox_session.cancelled",
                ))
            return self._session_dto(row)

    def cancel(self, owner: str, session_id: str) -> dict:
        self._require_enabled()
        return self._cancel_owned(owner, session_id)

    def cancel_for_cleanup(self, owner: str, session_id: str) -> dict:
        """Owner-scoped cleanup remains available after a kill-switch rollback."""
        return self._cancel_owned(owner, session_id)
