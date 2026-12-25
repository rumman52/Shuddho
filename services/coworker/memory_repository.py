from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from .config import Settings
from .context_policy import (
    filter_sensitive, is_stale, memory_conflict, relevance_score,
    reviewed_language_memory_conflict,
)
from .conversation_context import require_admitted_conversation_run_sources
from .errors import CoworkerError
from .access_policy import require_work_access
from .agent_schemas import AgentMemoryProposal
from .memory_schemas import MemoryFactCreate, MemoryFactUpdate
from .models import Account, AgentDecision, AgentRun, AuditEvent, Document, DocumentVersion, MemoryFact, MemoryProposal, Workspace, utcnow
from .repository import aware, iso, lock_account_reference, not_found
from .task_brief_schemas import MAX_TASK_MEMORY_PINS


def require_current_memory_pins(db, owner: str, workspace_id: str, pins: list[dict], settings: Settings) -> list[MemoryFact]:
    """Resolve exactly selected, current fact versions within the run owner's workspace.

    Rechecked at admission AND on worker use. Invalidated or foreign pins fail
    closed instead of silently selecting a replacement or falling back to a namespace.
    """
    if not isinstance(pins, list) or len(pins) > min(MAX_TASK_MEMORY_PINS, settings.max_memory_context_facts):
        raise CoworkerError("memory_selection_limit", "Too many selected memories for this task.", 409)
    # An explicit empty selection is a valid no-memory run. It must not depend
    # on the memory feature flag or fall back to namespace retrieval.
    if not pins:
        return []
    if not settings.agent_memory_enabled:
        raise CoworkerError("memory_pins_changed", "Selected memories are no longer available.", 409)
    # A matching fact.workspace_id is not sufficient: corrupted rows could
    # pair an owner's fact with another owner's workspace. Validate the
    # workspace principal independently before resolving any selected fact.
    if db.scalar(select(Workspace.id).where(
        Workspace.id == workspace_id,
        Workspace.owner_id == owner,
    )) is None:
        raise CoworkerError("memory_pins_changed", "Selected memories are no longer available.", 409)
    versions = {}
    for pin in pins:
        if not isinstance(pin, dict):
            raise CoworkerError("memory_pins_changed", "Review and reselect task memories.", 409)
        fact_id, version = pin.get("fact_id"), pin.get("expected_version")
        try:
            valid_id = isinstance(fact_id, str) and str(UUID(fact_id)) == fact_id
        except ValueError:
            valid_id = False
        if not valid_id or type(version) is not int or version < 1 or fact_id in versions:
            raise CoworkerError("memory_pins_changed", "Review and reselect task memories.", 409)
        versions[fact_id] = version
    if not lock_account_reference(db, owner):
        raise CoworkerError("memory_pins_changed", "Selected memories are no longer available.", 409)
    # Hold the same row locks used by correction/deletion until the caller's
    # transaction ends. Acquire them in a stable order, then restore selection
    # order; concurrent runs may select overlapping facts in different orders.
    selected = db.scalars(select(MemoryFact).where(
        MemoryFact.id.in_(versions),
        MemoryFact.owner_id == owner,
        MemoryFact.workspace_id == workspace_id,
    ).order_by(MemoryFact.id).with_for_update().execution_options(populate_existing=True)).all()
    by_id = {row.id: row for row in selected}
    # Evaluate time after lock acquisition; a fact may expire while waiting.
    now = utcnow()
    rows = []
    for fact_id, version in versions.items():
        row = by_id.get(fact_id)
        if (row is None or row.version != version
            or (row.expires_at is not None and aware(row.expires_at) <= now)
            or is_stale(row.updated_at, now=now,
                        max_age_seconds=settings.max_memory_context_age_seconds)):
            raise CoworkerError(
                "memory_pins_changed",
                "A selected memory was corrected, deleted, expired, or became stale. Review and reselect.",
                409,
            )
        rows.append(row)
    return rows


class MemoryRepository:
    def __init__(self, sessions, settings: Settings):
        self.sessions, self.settings = sessions, settings

    def _workspace(self, db, owner: str) -> str:
        value = db.scalar(select(Workspace.id).where(Workspace.owner_id == owner))
        if value is None:
            raise not_found()
        return value

    def _audit(self, db, owner: str, resource: str, action: str):
        db.add(AuditEvent(id=str(uuid4()), owner_id=owner, resource_id=resource, action=action))

    def _dto(self, row: MemoryFact) -> dict:
        return {
            "id": row.id,
            "namespace": row.namespace,
            "key": row.key,
            "value": row.value,
            "language": row.language,
            "provenance": {"type": row.provenance_type, "ref": row.provenance_ref},
            "version": row.version,
            "expires_at": iso(row.expires_at) if row.expires_at else None,
            "created_at": iso(row.created_at),
            "updated_at": iso(row.updated_at),
            "active": row.expires_at is None or aware(row.expires_at) > utcnow(),
        }

    def _enabled(self):
        if not self.settings.agent_memory_enabled:
            raise CoworkerError("agent_memory_unavailable", "Structured memory is not enabled in this workspace yet.", 409)

    def create(self, owner: str, request: MemoryFactCreate) -> dict:
        self._enabled()
        with self.sessions.begin() as db:
            if db.scalar(select(Account.id).where(Account.id == owner).with_for_update()) is None:
                raise not_found()
            workspace_id = self._workspace(db, owner)
            if db.scalar(select(func.count()).select_from(MemoryFact).where(MemoryFact.owner_id == owner)) >= self.settings.max_memory_facts:
                raise CoworkerError("memory_limit", "Your structured memory fact limit has been reached.", 429)
            old = db.scalar(select(MemoryFact).where(
                MemoryFact.owner_id == owner,
                MemoryFact.workspace_id == workspace_id,
                MemoryFact.namespace == request.namespace,
                MemoryFact.key == request.key,
            ))
            if old is not None:
                raise CoworkerError("memory_conflict", "A memory fact with this namespace and key already exists.", 409)
            require_work_access(db, self.settings, owner, operation="memory.create")
            if request.expires_at is not None and aware(request.expires_at) <= utcnow():
                raise CoworkerError("memory_expiry", "Memory expiry must be in the future.", 422)
            row = MemoryFact(
                id=str(uuid4()), owner_id=owner, workspace_id=workspace_id,
                namespace=request.namespace, key=request.key, value=request.value,
                language=request.language, provenance_type="user", provenance_ref=None,
                version=1, expires_at=request.expires_at,
            )
            db.add(row)
            self._audit(db, owner, row.id, "memory.created")
            db.flush()
            return self._dto(row)

    def list(self, owner: str) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(MemoryFact).where(
                MemoryFact.owner_id == owner,
            ).order_by(MemoryFact.namespace, MemoryFact.key)).all()
            return [self._dto(row) for row in rows]

    @staticmethod
    def _lock_owner_for_mutation(db, owner: str) -> None:
        # Serialize per-owner mutations before fact/proposal locks and audit
        # FK writes. NO KEY UPDATE is compatible with reference KEY SHARE.
        if db.scalar(select(Account.id).where(
            Account.id == owner,
        ).with_for_update(key_share=True)) is None:
            raise not_found()

    def update(self, owner: str, fact_id: str, request: MemoryFactUpdate) -> dict:
        self._enabled()
        with self.sessions.begin() as db:
            self._lock_owner_for_mutation(db, owner)
            row = db.scalar(select(MemoryFact).where(
                MemoryFact.id == fact_id, MemoryFact.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if request.expected_version is not None and row.version != request.expected_version:
                raise CoworkerError(
                    "memory_revision_conflict", "Memory changed. Review its latest version before editing.", 409,
                )
            if request.expires_at is not None and aware(request.expires_at) <= utcnow():
                raise CoworkerError("memory_expiry", "Memory expiry must be in the future.", 422)
            require_work_access(db, self.settings, owner, operation="memory.update")
            row.value = request.value
            row.language = request.language
            row.expires_at = request.expires_at
            row.version += 1
            row.updated_at = utcnow()
            self._audit(db, owner, row.id, "memory.updated")
            return self._dto(row)

    def delete(self, owner: str, fact_id: str) -> dict:
        with self.sessions.begin() as db:
            self._lock_owner_for_mutation(db, owner)
            row = db.scalar(select(MemoryFact).where(
                MemoryFact.id == fact_id, MemoryFact.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            # A nullable, non-cascading FK retains the proposal review record.
            # Detach every same-scope reference before deleting the fact.
            # Account mutation locking also serializes concurrent acceptance.
            db.execute(update(MemoryProposal).where(
                MemoryProposal.accepted_fact_id == row.id,
                MemoryProposal.owner_id == owner,
                MemoryProposal.workspace_id == row.workspace_id,
            ).values(accepted_fact_id=None))
            db.delete(row)
            self._audit(db, owner, fact_id, "memory.deleted")
        return {"deleted": True, "id": fact_id}

    @staticmethod
    def _proposal_dto(row: MemoryProposal) -> dict:
        state = "expired" if row.state == "proposed" and aware(row.expires_at) <= utcnow() else row.state
        return {
            "id": row.id,
            "run_id": row.run_id,
            "namespace": row.namespace,
            "key": row.key,
            "value": row.value,
            "language": row.language,
            "source_refs": list(row.source_refs or []),
            "state": state,
            "accepted_fact_id": row.accepted_fact_id,
            "expires_at": iso(row.expires_at),
            "created_at": iso(row.created_at),
            "reviewed_at": iso(row.reviewed_at) if row.reviewed_at else None,
        }

    def propose_from_agent(
        self,
        owner: str,
        run_id: str,
        proposal: AgentMemoryProposal,
        source_map: dict[str, dict],
        *, _db=None, admitted_planner_call: int | None = None,
    ) -> dict:
        self._enabled()
        if not self.settings.context_retrieval_enabled:
            raise CoworkerError("context_retrieval_unavailable", "Context retrieval is not enabled.", 409)
        if not set(proposal.source_ids).issubset(source_map):
            raise CoworkerError("memory_proposal_source", "The memory proposal cites an unavailable context source.", 409)
        with (nullcontext(_db) if _db is not None else self.sessions.begin()) as db:
            run = db.scalar(select(AgentRun).where(
                AgentRun.id == run_id, AgentRun.owner_id == owner,
            ).with_for_update())
            if run is None:
                raise not_found()
            # Revalidate run authority at persistence time, not only before the
            # asynchronous planner call. Cancellation and terminal transitions use
            # the same run-row lock, so a late response cannot create new memory.
            if run.cancel_requested or run.state in {
                "completed", "failed", "cancelled", "needs_input", "blocked",
            }:
                raise CoworkerError(
                    "agent_cancelled",
                    "The Agent run is no longer active.",
                    409,
                )
            existing = db.scalar(select(MemoryProposal).where(
                MemoryProposal.owner_id == owner,
                MemoryProposal.run_id == run.id,
                MemoryProposal.namespace == proposal.namespace,
                MemoryProposal.key == proposal.key,
                MemoryProposal.state == "proposed",
                MemoryProposal.expires_at > utcnow(),
            ).order_by(MemoryProposal.created_at.desc()).limit(1))
            if existing is not None:
                return self._proposal_dto(existing)
            if getattr(self.settings, "access_policy_enabled", False) and admitted_planner_call is not None:
                from .planner_settlement import require_planner_settlement
                require_planner_settlement(db, run, admitted_planner_call, purpose="planner")
                decision = db.scalar(select(AgentDecision).where(
                    AgentDecision.run_id == run.id, AgentDecision.owner_id == owner,
                    AgentDecision.planner_call == admitted_planner_call,
                ))
                if (decision is None or not isinstance(decision.payload, dict)
                        or decision.payload.get("memory_proposal") != proposal.model_dump(mode="json")):
                    raise CoworkerError(
                        "planner_result_mismatch", "The memory suggestion does not match the admitted planner result.", 409,
                    )
            else:
                require_work_access(db, self.settings, owner, operation="memory.propose")
            active = db.scalar(select(func.count()).select_from(MemoryProposal).where(
                MemoryProposal.owner_id == owner,
                MemoryProposal.state == "proposed",
                MemoryProposal.expires_at > utcnow(),
            ))
            if active >= self.settings.max_memory_proposals:
                raise CoworkerError("memory_proposal_limit", "Your pending memory proposal limit has been reached.", 429)
            refs = [
                {"source_id": source_id, **source_map[source_id]}
                for source_id in proposal.source_ids
            ]
            row = MemoryProposal(
                id=str(uuid4()),
                owner_id=owner,
                workspace_id=run.workspace_id,
                run_id=run.id,
                namespace=proposal.namespace,
                key=proposal.key,
                value=proposal.value,
                language=proposal.language,
                source_refs=refs,
                state="proposed",
                expires_at=utcnow() + timedelta(hours=24),
            )
            db.add(row)
            self._audit(db, owner, row.id, "memory.proposed")
            db.flush()
            return self._proposal_dto(row)

    def proposals(self, owner: str) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(MemoryProposal).where(
                MemoryProposal.owner_id == owner,
            ).order_by(MemoryProposal.created_at.desc()).limit(50)).all()
            return [self._proposal_dto(row) for row in rows]

    def _validate_proposal_sources(self, db, row: MemoryProposal) -> None:
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == row.run_id, AgentRun.owner_id == row.owner_id,
        ))
        if run is None:
            raise CoworkerError("memory_proposal_source_invalidated", "A cited context source is no longer available.", 409)
        try:
            require_admitted_conversation_run_sources(db, run)
        except CoworkerError:
            raise CoworkerError(
                "memory_proposal_source_invalidated", "A cited context source is no longer available.", 409,
            ) from None
        for ref in list(row.source_refs or []):
            if ref.get("type") == "goal":
                continue
            if ref.get("type") != "document":
                raise CoworkerError("memory_proposal_source_invalidated", "A cited context source is no longer available.", 409)
            version = db.scalar(select(DocumentVersion).where(
                DocumentVersion.id == ref.get("version_id"),
                DocumentVersion.owner_id == row.owner_id,
                DocumentVersion.sha256 == ref.get("sha256"),
                DocumentVersion.state == "uploaded",
            ))
            document = db.scalar(select(Document).where(
                Document.id == ref.get("document_id"),
                Document.owner_id == row.owner_id,
                Document.deleted.is_(False),
            ))
            if (version is None or document is None or version.document_id != document.id
                or (version.expires_at is not None and aware(version.expires_at) <= utcnow())):
                raise CoworkerError("memory_proposal_source_invalidated", "A cited context source is no longer available.", 409)

    def accept_proposal(self, owner: str, proposal_id: str) -> dict:
        self._enabled()
        with self.sessions.begin() as db:
            self._lock_owner_for_mutation(db, owner)
            row = db.scalar(select(MemoryProposal).where(
                MemoryProposal.id == proposal_id,
                MemoryProposal.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if row.state == "accepted":
                # A deleted accepted fact must never be recreated by replay.
                fact = db.scalar(select(MemoryFact).where(
                    MemoryFact.id == row.accepted_fact_id,
                    MemoryFact.owner_id == owner,
                    MemoryFact.workspace_id == row.workspace_id,
                )) if row.accepted_fact_id is not None else None
                return {"proposal": self._proposal_dto(row), "fact": self._dto(fact) if fact else None}
            if row.state != "proposed" or aware(row.expires_at) <= utcnow():
                if row.state == "proposed":
                    row.state = "expired"
                    row.reviewed_at = utcnow()
                raise CoworkerError("memory_proposal_unavailable", "This memory proposal can no longer be accepted.", 409)
            require_work_access(db, self.settings, owner, operation="memory.accept")
            self._validate_proposal_sources(db, row)
            fact = db.scalar(select(MemoryFact).where(
                MemoryFact.owner_id == owner,
                MemoryFact.workspace_id == row.workspace_id,
                MemoryFact.namespace == row.namespace,
                MemoryFact.key == row.key,
            ).with_for_update())
            if fact is None:
                if db.scalar(select(func.count()).select_from(MemoryFact).where(
                    MemoryFact.owner_id == owner,
                )) >= self.settings.max_memory_facts:
                    raise CoworkerError("memory_limit", "Your structured memory fact limit has been reached.", 429)
                fact = MemoryFact(
                    id=str(uuid4()), owner_id=owner, workspace_id=row.workspace_id,
                    namespace=row.namespace, key=row.key, value=row.value,
                    language=row.language, provenance_type="proposal", provenance_ref=row.id,
                    version=1, expires_at=None,
                )
                db.add(fact)
            else:
                fact.value = row.value
                fact.language = row.language
                fact.provenance_type = "proposal"
                fact.provenance_ref = row.id
                fact.version += 1
                fact.updated_at = utcnow()
            db.flush()
            row.state = "accepted"
            row.accepted_fact_id = fact.id
            row.reviewed_at = utcnow()
            self._audit(db, owner, row.id, "memory.proposal_accepted")
            self._audit(db, owner, fact.id, "memory.created_from_proposal")
            return {"proposal": self._proposal_dto(row), "fact": self._dto(fact)}

    def reject_proposal(self, owner: str, proposal_id: str) -> dict:
        with self.sessions.begin() as db:
            self._lock_owner_for_mutation(db, owner)
            row = db.scalar(select(MemoryProposal).where(
                MemoryProposal.id == proposal_id,
                MemoryProposal.owner_id == owner,
            ).with_for_update())
            if row is None:
                raise not_found()
            if row.state == "rejected":
                return self._proposal_dto(row)
            if row.state != "proposed" or aware(row.expires_at) <= utcnow():
                if row.state == "proposed":
                    row.state = "expired"
                    row.reviewed_at = utcnow()
                raise CoworkerError("memory_proposal_unavailable", "This memory proposal can no longer be rejected.", 409)
            row.state = "rejected"
            row.reviewed_at = utcnow()
            self._audit(db, owner, row.id, "memory.proposal_rejected")
            return self._proposal_dto(row)

    def context_for_run(self, owner: str, run_id: str) -> dict:
        with self.sessions() as db:
            run = db.scalar(select(AgentRun).where(
                AgentRun.id == run_id, AgentRun.owner_id == owner,
            ))
            if run is None:
                raise not_found()
            # Presence, not truthiness, distinguishes an explicit empty brief
            # selection from legacy Agent runs which retrieve by namespace.
            brief_context = dict(run.project_context or {})
            if "memory_pins" in brief_context:
                rows = require_current_memory_pins(
                    db, owner, run.workspace_id, brief_context["memory_pins"], self.settings,
                )
            else:
                if not self.settings.agent_memory_enabled:
                    return {"facts": [], "provenance": []}
                namespaces = list(run.memory_namespaces or [])
                if not namespaces:
                    return {"facts": [], "provenance": []}
                now = utcnow()
                rows = db.scalars(select(MemoryFact).where(
                    MemoryFact.owner_id == owner,
                    MemoryFact.workspace_id == run.workspace_id,
                    MemoryFact.namespace.in_(namespaces),
                    (MemoryFact.expires_at.is_(None) | (MemoryFact.expires_at > now)),
                ).order_by(MemoryFact.updated_at.desc()).limit(
                    max(self.settings.max_memory_context_facts * 3, self.settings.max_memory_context_facts)
                )).all()
            current_instructions = [run.goal]
            reviewed = (run.reviewed_brief or {}).get("brief")
            if isinstance(reviewed, dict) and isinstance(reviewed.get("constraints"), list):
                current_instructions.extend(
                    constraint for constraint in reviewed["constraints"] if isinstance(constraint, str)
                )
            now = utcnow()
            ranked = []
            for row in rows:
                if is_stale(
                    row.updated_at,
                    now=now,
                    max_age_seconds=self.settings.max_memory_context_age_seconds,
                ):
                    continue
                if (
                    "memory_pins" in brief_context
                    and isinstance(reviewed, dict)
                    and reviewed_language_memory_conflict(
                        reviewed.get("output_language", "auto"), row.key, row.value,
                    )
                ) or any(
                    memory_conflict(instruction, row.key, row.value) is not None
                    for instruction in current_instructions
                ):
                    # Current reviewed instructions take precedence for this run.
                    continue
                # A key is model-visible metadata, not a trusted identifier.
                # Suppress the fact rather than rewriting its identity or leaking it.
                _, key_redactions = filter_sensitive(row.key)
                if key_redactions:
                    continue
                value, redactions = filter_sensitive(row.value)
                if not value.strip():
                    continue
                score = relevance_score(
                    run.goal,
                    f"{row.key} {value}",
                    source_type="durable_memory",
                    updated_at=row.updated_at,
                    now=now,
                    max_age_seconds=self.settings.max_memory_context_age_seconds,
                )
                ranked.append((score, row.updated_at, row, value, redactions))

            ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
            facts, provenance, context_metadata, used = [], [], [], 0
            seen = set()
            for score, _updated_at, row, value, redactions in ranked:
                dedupe_key = (row.namespace, row.key, " ".join(value.casefold().split()))
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                entry = {
                    "namespace": row.namespace,
                    "key": row.key,
                    "value": value,
                    "language": row.language,
                }
                encoded = json.dumps(entry, ensure_ascii=False, sort_keys=True).encode("utf-8")
                if used + len(encoded) > self.settings.max_memory_context_bytes:
                    continue
                used += len(encoded)
                facts.append(entry)
                provenance.append({
                    "id": row.id,
                    "version": row.version,
                })
                context_metadata.append({
                    "id": row.id,
                    "version": row.version,
                    "relevance_score": score,
                    "updated_at": iso(row.updated_at),
                    "expires_at": iso(row.expires_at) if row.expires_at else None,
                    "redactions": redactions,
                    "source_type": "durable_memory",
                })
                if len(facts) >= self.settings.max_memory_context_facts:
                    break
            result = {"facts": facts, "provenance": provenance}
            if context_metadata:
                result["context_metadata"] = context_metadata
            return result
