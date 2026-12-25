from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from .errors import CoworkerError
from .models import Conversation, ConversationMessage, DocumentLifecycleReceipt, Project, ProjectResource, GitHubConnectAttempt, GitHubInstallation, GitHubRepositoryBinding
from .models import (
    Account, AccountEntitlement, ProviderQuotaWindow, ActionProposal, ActionRecipient, AgentCodeProposal, AgentCodeReview, AgentCheckpoint, AgentDecision, AgentEvent, AgentOutbox, AgentRun, AgentStep, Artifact, AuditEvent, BrowserCommand, BrowserPushDelivery, BrowserPushSubscription, BrowserSession, SandboxExecution, SandboxSession,
    Automation, AutomationOccurrence, AutomationRevision, AutomationScheduleOutbox,
    Connection, ConnectorCursor, ConnectorEvent, ConnectorReadGrant, ConnectorSnapshot, ConnectorSubscription, DailyUsage, Document, DocumentVersion, ExecutionGrant, ExternalAction, FlyPatchProposal, FlyPatchReview, FlyWorkspaceManifest, MemoryFact, MemoryProposal,
    ModelAttempt, NegotiationCase, NegotiationCaseRevision, NegotiationOffer, NegotiationProposal,
    RestaurantReservationIntent, ShoppingCartIntent, ShoppingCartVerificationEvidence, ShoppingCheckoutBinding, TravelBookingBinding, TravelQuoteIntent, TravelQuoteVerificationEvidence, Transaction, TransactionEvent, TransactionExecutionLink, TransactionReconciliationEvidence, TransactionRevision, TransactionTermsSnapshot,
    Notification, NotificationOutbox, OAuthAttempt, Outbox, PersonalGoal,
    PersonalGoalRevision, ProviderLease, Step, Task, TaskEvent, ToolInvocation, ToolReceipt, Workspace, utcnow,
)

TERMINAL_TASKS = {"completed", "failed", "cancelled", "needs_input"}
TERMINAL_AGENT_RUNS = {"completed", "failed", "cancelled", "needs_input", "blocked"}
TERMINAL_ACTIONS = {"succeeded", "failed", "cancelled", "expired", "outcome_unknown"}


class RetentionService:
    """Administrative retention/erasure operations.

    This service is intentionally not mounted as a public end-user endpoint.
    Operators/scripts must explicitly choose the owned task/account being erased.
    """

    def __init__(self, sessions, storage, github=None):
        self.sessions = sessions
        self.storage = storage
        self.github = github

    @staticmethod
    def _step_object_keys(rows: list[Step]) -> set[str]:
        keys: set[str] = set()
        for row in rows:
            output = row.output or {}
            for item in output.get("artifacts", []):
                if isinstance(item, dict) and isinstance(item.get("object_key"), str):
                    keys.add(item["object_key"])
        return keys

    def referenced_object_keys(self) -> set[str]:
        with self.sessions() as db:
            keys = set(db.scalars(select(DocumentVersion.object_key)))
            keys.update(db.scalars(select(Artifact.object_key)))
            keys.update(db.scalars(select(FlyPatchProposal.patch_object_key)))
            keys.update(self._step_object_keys(list(db.scalars(select(Step)).all())))
            return {key for key in keys if isinstance(key, str) and key}

    def erase_browser_source(self, owner: str, artifact_id: str) -> dict:
        """Revoke one finished run's private browser source, never another artifact.

        Erase metadata + any untrusted excerpts atomically. Bytes are deleted
        afterwards through ObjectStore; failed deletion is visible and eligible
        for the existing orphan-reconciliation sweep.
        """
        with self.sessions.begin() as db:
            # Resolve without granting visibility across owners or purposes.
            owned = db.scalar(select(Artifact).where(
                Artifact.id == artifact_id,
                Artifact.owner_id == owner,
                Artifact.artifact_class == "browser_source",
            ))
            if owned is None:
                raise CoworkerError("not_found", "This item was not found in your workspace.", 404)
            receipts = list(db.scalars(select(ToolReceipt).where(
                ToolReceipt.owner_id == owner,
                ToolReceipt.summary["artifact_id"].as_string() == artifact_id,
            )).all())
            if len(receipts) != 1 or receipts[0].tool_name != "browser.read":
                raise CoworkerError("browser_source_reference_invalid", "The source ownership link cannot be verified.", 409)
            # Lock AgentRun first, matching the Agent receipt lock order.
            run = db.scalar(select(AgentRun).where(
                AgentRun.id == receipts[0].run_id,
                AgentRun.owner_id == owner,
            ).with_for_update())
            if run is None or run.state not in TERMINAL_AGENT_RUNS:
                raise CoworkerError(
                    "browser_source_active",
                    "Finish or cancel the Agent run before deleting its source.", 409,
                )
            artifact = db.scalar(select(Artifact).where(
                Artifact.id == artifact_id,
                Artifact.owner_id == owner,
                Artifact.artifact_class == "browser_source",
            ).with_for_update())
            receipt = db.scalar(select(ToolReceipt).where(
                ToolReceipt.invocation_id == receipts[0].invocation_id,
                ToolReceipt.owner_id == owner,
            ).with_for_update())
            if artifact is None or receipt is None or (receipt.summary or {}).get("artifact_id") != artifact_id:
                raise CoworkerError("browser_source_reference_invalid", "The browser source changed before deletion.", 409)
            object_key = artifact.object_key
            summary = dict(receipt.summary or {})
            for field in (
                "artifact_id", "artifact_sha256", "source_url", "source_sha256",
                "source_byte_size", "source_truncated", "untrusted_page_title",
                "untrusted_page_text_excerpt",
            ):
                summary.pop(field, None)
            summary["source_deleted"] = True
            summary["observation_scope"] = "source_deleted"
            receipt.summary = summary
            db.delete(artifact)
            db.add(AuditEvent(
                id=str(uuid4()), owner_id=owner, resource_id=artifact_id,
                action="browser_source.deleted",
            ))

        # Metadata/receipt revocation commits even when object deletion fails,
        # so fresh owned downloads and further Agent retrieval fail closed.
        try:
            self.storage.delete(object_key)
        except Exception:
            return {
                "artifact_id": artifact_id, "metadata_erased": True,
                "object_deleted": False, "object_cleanup_pending": True,
            }
        return {
            "artifact_id": artifact_id, "metadata_erased": True,
            "object_deleted": True, "object_cleanup_pending": False,
        }

    def erase_task(self, owner: str, task_id: str, *, expected_object_keys: frozenset[str] | None = None) -> dict:
        with self.sessions.begin() as db:
            task = db.scalar(select(Task).where(
                Task.id == task_id, Task.owner_id == owner,
            ).with_for_update())
            if task is None:
                raise CoworkerError("not_found", "This item was not found in your workspace.", 404)
            if task.state not in TERMINAL_TASKS:
                raise CoworkerError("task_active", "Cancel or finish this task before erasing it.", 409)
            if task.agent_run_id is not None:
                raise CoworkerError("agent_task_erasure", "Erase the owning account to remove tasks attached to an agent run.", 409)

            artifacts = list(db.scalars(select(Artifact).where(
                Artifact.task_id == task_id, Artifact.owner_id == owner,
            )).all())
            steps = list(db.scalars(select(Step).where(Step.task_id == task_id)).all())
            object_keys = {item.object_key for item in artifacts}
            object_keys.update(self._step_object_keys(steps))
            if expected_object_keys is not None and object_keys != expected_object_keys:
                raise CoworkerError("erasure_scope_changed", "Task object set differs from the reviewed erasure scope.", 409)

            db.execute(delete(Artifact).where(Artifact.task_id == task_id, Artifact.owner_id == owner))
            db.execute(delete(ModelAttempt).where(ModelAttempt.task_id == task_id, ModelAttempt.owner_id == owner))
            db.execute(delete(Step).where(Step.task_id == task_id))
            db.execute(delete(TaskEvent).where(TaskEvent.task_id == task_id))
            db.execute(delete(Outbox).where(Outbox.task_id == task_id))
            db.execute(delete(AuditEvent).where(AuditEvent.owner_id == owner, AuditEvent.resource_id == task_id))
            db.delete(task)

        deleted, failed = self._delete_objects(object_keys)
        return {"task_id": task_id, "database_erased": True, "objects_deleted": deleted, "objects_failed": failed}

    def erase_account(self, owner: str, *, expected_object_keys: frozenset[str] | None = None) -> dict:
        with self.sessions.begin() as db:
            account = db.scalar(select(Account).where(Account.id == owner).with_for_update())
            if account is None:
                raise CoworkerError("not_found", "This item was not found in your workspace.", 404)

            active_tasks = db.scalar(select(Task.id).where(
                Task.owner_id == owner, Task.state.not_in(TERMINAL_TASKS),
            ).limit(1))
            active_runs = db.scalar(select(AgentRun.id).where(
                AgentRun.owner_id == owner, AgentRun.state.not_in(TERMINAL_AGENT_RUNS),
            ).limit(1))
            active_actions = db.scalar(select(ExternalAction.id).where(
                ExternalAction.owner_id == owner, ExternalAction.state.not_in(TERMINAL_ACTIONS),
            ).limit(1))
            active_browser = db.scalar(select(BrowserSession.id).where(
                BrowserSession.owner_id == owner,
                BrowserSession.state.not_in({"cancelled", "completed", "expired", "failed"}),
                BrowserSession.expires_at > utcnow(),
            ).limit(1))
            active_sandbox = db.scalar(select(SandboxSession.id).where(
                SandboxSession.owner_id == owner,
                SandboxSession.state.not_in({"cancelled", "completed", "expired", "failed"}),
                SandboxSession.expires_at > utcnow(),
            ).limit(1))
            active_provider = db.scalar(select(ProviderLease.id).where(
                ProviderLease.owner_id == owner, ProviderLease.expires_at > utcnow(),
            ).limit(1))
            pending_automation = db.scalar(
                select(Automation.id).outerjoin(
                    AutomationScheduleOutbox,
                    AutomationScheduleOutbox.automation_id == Automation.id,
                ).where(
                    Automation.owner_id == owner,
                    (
                        (Automation.state != "cancelled")
                        | Automation.schedule_applied_enabled.is_(True)
                        | AutomationScheduleOutbox.delivered.is_(False)
                    ),
                ).limit(1)
            )
            if active_tasks or active_runs or active_actions or active_browser or active_sandbox or active_provider or pending_automation:
                raise CoworkerError(
                    "account_active",
                    "Wait for AI replies to finish, cancel or finish other active work, close browser/sandbox sessions, and reconcile automation schedule deletion before erasing this account.",
                    409,
                )

            # Workers hold Session -> Execution before Account/Project and
            # their audit-event FK may also need Account. Erasure already owns
            # Account: never wait on a worker, even for an expired/terminal row.
            # Lock the complete owned set before revocation or destructive work.
            try:
                for model in (SandboxSession, SandboxExecution):
                    db.scalars(select(model.id).where(
                        model.owner_id == owner,
                    ).order_by(model.id).with_for_update(nowait=True)).all()
            except OperationalError as error:
                if getattr(error.orig, "sqlstate", None) != "55P03":
                    raise
                raise CoworkerError(
                    "account_active", "Wait for sandbox worker cleanup before erasing this account.", 409,
                ) from None

            # Revoke provider tokens before deleting their encrypted local
            # copies. If GitHub cannot confirm revocation, abort account
            # erasure rather than leave a live credential without a retry path.
            if expected_object_keys is None and self.github is not None:
                self.github.revoke_installations_in_transaction(db, owner)

            documents = list(db.scalars(select(DocumentVersion).where(DocumentVersion.owner_id == owner)).all())
            artifacts = list(db.scalars(select(Artifact).where(Artifact.owner_id == owner)).all())
            owned_task_ids = list(db.scalars(select(Task.id).where(Task.owner_id == owner)).all())
            steps = list(db.scalars(select(Step).where(Step.task_id.in_(owned_task_ids))).all()) if owned_task_ids else []
            object_keys = {item.object_key for item in documents}
            object_keys.update(item.object_key for item in artifacts)
            object_keys.update(self._step_object_keys(steps))
            fly_patches = list(db.scalars(select(FlyPatchProposal).where(FlyPatchProposal.owner_id == owner)).all())
            object_keys.update(item.patch_object_key for item in fly_patches if item.patch_object_key)
            if expected_object_keys is not None:
                # A scoped synthetic erasure must not revoke external authority
                # or remove object keys that were absent from the reviewed scope.
                if (object_keys != expected_object_keys
                        or db.scalar(select(GitHubInstallation.id).where(GitHubInstallation.owner_id == owner).limit(1)) is not None
                        or db.scalar(select(Connection.id).where(Connection.owner_id == owner).limit(1)) is not None):
                    raise CoworkerError("erasure_scope_changed", "Account object set or connection differs from the reviewed erasure scope.", 409)

            run_ids = list(db.scalars(select(AgentRun.id).where(AgentRun.owner_id == owner)).all())
            step_ids = list(db.scalars(select(AgentStep.id).where(AgentStep.owner_id == owner)).all())
            automation_ids = list(db.scalars(select(Automation.id).where(Automation.owner_id == owner)).all())
            notification_ids = list(db.scalars(select(Notification.id).where(Notification.owner_id == owner)).all())

            db.execute(delete(BrowserPushDelivery).where(BrowserPushDelivery.owner_id == owner))
            db.execute(delete(GitHubRepositoryBinding).where(GitHubRepositoryBinding.owner_id == owner))
            db.execute(delete(GitHubConnectAttempt).where(GitHubConnectAttempt.owner_id == owner))
            db.execute(delete(GitHubInstallation).where(GitHubInstallation.owner_id == owner))
            db.execute(delete(FlyPatchReview).where(FlyPatchReview.owner_id == owner))
            db.execute(delete(FlyPatchProposal).where(FlyPatchProposal.owner_id == owner))
            db.execute(delete(FlyWorkspaceManifest).where(FlyWorkspaceManifest.owner_id == owner))
            db.execute(delete(ProjectResource).where(ProjectResource.owner_id == owner))
            db.execute(delete(Project).where(Project.owner_id == owner))
            db.execute(delete(ConversationMessage).where(ConversationMessage.owner_id == owner))
            db.execute(delete(Conversation).where(Conversation.owner_id == owner))
            db.execute(delete(BrowserPushSubscription).where(BrowserPushSubscription.owner_id == owner))
            if notification_ids:
                db.execute(delete(NotificationOutbox).where(NotificationOutbox.notification_id.in_(notification_ids)))
            db.execute(delete(Notification).where(Notification.owner_id == owner))
            db.execute(delete(AutomationOccurrence).where(AutomationOccurrence.owner_id == owner))
            if automation_ids:
                db.execute(delete(AutomationScheduleOutbox).where(AutomationScheduleOutbox.automation_id.in_(automation_ids)))
                db.execute(delete(AutomationRevision).where(AutomationRevision.automation_id.in_(automation_ids)))
            db.execute(delete(Automation).where(Automation.owner_id == owner))

            # Sandbox artifacts reference executions, so delete the owned artifact
            # rows before removing their sandbox execution records.
            db.execute(delete(Artifact).where(Artifact.owner_id == owner))
            db.execute(delete(SandboxExecution).where(SandboxExecution.owner_id == owner))
            db.execute(delete(SandboxSession).where(SandboxSession.owner_id == owner))
            db.execute(delete(BrowserCommand).where(BrowserCommand.owner_id == owner))
            db.execute(delete(BrowserSession).where(BrowserSession.owner_id == owner))
            db.execute(delete(TransactionReconciliationEvidence).where(TransactionReconciliationEvidence.owner_id == owner))
            db.execute(delete(TransactionExecutionLink).where(TransactionExecutionLink.owner_id == owner))
            db.execute(delete(RestaurantReservationIntent).where(RestaurantReservationIntent.owner_id == owner))
            db.execute(delete(ShoppingCheckoutBinding).where(ShoppingCheckoutBinding.owner_id == owner))
            db.execute(delete(ShoppingCartVerificationEvidence).where(ShoppingCartVerificationEvidence.owner_id == owner))
            db.execute(delete(ShoppingCartIntent).where(ShoppingCartIntent.owner_id == owner))
            db.execute(delete(TravelBookingBinding).where(TravelBookingBinding.owner_id == owner))
            db.execute(delete(TravelQuoteVerificationEvidence).where(TravelQuoteVerificationEvidence.owner_id == owner))
            db.execute(delete(TravelQuoteIntent).where(TravelQuoteIntent.owner_id == owner))
            db.execute(delete(TransactionTermsSnapshot).where(TransactionTermsSnapshot.owner_id == owner))
            db.execute(delete(TransactionEvent).where(TransactionEvent.owner_id == owner))
            db.execute(delete(TransactionRevision).where(TransactionRevision.owner_id == owner))
            db.execute(delete(Transaction).where(Transaction.owner_id == owner))
            db.execute(delete(NegotiationProposal).where(NegotiationProposal.owner_id == owner))
            db.execute(delete(NegotiationOffer).where(NegotiationOffer.owner_id == owner))
            db.execute(delete(NegotiationCaseRevision).where(NegotiationCaseRevision.owner_id == owner))
            db.execute(delete(NegotiationCase).where(NegotiationCase.owner_id == owner))
            db.execute(delete(ActionProposal).where(ActionProposal.owner_id == owner))
            db.execute(delete(ExecutionGrant).where(ExecutionGrant.owner_id == owner))
            db.execute(delete(ConnectorEvent).where(ConnectorEvent.owner_id == owner))
            db.execute(delete(ConnectorSnapshot).where(ConnectorSnapshot.owner_id == owner))
            db.execute(delete(ConnectorSubscription).where(ConnectorSubscription.owner_id == owner))
            db.execute(delete(ConnectorCursor).where(ConnectorCursor.owner_id == owner))
            db.execute(delete(ConnectorReadGrant).where(ConnectorReadGrant.owner_id == owner))
            db.execute(delete(ActionRecipient).where(ActionRecipient.owner_id == owner))
            db.execute(delete(ToolReceipt).where(ToolReceipt.owner_id == owner))
            db.execute(delete(AgentCheckpoint).where(AgentCheckpoint.owner_id == owner))
            db.execute(delete(ToolInvocation).where(ToolInvocation.owner_id == owner))
            db.execute(delete(AgentEvent).where(AgentEvent.owner_id == owner))
            db.execute(delete(AgentDecision).where(AgentDecision.owner_id == owner))
            db.execute(delete(MemoryProposal).where(MemoryProposal.owner_id == owner))
            if run_ids:
                db.execute(delete(AgentOutbox).where(AgentOutbox.run_id.in_(run_ids)))
            db.execute(delete(AgentStep).where(AgentStep.owner_id == owner))
            # CW-10 stores private Python snapshots under the owning AgentRun.
            # Delete them first: PostgreSQL's FK otherwise rejects account erasure.
            db.execute(delete(AgentCodeReview).where(AgentCodeReview.owner_id == owner))
            db.execute(delete(AgentCodeProposal).where(AgentCodeProposal.owner_id == owner))
            db.execute(delete(AgentRun).where(AgentRun.owner_id == owner))
            db.execute(delete(PersonalGoalRevision).where(PersonalGoalRevision.owner_id == owner))
            db.execute(delete(PersonalGoal).where(PersonalGoal.owner_id == owner))

            db.execute(delete(ModelAttempt).where(ModelAttempt.owner_id == owner))
            if owned_task_ids:
                db.execute(delete(Step).where(Step.task_id.in_(owned_task_ids)))
                db.execute(delete(TaskEvent).where(TaskEvent.task_id.in_(owned_task_ids)))
                db.execute(delete(Outbox).where(Outbox.task_id.in_(owned_task_ids)))
            db.execute(delete(Task).where(Task.owner_id == owner))

            db.execute(delete(DocumentLifecycleReceipt).where(DocumentLifecycleReceipt.owner_id == owner))
            db.execute(delete(DocumentVersion).where(DocumentVersion.owner_id == owner))
            db.execute(delete(Document).where(Document.owner_id == owner))
            db.execute(delete(MemoryFact).where(MemoryFact.owner_id == owner))
            db.execute(delete(ExternalAction).where(ExternalAction.owner_id == owner))
            db.execute(delete(OAuthAttempt).where(OAuthAttempt.owner_id == owner))
            db.execute(delete(Connection).where(Connection.owner_id == owner))
            db.execute(delete(DailyUsage).where(DailyUsage.owner_id == owner))
            db.execute(delete(AccountEntitlement).where(AccountEntitlement.owner_id == owner))
            db.execute(delete(ProviderQuotaWindow).where(ProviderQuotaWindow.scope == owner))
            # Expired leases may survive a crashed chat request. Active leases
            # are refused above; anonymous provider cost totals stay charged.
            db.execute(delete(ProviderLease).where(ProviderLease.owner_id == owner))
            db.execute(delete(AuditEvent).where(AuditEvent.owner_id == owner))
            db.execute(delete(Workspace).where(Workspace.owner_id == owner))
            db.delete(account)

        deleted, failed = self._delete_objects(object_keys)
        return {"owner_id": owner, "database_erased": True, "objects_deleted": deleted, "objects_failed": failed}

    def cleanup_expired_code_proposals(self, limit: int = 100) -> dict:
        """Erase expired inert proposal source bytes without granting execution.

        Retain only immutable review hashes, request keys and tombstone states.
        This runs in the existing bounded worker maintenance pass and can be
        safely repeated after process restart or concurrent worker delivery.
        """
        if not 1 <= limit <= 1000:
            raise ValueError("The code-proposal expiry batch must contain 1-1000 rows")
        object_keys: set[str] = set()
        with self.sessions.begin() as db:
            due = list(db.scalars(select(AgentCodeProposal).where(
                AgentCodeProposal.state == "unreviewed",
                AgentCodeProposal.expires_at <= utcnow(),
            ).order_by(AgentCodeProposal.expires_at, AgentCodeProposal.id)
                .limit(limit).with_for_update(skip_locked=True)).all())
            for row in due:
                row.snapshot = {}
                row.state = "expired"
                review = db.get(AgentCodeReview, row.id)
                if review is not None and review.revoked_at is None:
                    review.revoked_at = utcnow()
                db.add(AuditEvent(
                    id=str(uuid4()), owner_id=row.owner_id,
                    resource_id=row.id, action="agent.code_proposal.expired",
                ))
            fly_due = list(db.scalars(select(FlyPatchProposal).where(
                FlyPatchProposal.expires_at <= utcnow(),
                (FlyPatchProposal.state.in_({"generating", "unreviewed"}))
                | (FlyPatchProposal.patch_object_key != ""),
            ).order_by(FlyPatchProposal.expires_at, FlyPatchProposal.id)
                .limit(limit).with_for_update(skip_locked=True)).all())
            for row in fly_due:
                if row.patch_object_key:
                    object_keys.add(row.patch_object_key)
                row.patch_object_key = ""
                if row.state in {"generating", "unreviewed"}:
                    row.state = "expired"
                review = db.get(FlyPatchReview, row.id)
                if review is not None and review.revoked_at is None:
                    review.revoked_at = utcnow()
            expired = len(due) + len(fly_due)
        self._delete_objects(object_keys)
        return {"expired": expired}

    def cleanup_expired_sandbox_artifacts(self, limit: int = 100) -> dict:
        now = utcnow()
        with self.sessions() as db:
            candidates = [
                {
                    "id": row.id,
                    "owner_id": row.owner_id,
                    "object_key": row.object_key,
                    "byte_size": row.byte_size,
                }
                for row in db.scalars(
                    select(Artifact).where(
                        Artifact.artifact_class == "sandbox_interactive",
                        Artifact.expires_at.is_not(None),
                        Artifact.expires_at <= now,
                    ).order_by(Artifact.expires_at).limit(max(1, min(limit, 500)))
                ).all()
            ]
        deleted = 0
        failed: list[str] = []
        for item in candidates:
            try:
                self.storage.delete(item["object_key"])
            except Exception:
                failed.append(item["object_key"])
                continue
            with self.sessions.begin() as db:
                row = db.scalar(select(Artifact).where(
                    Artifact.id == item["id"],
                    Artifact.owner_id == item["owner_id"],
                    Artifact.artifact_class == "sandbox_interactive",
                    Artifact.expires_at.is_not(None),
                    Artifact.expires_at <= utcnow(),
                ).with_for_update())
                if row is None:
                    continue
                account = db.scalar(select(Account).where(
                    Account.id == row.owner_id,
                ).with_for_update())
                if account is not None:
                    account.storage_bytes = max(0, account.storage_bytes - row.byte_size)
                db.add(AuditEvent(
                    id=str(uuid4()),
                    owner_id=row.owner_id,
                    resource_id=row.id,
                    action="sandbox_artifact.expired",
                ))
                db.delete(row)
                deleted += 1
        return {"deleted": deleted, "failed": failed}

    def _delete_objects(self, keys: set[str]) -> tuple[int, list[str]]:
        deleted = 0
        failed: list[str] = []
        for key in sorted(keys):
            try:
                self.storage.delete(key)
                deleted += 1
            except Exception:
                failed.append(key)
        return deleted, failed

    def orphan_candidates(self, *, prefix: str = "", min_age_seconds: int = 3600) -> list[dict]:
        cutoff = utcnow() - timedelta(seconds=max(300, min_age_seconds))
        inventory = self.storage.inventory(prefix)
        # Listing may take multiple network pages. Read references afterwards so
        # checkpoints committed during that scan protect their existing objects.
        # This is not atomic with later writes; operated sweeps need quiescence.
        referenced = self.referenced_object_keys()
        result = []
        for item in inventory:
            if item.key in referenced or item.modified_at > cutoff:
                continue
            result.append({
                "key": item.key,
                "byte_size": item.byte_size,
                "modified_at": item.modified_at.isoformat(),
            })
        return result

    def cleanup_orphans(self, *, prefix: str = "", min_age_seconds: int = 3600, dry_run: bool = True,
                        expected_keys: frozenset[str] | None = None) -> dict:
        candidates = self.orphan_candidates(prefix=prefix, min_age_seconds=min_age_seconds)
        if expected_keys is not None and (len(candidates) != len(expected_keys)
                                           or {item["key"] for item in candidates} != expected_keys):
            raise CoworkerError("orphan_inventory_changed", "Orphan candidate set differs from the reviewed inventory.", 409)
        if dry_run:
            return {"dry_run": True, "candidates": candidates, "deleted": 0, "failed": []}
        failed: list[str] = []
        deleted = 0
        for item in candidates:
            try:
                self.storage.delete(item["key"])
                deleted += 1
            except Exception:
                failed.append(item["key"])
        return {"dry_run": False, "candidates": candidates, "deleted": deleted, "failed": failed}
