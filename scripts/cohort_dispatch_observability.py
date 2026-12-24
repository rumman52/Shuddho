"""Read-only, aggregate dispatch and worker measurements from durable ledgers."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select

from services.coworker.automation_repository import AutomationRepository
from services.coworker.models import (
    AgentEvent, AgentOutbox, AgentRun, Automation, AutomationOccurrence, AutomationRevision,
    Notification, Outbox, Task, TaskEvent, WorkerClaim, WorkerInstance,
)
from services.coworker.reviewed_skill_registry import WORKER_ACTIVE_STATES, WORKER_HEARTBEAT_TTL_SECONDS


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _dispatch_summary(db, resource, outbox_id, claim_type, *, owners, task_queue, cutoff, now):
    # Outbox membership distinguishes independently admitted work from inline
    # child work. Keep unclaimed admissions in the denominator, and use only
    # the earliest durable claim on the configured queue, not every retry.
    statement = (
        select(resource.created_at, func.min(WorkerClaim.claimed_at))
        .select_from(resource)
        .join(outbox_id.class_, outbox_id == resource.id)
        .outerjoin(WorkerClaim, and_(
            WorkerClaim.resource_id == resource.id,
            WorkerClaim.claim_type == claim_type,
            WorkerClaim.task_queue == task_queue,
        ))
        .where(resource.owner_id.in_(owners), resource.created_at >= cutoff, resource.created_at <= now)
        .group_by(resource.id, resource.created_at)
    )
    admissions = unobserved = invalid_clock = 0
    delays = []
    for created, first_claim in db.execute(statement):
        admissions += 1
        if first_claim is None:
            unobserved += 1
            continue
        start, end = _utc(created), _utc(first_claim)
        if not start <= end <= now:
            invalid_clock += 1
            continue
        delays.append((end - start) // timedelta(milliseconds=1))
    delays.sort()

    def nearest_rank(quantile):
        return delays[math.ceil(len(delays) * quantile) - 1] if delays else None

    return {
        "admissions": admissions,
        "samples": len(delays),
        "unobserved": unobserved,
        "invalid_clock": invalid_clock,
        "p50_ms": nearest_rank(0.50),
        "p95_ms": nearest_rank(0.95),
    }


def _admitted_completion_summary(db, resource, outbox_id, event, event_id, *, owners, cutoff, now):
    """Classify retained durable admissions without inferring human acceptance."""
    event_binding = [event_id == resource.id, event.sequence == resource.event_sequence]
    if resource is AgentRun:
        event_binding.append(event.owner_id == resource.owner_id)
    statement = (
        select(resource.created_at, resource.deadline_at, resource.state, event.state, event.created_at)
        .select_from(resource)
        .join(outbox_id.class_, outbox_id == resource.id)
        .outerjoin(event, and_(*event_binding))
        .where(resource.owner_id.in_(owners), resource.created_at >= cutoff, resource.created_at < now)
    )
    counts = dict.fromkeys((
        "admissions", "completed_on_time", "completed_late", "failed", "cancelled",
        "needs_input", "blocked", "overdue_active", "right_censored", "unverified", "invalid_clock",
    ), 0)
    terminal_other = {"failed", "cancelled", "needs_input"}
    active = {"queued", "running"}
    if resource is AgentRun:
        terminal_other.add("blocked")
        active.update({"planning", "awaiting_approval"})
    for created, deadline, state, event_state, event_at in db.execute(statement):
        counts["admissions"] += 1
        created, deadline = _utc(created), _utc(deadline)
        if deadline < created or (event_at is not None and not created <= _utc(event_at) <= now):
            counts["invalid_clock"] += 1
        elif event_at is None or event_state != state:
            counts["unverified"] += 1
        elif state == "completed":
            counts["completed_on_time" if _utc(event_at) <= deadline else "completed_late"] += 1
        elif state in terminal_other:
            counts[state] += 1
        elif state in active:
            counts["overdue_active" if deadline <= now else "right_censored"] += 1
        else:
            counts["unverified"] += 1
    return counts


def _worker_summary(db, *, task_queue, now):
    statement = select(WorkerInstance.state, WorkerInstance.started_at, WorkerInstance.heartbeat_at).where(
        WorkerInstance.task_queue == task_queue,
        WorkerInstance.state.in_(WORKER_ACTIVE_STATES),
    )
    active = fresh_running = stale = invalid_clock = starting = draining = 0
    oldest = None
    ttl = timedelta(seconds=WORKER_HEARTBEAT_TTL_SECONDS)
    for state, started, heartbeat in db.execute(statement):
        active += 1
        starting += state == "starting"
        draining += state == "draining"
        heartbeat = _utc(heartbeat)
        if not _utc(started) <= heartbeat <= now:
            invalid_clock += 1
            continue
        age = now - heartbeat
        oldest = age if oldest is None else max(oldest, age)
        if age > ttl:
            stale += 1
        elif state == "running":
            fresh_running += 1
    return {
        "active_rows": active,
        "fresh_running": fresh_running,
        "stale": stale,
        "invalid_clock": invalid_clock,
        "starting": starting,
        "draining": draining,
        "oldest_valid_heartbeat_age_seconds": oldest // timedelta(seconds=1) if oldest is not None else None,
    }


def _scheduled_ledger_summary(db, *, owners, cutoff, now):
    """Measure only observed time-triggered rows, not unseen schedule firings.

    Read the immutable occurrence revision rather than the mutable current
    schedule. Owner/goal/occurrence bindings prevent unrelated runs or notices
    from becoming admission observations. Never infer delivery or completion.
    """
    occurrence = AutomationOccurrence
    revision = AutomationRevision
    schedule_kind = revision.snapshot["schedule"]["kind"].as_string()
    profile = revision.snapshot["run_profile"].as_string()
    statement = (
        select(occurrence.owner_id, occurrence.automation_id, occurrence.automation_revision,
               occurrence.occurrence_key, occurrence.due_at, occurrence.created_at,
               occurrence.state, occurrence.run_id, schedule_kind, profile,
               AgentRun.created_at, Notification.created_at, Automation.id,
               or_(occurrence.trigger_event_id.is_not(None), occurrence.trigger_snapshot_id.is_not(None),
                   occurrence.trigger_start_at.is_not(None)))
        .select_from(occurrence)
        .outerjoin(Automation, and_(Automation.id == occurrence.automation_id,
                                    Automation.owner_id == occurrence.owner_id))
        .outerjoin(revision, and_(revision.automation_id == occurrence.automation_id,
                                  revision.revision == occurrence.automation_revision,
                                  revision.owner_id == occurrence.owner_id))
        .outerjoin(AgentRun, and_(AgentRun.id == occurrence.run_id,
                                  AgentRun.owner_id == occurrence.owner_id,
                                  AgentRun.goal_id == revision.snapshot["goal_id"].as_string(),
                                  AgentRun.goal_revision == revision.snapshot["goal_revision"].as_integer()))
        .outerjoin(Notification, and_(Notification.occurrence_id == occurrence.id,
                                       Notification.automation_id == occurrence.automation_id,
                                       Notification.owner_id == occurrence.owner_id,
                                       Notification.source_kind == AutomationRepository.REMINDER_SOURCE_KIND,
                                       Notification.source_id == occurrence.id))
        .where(occurrence.owner_id.in_(owners), occurrence.due_at >= cutoff,
               occurrence.due_at < now)
    )
    counts = dict.fromkeys(("observed_rows", "time_triggered", "non_time_triggered", "unclassified",
                           "run_samples", "reminder_samples", "invalid_binding", "invalid_clock",
                           "skipped", "blocked", "buffered", "accepting", "other_state"), 0)
    runs, reminders = [], []
    for owner, automation, rev, key, due, created, state, run_id, kind, run_profile, run_at, notice_at, automation_match, other_trigger in db.execute(statement):
        counts["observed_rows"] += 1
        if automation_match is None or kind not in ("daily", "weekly", "once", "event", "meeting", "deadline") or not run_profile:
            counts["unclassified"] += 1
            continue
        if kind not in ("daily", "weekly", "once"):
            counts["non_time_triggered"] += 1
            continue
        due = _utc(due)
        if (other_trigger or run_profile not in ("goal", "reminder", "briefing", "email", "proactive")
                or key != AutomationRepository.occurrence_key(owner, automation, rev, due)):
            counts["unclassified"] += 1
            continue
        counts["time_triggered"] += 1
        if state == "accepted" and run_profile != "reminder" and run_at is not None and notice_at is None:
            event_at, observations, key = _utc(run_at), runs, "run_samples"
        elif state == "notified" and run_profile == "reminder" and run_id is None and notice_at is not None:
            event_at, observations, key = _utc(notice_at), reminders, "reminder_samples"
        elif state in ("skipped", "blocked", "buffered", "accepting") and run_id is None and notice_at is None:
            counts[state] += 1
            continue
        else:
            counts["invalid_binding" if state in ("accepted", "notified") or run_id is not None or notice_at is not None else "other_state"] += 1
            continue
        if not due <= _utc(created) <= event_at <= now:
            counts["invalid_clock"] += 1
            continue
        observations.append((event_at - due) // timedelta(milliseconds=1))
        counts[key] += 1

    for prefix, values in (("run", runs), ("reminder", reminders)):
        values.sort()
        for label, quantile in (("p50_ms", 0.50), ("p95_ms", 0.95)):
            counts[f"{prefix}_{label}"] = values[math.ceil(len(values) * quantile) - 1] if values else None
    return counts


def collect_dispatch_observability(db, *, owners, task_queue: str, cutoff: datetime, now: datetime) -> dict:
    """Measure dispatch admission-to-claim lag, not Temporal execution latency.

    Dispatch results are cohort scoped; heartbeat inventory is queue wide.
    Only aggregate numbers leave this read-only collector. A fresh heartbeat
    is not proof of successful Temporal polling or release qualification.
    """
    now, cutoff = _utc(now), _utc(cutoff)
    if cutoff > now:
        raise ValueError("Dispatch observation cutoff cannot be after observation time.")
    scope = dict(owners=owners, task_queue=task_queue, cutoff=cutoff, now=now)
    return {
        "dispatch": {
            "tasks": _dispatch_summary(db, Task, Outbox.task_id, "task_dispatch", **scope),
            "agents": _dispatch_summary(db, AgentRun, AgentOutbox.run_id, "agent_dispatch", **scope),
        },
        "admitted_completion_ledger": {
            "tasks": _admitted_completion_summary(
                db, Task, Outbox.task_id, TaskEvent, TaskEvent.task_id, owners=owners, cutoff=cutoff, now=now,
            ),
            "agents": _admitted_completion_summary(
                db, AgentRun, AgentOutbox.run_id, AgentEvent, AgentEvent.run_id, owners=owners, cutoff=cutoff, now=now,
            ),
        },
        "workers": _worker_summary(db, task_queue=task_queue, now=now),
        "scheduled_ledger": _scheduled_ledger_summary(db, owners=owners, cutoff=cutoff, now=now),
    }
