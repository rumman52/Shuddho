from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for dispatch observability tests")
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from services.coworker.models import (
    Account, AgentOutbox, AgentRun, Base, Outbox, Task, WorkerClaim, WorkerInstance, Workspace,
)

NOW = datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc)
CUTOFF = NOW - timedelta(minutes=15)
QUEUE = "private-fixture-queue"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            for owner in ("member", "outsider"):
                session.add(Account(id=owner, issuer="fixture", subject=owner))
            session.flush()
            for owner in ("member", "outsider"):
                session.add(Workspace(id=owner + "-workspace", owner_id=owner))
            session.flush()
            yield session
    finally:
        engine.dispose()


def admission(db, ident, created, *, owner="member", agent=False, outbox=True):
    common = dict(id=ident, owner_id=owner, workspace_id=owner + "-workspace", idempotency_key=ident,
                  fingerprint="f" * 64, output_language="en", created_at=created, deadline_at=NOW + timedelta(hours=1))
    db.add(AgentRun(**common, goal="synthetic") if agent else Task(**common, instruction="synthetic", notes=""))
    db.flush()
    if outbox:
        db.add(AgentOutbox(run_id=ident) if agent else Outbox(task_id=ident))


def worker(db, ident, heartbeat, *, state="running", queue=QUEUE, started=None):
    db.add(WorkerInstance(id=ident, task_queue=queue, source_revision="a" * 40, state=state,
                          started_at=started or CUTOFF, heartbeat_at=heartbeat))
    db.flush()


def claim(db, ident, resource, at, *, agent=False, queue=QUEUE, worker_id="worker", state="completed"):
    db.add(WorkerClaim(id=ident, worker_id=worker_id, task_queue=queue, resource_id=resource,
                       claim_type="agent_dispatch" if agent else "task_dispatch", state=state,
                       claimed_at=at, completed_at=at if state == "completed" else None))


def collect(db):
    from scripts.cohort_dispatch_observability import collect_dispatch_observability
    return collect_dispatch_observability(db, owners=["member"], task_queue=QUEUE, cutoff=CUTOFF, now=NOW)


def test_admission_to_first_claim_scopes_and_deduplicates(db):
    worker(db, "worker", NOW)
    created = NOW - timedelta(seconds=30)
    for ident in ("claimed", "pending", "wrong-queue", "invalid", "future-claim"):
        admission(db, ident, created)
    admission(db, "other-owner", created, owner="outsider")
    admission(db, "inline", created, outbox=False)
    admission(db, "old", CUTOFF - timedelta(seconds=1))
    admission(db, "future", NOW + timedelta(seconds=1))
    admission(db, "agent", created, agent=True)
    claim(db, "first", "claimed", created + timedelta(milliseconds=1500))
    claim(db, "retry", "claimed", created + timedelta(seconds=9), state="active")
    worker(db, "other-worker", NOW, queue="other-queue")
    claim(db, "foreign-queue", "wrong-queue", created, queue="other-queue", worker_id="other-worker")
    claim(db, "early", "invalid", created - timedelta(seconds=1))
    claim(db, "future-clock", "future-claim", NOW + timedelta(seconds=1))
    claim(db, "other-owner-claim", "other-owner", created)
    claim(db, "inline-claim", "inline", created)
    claim(db, "old-claim", "old", CUTOFF)
    claim(db, "agent-claim", "agent", created + timedelta(seconds=3), agent=True)
    db.flush()
    result = collect(db)
    assert result["dispatch"]["tasks"] == {
        "admissions": 5, "samples": 1, "unobserved": 2, "invalid_clock": 2,
        "p50_ms": 1500, "p95_ms": 1500,
    }
    assert result["dispatch"]["agents"] == {
        "admissions": 1, "samples": 1, "unobserved": 0, "invalid_clock": 0,
        "p50_ms": 3000, "p95_ms": 3000,
    }


def test_worker_heartbeat_exact_boundary_and_unknown_clock(db):
    worker(db, "at-ttl", NOW - timedelta(seconds=15))
    worker(db, "stale", NOW - timedelta(seconds=15, microseconds=1))
    worker(db, "future", NOW + timedelta(microseconds=1))
    worker(db, "before-start", NOW - timedelta(seconds=2), started=NOW - timedelta(seconds=1))
    worker(db, "starting", NOW, state="starting")
    worker(db, "draining", NOW, state="draining")
    worker(db, "retired", NOW, state="drained")
    worker(db, "other", NOW, queue="other-queue")
    assert collect(db)["workers"] == {
        "active_rows": 6, "fresh_running": 1, "stale": 1, "invalid_clock": 2,
        "starting": 1, "draining": 1, "oldest_valid_heartbeat_age_seconds": 15,
    }


def test_empty_window_distinguishes_absent_measurement_from_zero(db):
    result = collect(db)
    empty = {"admissions": 0, "samples": 0, "unobserved": 0, "invalid_clock": 0, "p50_ms": None, "p95_ms": None}
    assert result["dispatch"] == {"tasks": empty, "agents": empty}
    assert result["workers"] == {
        "active_rows": 0, "fresh_running": 0, "stale": 0, "invalid_clock": 0,
        "starting": 0, "draining": 0, "oldest_valid_heartbeat_age_seconds": None,
    }


def test_nearest_rank_and_zero_delay(db):
    worker(db, "worker", NOW)
    for i, delay in enumerate((0, 10, 20, 30, 1000)):
        ident = f"task-{i}"
        admission(db, ident, NOW - timedelta(seconds=5))
        claim(db, "claim-" + ident, ident, NOW - timedelta(seconds=5) + timedelta(milliseconds=delay))
    db.flush()
    result = collect(db)["dispatch"]["tasks"]
    assert result["samples"] == 5
    assert result["p50_ms"] == 20
    assert result["p95_ms"] == 1000


def test_scheduled_ledger_observations_separate_runs_reminders_and_missing_evidence(db):
    from services.coworker.automation_repository import AutomationRepository
    from services.coworker.models import Automation, AutomationOccurrence, AutomationRevision, Notification, PersonalGoal

    due = NOW - timedelta(seconds=60)
    for owner in ("member", "outsider"):
        db.add(PersonalGoal(id=owner + "-goal", owner_id=owner, workspace_id=owner + "-workspace",
                            idempotency_key=owner + "-goal", fingerprint="f" * 64, objective="synthetic"))
    db.flush()
    for ident, owner, kind, profile in (
        ("goal", "member", "daily", "goal"), ("reminder", "member", "once", "reminder"),
        ("event", "member", "event", "goal"), ("outside", "outsider", "daily", "goal"),
    ):
        db.add(Automation(id=ident, owner_id=owner, workspace_id=owner + "-workspace",
                          goal_id=owner + "-goal", goal_revision=1, idempotency_key=ident,
                          fingerprint="f" * 64, schedule={"kind": kind}, run_profile=profile))
        db.flush()
        db.add(AutomationRevision(automation_id=ident, revision=1, owner_id=owner, snapshot={
            "schedule": {"kind": kind}, "run_profile": profile, "goal_id": owner + "-goal", "goal_revision": 1,
        }))
    db.flush()
    def occurrence(ident, automation, state, at, *, owner="member", rev=1, run_id=None):
        db.add(AutomationOccurrence(id=ident, owner_id=owner, automation_id=automation,
            automation_revision=rev, occurrence_key=AutomationRepository.occurrence_key(owner, automation, rev, at),
            due_at=at, created_at=at, updated_at=NOW, state=state, run_id=run_id))

    for ident, owner, start in (("run", "member", due + timedelta(seconds=3)),
                                ("foreign-run", "outsider", due + timedelta(seconds=5)),
                                ("early-run", "member", due - timedelta(seconds=5))):
        admission(db, ident, start, owner=owner, agent=True)
        row = db.get(AgentRun, ident)
        row.goal_id, row.goal_revision = owner + "-goal", 1
    occurrence("good", "goal", "accepted", due, run_id="run")
    occurrence("foreign", "goal", "accepted", due + timedelta(seconds=1), run_id="foreign-run")
    occurrence("bad-time", "goal", "accepted", due + timedelta(seconds=2), run_id="early-run")
    occurrence("pending", "goal", "buffered", due + timedelta(seconds=3))
    occurrence("skip", "goal", "skipped", due + timedelta(seconds=4))
    occurrence("missing-revision", "goal", "skipped", due + timedelta(seconds=5), rev=2)
    occurrence("reminder-observed", "reminder", "notified", due)
    occurrence("other-trigger", "event", "skipped", due)
    occurrence("wrong-trigger-marker", "goal", "skipped", due + timedelta(seconds=6))
    occurrence("foreign-owner", "outside", "skipped", due, owner="outsider")
    occurrence("outside-window", "goal", "skipped", CUTOFF - timedelta(seconds=1))
    occurrence("future", "goal", "skipped", NOW + timedelta(seconds=1))
    db.flush()
    db.get(AutomationOccurrence, "wrong-trigger-marker").trigger_start_at = due
    db.add(Notification(id="notice", owner_id="member", workspace_id="member-workspace",
        automation_id="reminder", occurrence_id="reminder-observed", source_kind="automation_reminder",
        source_id="reminder-observed", kind="automation_reminder", title="fixture", message="fixture",
        visible_at=due + timedelta(hours=1), expires_at=NOW + timedelta(days=1),
        created_at=due + timedelta(seconds=2)))
    db.flush()
    measured = collect(db)["scheduled_ledger"]
    assert measured == {
        "observed_rows": 9, "time_triggered": 6, "non_time_triggered": 1, "unclassified": 2,
        "run_samples": 1, "reminder_samples": 1, "invalid_binding": 1, "invalid_clock": 1,
        "skipped": 1, "blocked": 0, "buffered": 1, "accepting": 0, "other_state": 0,
        "run_p50_ms": 3000, "run_p95_ms": 3000, "reminder_p50_ms": 2000, "reminder_p95_ms": 2000,
    }


def test_scheduled_ledger_metrics_distinguish_missing_and_observed_zero(db):
    from scripts.cohort_observability_export import render_openmetrics
    from test_cohort_observability_export import result

    sample = result()
    assert "shuddho_coworker_cohort_scheduled_ledger_observed_rows NaN" in render_openmetrics(sample)
    metrics = collect(db)["scheduled_ledger"]
    assert metrics["observed_rows"] == 0 and metrics["run_p95_ms"] is None
    sample["snapshot"]["scheduled_ledger"] = metrics
    output = render_openmetrics(sample)
    assert "shuddho_coworker_cohort_scheduled_ledger_observed_rows 0" in output
    assert "shuddho_coworker_cohort_scheduled_ledger_run_p95_ms NaN" in output
