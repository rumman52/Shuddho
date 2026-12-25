"""Validate durable paid planner admission for inert result settlement only."""
from __future__ import annotations

import hashlib

from sqlalchemy import select

from .errors import CoworkerError
from .models import AgentCheckpoint


PLANNER_ADMISSION_KIND = "planner_work_admitted"


def result_key_digest(value: str | None) -> str | None:
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value is not None else None


def require_planner_settlement(db, run, call: int, *, purpose: str,
                               result_key: str | None = None) -> None:
    """A request parameter alone never authorizes persistence after downgrade.

    The admission checkpoint is committed with the paid capacity reservation.
    Unlike a transient capacity lease it survives settlement/lease cleanup; it
    grants no new inference, approval, tool execution, or accepted memory fact.
    """
    row = None
    if type(call) is int and 1 <= call <= int(run.planner_calls):
        row = db.scalar(select(AgentCheckpoint).where(
            AgentCheckpoint.run_id == run.id,
            AgentCheckpoint.owner_id == run.owner_id,
            AgentCheckpoint.checkpoint_key == f"{PLANNER_ADMISSION_KIND}:0:{call}",
            AgentCheckpoint.kind == PLANNER_ADMISSION_KIND,
        ))
    evidence = row.evidence if row is not None and isinstance(row.evidence, dict) else {}
    if not (
        evidence.get("schema_version") == 1
        and evidence.get("planner_call") == call
        and evidence.get("purpose") == purpose
        and evidence.get("result_key_sha256") == result_key_digest(result_key)
        and evidence.get("route_lane") == "legacy_paid"
        and evidence.get("entitlement_tier") == "PAID"
        and isinstance(evidence.get("entitlement_revision"), str)
        and evidence["entitlement_revision"]
    ):
        raise CoworkerError(
            "planner_admission_missing",
            "The generated output does not match an admitted planner call.",
            409,
        )
