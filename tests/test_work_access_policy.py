"""Paid Work admission, recovery, and retained-history integration boundaries.

The tests publish the same trusted local projection consumed by real repositories.
No provider, Temporal server, or browser executor is contacted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
import shutil
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("temporalio")
from sqlalchemy import func, select

from services.coworker.access_policy import publish_entitlement
from services.coworker.agent_schemas import AgentRunCreate
from services.coworker.auth import Principal
from services.coworker.automation_schemas import AutomationCreate
from services.coworker.browser_schemas import BrowserNavigateCreate, BrowserSessionCreate
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.conversation_schemas import ConversationCreate, MessageCreate
from services.coworker.drafting import DeepSeekDraftModel
from services.coworker.errors import CoworkerError
from services.coworker.goal_schemas import GoalCreate
from services.coworker.memory_schemas import MemoryFactCreate
from services.coworker.migrate import upgrade
from services.coworker.models import (
    AccountEntitlement, AgentOutbox, AgentRun, Automation, AutomationOccurrence,
    AutomationScheduleOutbox, BrowserCommand, BrowserSession, Document,
    DailyUsage, ModelAttempt, Notification, NotificationOutbox, Outbox, ProviderLease, SandboxExecution,
    SandboxSession, Step, Task, WorkerClaim, utcnow,
)
from services.coworker.project_schemas import ProjectCreate
from services.coworker.runner import DocumentRunner
from services.coworker.sandbox_schemas import SandboxExecutionCreate, SandboxSessionCreate
from services.coworker.schemas import ResearchOptions, TaskCreate, UploadRequest
from services.coworker.transaction_schemas import TransactionCreate
from services.coworker.worker import _agent_error_is_retryable


@pytest.fixture(scope="module")
def work_database(tmp_path_factory):
    path = tmp_path_factory.mktemp("work-access-schema") / "template.sqlite3"
    upgrade(f"sqlite:///{path}")
    return path


@pytest.fixture
def work(tmp_path, work_database):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'access.sqlite3'}",
        auth_issuer="https://identity.example.test/auth/v1",
        environment="development", storage_backend="local",
        local_storage_path=tmp_path / "objects", access_policy_enabled=True,
        entitlement_source="fixture-authority", entitlement_source_version="v1",
        agent_runtime_enabled=True, work_services_enabled=True,
        conversations_enabled=True, projects_enabled=True,
        personal_goals_enabled=True, agent_memory_enabled=True,
        automations_enabled=True, deepseek_api_key="fixture-never-used",
    )
    shutil.copyfile(work_database, tmp_path / "access.sqlite3")
    result = Container.create(settings)
    owner = result.repository.ensure_account(Principal(
        settings.auth_issuer, "alice", int(time.time()) + 3600,
    ))["account_id"]
    yield result, owner
    result.repository.sessions.kw["bind"].dispose()


def publish(container, owner, tier):
    with container.repository.sessions.begin() as db:
        previous = db.get(AccountEntitlement, owner)
        sequence = previous.sequence + 1 if previous else 1
        now = utcnow()
        publish_entitlement(
            db, container.settings, owner=owner, tier=tier,
            source=container.settings.entitlement_source,
            source_version=container.settings.entitlement_source_version,
            revision=f"r{sequence}", sequence=sequence,
            observed_at=now, expires_at=now + timedelta(seconds=240),
        )


def task_request():
    return TaskCreate(instruction="Prepare the project report and email.",
                      notes="The project completed twelve reviews.")


def make_task(container, owner, key="task-access"):
    return container.repository.create_task(owner, task_request(), key)[0]


def make_agent(container, owner, key="agent-access"):
    return container.agent.create(owner, AgentRunCreate(
        goal="Prepare a bounded project report.",
    ), key)[0]


def make_automation(container, owner, *, profile="goal"):
    goal, _ = container.goals.create(owner, GoalCreate(
        objective="Prepare a daily project briefing.",
    ), "goal-access")
    request = AutomationCreate(
        goal_id=goal["id"], goal_revision=goal["revision"], timezone="UTC",
        schedule={"kind": "daily", "hour": 8, "minute": 30, "weekdays": []},
        run_profile=profile, catchup_window_seconds=3600,
    )
    automation, _ = container.automations.create(owner, request, "automation-access")
    return automation, request


def worker(container):
    identity = container.repository.register_worker(
        task_queue=container.settings.task_queue,
        source_revision=container.settings.source_revision,
    )
    assert container.repository.heartbeat_worker(identity) == "running"
    return identity


def assert_denied(code, call):
    with pytest.raises(CoworkerError) as error:
        call()
    assert error.value.code == code
    return error.value


@pytest.mark.parametrize("tier,code", [("FREE", "paid_access_required"),
                                       ("UNKNOWN", "entitlement_unavailable")])
def test_denied_work_allocates_no_task_run_document_or_provider_claim(work, tier, code):
    container, owner = work
    publish(container, owner, tier)
    assert_denied(code, lambda: make_task(container, owner))
    assert_denied(code, lambda: make_agent(container, owner))
    assert_denied(code, lambda: container.repository.create_upload(owner, UploadRequest(
        filename="notes.txt", byte_size=5, sha256="a" * 64,
    )))
    with container.repository.sessions() as db:
        for model in (Task, AgentRun, Document, Outbox, AgentOutbox, ProviderLease):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize("tier,code", [
    ("PAID", "task_execution_disabled"),
    ("FREE", "paid_access_required"),
    ("UNKNOWN", "entitlement_unavailable"),
])
def test_disabled_task_provider_preserves_document_access_policy(work, tier, code):
    container, owner = work
    settings = replace(container.settings, chat_provider="disabled", work_services_enabled=False)
    container.settings = container.repository.settings = settings
    publish(container, owner, tier)
    assert_denied(code, lambda: make_task(container, owner))
    body = b"Private writing without an AI task."
    request = UploadRequest(filename="notes.txt", byte_size=len(body), sha256=hashlib.sha256(body).hexdigest())
    if tier == "PAID":
        item = container.repository.create_upload(owner, request)
        pending = container.repository.get_upload(owner, item["id"])
        container.storage.put(pending["object_key"], body, "text/plain")
        container.repository.finish_upload(owner, item["id"])
        retained = container.repository.get_upload(owner, item["id"])
        assert retained["state"] == "uploaded"
        assert container.storage.get(retained["object_key"], len(body)) == body
        assert_denied("not_found", lambda: container.repository.get_upload("another-owner", item["id"]))
    else:
        assert_denied(code, lambda: container.repository.create_upload(owner, request))
    with container.repository.sessions() as db:
        for model in (Task, Outbox, ModelAttempt, ProviderLease, DailyUsage):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        assert db.scalar(select(func.count()).select_from(Document)) == int(tier == "PAID")


@pytest.mark.parametrize("provider", ["deepseek", "gemma"])
def test_disabled_task_provider_preserves_replay_history_and_settlement(work, provider):
    container, owner = work
    container.settings = container.repository.settings = replace(container.settings, chat_provider=provider)
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    attempt = container.repository.reserve_model(task["id"], 200)
    container.settings = container.repository.settings = replace(container.settings, chat_provider="disabled")
    replay, created = container.repository.create_task(owner, task_request(), "task-access")
    assert not created and replay["id"] == task["id"]
    assert container.repository.get_task(owner, task["id"])["id"] == task["id"]
    assert_denied("task_execution_disabled", lambda: make_task(container, owner, "new-task-disabled"))
    assert_denied("idempotency_conflict", lambda: container.repository.create_task(
        owner, TaskCreate(instruction="Different task", notes="Changed input."), "task-access",
    ))
    container.repository.settle_model(task["id"], attempt, 40, 2, "completed")
    with container.repository.sessions() as db:
        settled = db.get(ModelAttempt, (task["id"], attempt))
        assert settled.state == "completed" and settled.charged_tokens == 40
        assert db.scalar(select(func.count()).select_from(Task)) == 1
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0


@pytest.mark.parametrize("access_enabled", [True, False])
@pytest.mark.parametrize("boundary", ["claim", "dispatch", "reserve"])
def test_disabled_task_provider_stops_queued_work_before_capacity(work, access_enabled, boundary):
    container, owner = work
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    identity = worker(container)
    container.settings = container.repository.settings = replace(
        container.settings, chat_provider="disabled", access_policy_enabled=access_enabled,
    )
    if boundary == "claim":
        assert container.repository.claim_outbox(worker_id=identity) == []
    elif boundary == "dispatch":
        assert_denied("task_execution_disabled", lambda: container.repository.require_task_dispatch_access(task["id"]))
    else:
        assert_denied("task_execution_disabled", lambda: container.repository.reserve_model(task["id"], 200))
    with container.repository.sessions() as db:
        row = db.get(Outbox, task["id"])
        assert not row.delivered and row.lease_until is None and row.attempts == 0
        for model in (ModelAttempt, ProviderLease, WorkerClaim):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_disabled_task_provider_keeps_completed_phase_but_closes_new_execution(work):
    container, owner = work
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    container.repository.save_step(task["id"], "extract", {"sources": []})
    container.settings = container.repository.settings = replace(container.settings, chat_provider="disabled")
    assert container.repository.begin_phase(task["id"], "extract", "Read prior sources") == {"sources": []}
    assert_denied("task_execution_disabled", lambda: container.repository.begin_phase(task["id"], "draft", "Draft sources"))
    assert_denied("task_execution_disabled", lambda: container.repository.begin_phase(task["id"], "research", "Research sources"))
    with container.repository.sessions() as db:
        for model in (ModelAttempt, ProviderLease):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize("boundary", ["reserve", "runner"])
def test_disabled_task_provider_stops_research_before_credit_or_transport(work, boundary):
    from services.coworker.research import ResearchResult

    container, owner = work
    container.settings = container.repository.settings = replace(container.settings, research_services_enabled=True)
    publish(container, owner, "PAID")
    task, _ = container.repository.create_task(owner, TaskCreate(
        skill_id="research", instruction="Research a bounded public topic.",
        research=ResearchOptions(query="synthetic research fixture"),
    ), "research-before-disabled")
    container.settings = container.repository.settings = replace(container.settings, chat_provider="disabled")
    requests = []
    class Search:
        async def retrieve(self, options):
            requests.append(options)
            return ResearchResult(sources=[], metadata={}, credits=1)
    if boundary == "reserve":
        assert_denied("task_execution_disabled", lambda: container.repository.reserve_search(task["id"]))
    else:
        runner = DocumentRunner(container, research=Search())
        assert_denied("task_execution_disabled", lambda: asyncio.run(runner.research(container.repository.worker_task(task["id"]))))
    assert requests == []
    with container.repository.sessions() as db:
        assert db.get(Step, (task["id"], "search_attempt")) is None
        assert db.get(Step, (task["id"], "research")) is None
        for model in (ModelAttempt, ProviderLease):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize("key_present", [True, False])
def test_disabled_task_provider_refuses_direct_transport_even_with_configured_key(work, key_present):
    container, _ = work
    settings = replace(container.settings, chat_provider="disabled",
                       deepseek_api_key=container.settings.deepseek_api_key if key_present else "")
    requests = []
    def transport(request):
        requests.append(request)
        return httpx.Response(500, json={"error": "unexpected request"})
    model = DeepSeekDraftModel(settings, httpx.MockTransport(transport))
    assert_denied("task_execution_disabled", lambda: asyncio.run(model.generate([], "en", set())))
    assert requests == []


def test_exact_admission_replays_and_readbacks_survive_downgrade(work):
    container, owner = work
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    agent = make_agent(container, owner)
    project_request = ProjectCreate(name="Project archive")
    project, _ = container.projects.create(owner, project_request, "project-access")
    automation, automation_request = make_automation(container, owner)
    publish(container, owner, "FREE")
    replay, created = container.repository.create_task(owner, task_request(), "task-access")
    assert not created and replay["id"] == task["id"]
    replay, created = container.agent.create(owner, AgentRunCreate(
        goal="Prepare a bounded project report.",
    ), "agent-access")
    assert not created and replay["id"] == agent["id"]
    replay, created = container.projects.create(owner, project_request, "project-access")
    assert not created and replay["id"] == project["id"]
    replay, created = container.automations.create(owner, automation_request, "automation-access")
    assert not created and replay["id"] == automation["id"]
    assert container.agent.get(owner, agent["id"])["id"] == agent["id"]
    assert container.projects.get(owner, project["id"])["id"] == project["id"]
    assert container.automations.pause(owner, automation["id"], automation["revision"])["state"] == "paused"
    assert container.agent.cancel(owner, agent["id"])["cancel_requested"]
    assert_denied("paid_access_required", lambda: make_task(container, owner, "new-task"))


def test_free_plain_chat_remains_available_but_work_dispatch_does_not(work):
    container, owner = work
    publish(container, owner, "FREE")
    conversation, _ = container.conversations.create(owner, ConversationCreate(
        title="Retained chat",
    ), "chat-access")
    message, _ = container.conversations.append_message(owner, conversation["id"], MessageCreate(
        text="Create a detailed report about quarterly sales", client_request_key="first-message",
    ))
    assert_denied("paid_access_required", lambda: container.conversation_dispatch.dispatch(
        owner, conversation["id"], message["id"], expected_sequence=1,
    ))
    assert_denied("paid_access_required", lambda: container.projects.create(
        owner, ProjectCreate(name="New workspace"), "new-project",
    ))
    assert_denied("paid_access_required", lambda: container.goals.create(
        owner, GoalCreate(objective="New scheduled work"), "new-goal",
    ))
    assert_denied("paid_access_required", lambda: container.memory.create(owner, MemoryFactCreate(
        namespace="project", key="brief", value="New Work memory",
    )))
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(AgentRun)) == 0


def test_conversation_work_replay_is_retained_after_downgrade(work):
    container, owner = work
    publish(container, owner, "PAID")
    conversation, _ = container.conversations.create(owner, ConversationCreate(title="Reports"), "work-chat")
    message, _ = container.conversations.append_message(owner, conversation["id"], MessageCreate(
        text="Create a detailed report about quarterly sales", client_request_key="message-one",
    ))
    first, _ = container.conversation_dispatch.dispatch(owner, conversation["id"], message["id"], expected_sequence=1)
    publish(container, owner, "FREE")
    replay, created = container.conversation_dispatch.dispatch(owner, conversation["id"], message["id"], expected_sequence=1)
    assert not created and replay["run_id"] == first["run_id"]


def test_new_provider_claim_denied_but_committed_claims_settle_after_downgrade(work):
    container, owner = work
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    agent = make_agent(container, owner)
    task_attempt = container.repository.reserve_model(task["id"], 200)
    planner = container.agent.reserve_planner(agent["id"], 200)
    publish(container, owner, "FREE")
    assert_denied("paid_access_required", lambda: container.repository.reserve_model(task["id"], 200))
    assert_denied("paid_access_required", lambda: container.agent.reserve_planner(agent["id"], 200))
    container.repository.settle_model(task["id"], task_attempt, 40, 2, "completed")
    container.agent.settle_planner_capacity(agent["id"], planner["call"], 50)
    with container.repository.sessions() as db:
        attempt = db.get(ModelAttempt, (task["id"], task_attempt))
        assert attempt.state == "completed" and attempt.charged_tokens == 40
        assert db.get(AgentRun, agent["id"]).planner_actual_tokens == 50
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0


def test_actual_draft_transport_is_not_called_after_downgrade(work):
    container, owner = work
    publish(container, owner, "PAID")
    task = make_task(container, owner)
    requests = []
    def transport(request):
        requests.append(request)
        return httpx.Response(500, json={"error": "unexpected request"})
    runner = DocumentRunner(container, model=DeepSeekDraftModel(
        container.settings, httpx.MockTransport(transport),
    ))
    asyncio.run(runner.phase(task["id"], "extract"))
    publish(container, owner, "FREE")
    assert_denied("paid_access_required", lambda: asyncio.run(runner.phase(task["id"], "draft")))
    assert requests == []
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(ModelAttempt)) == 0


@pytest.mark.parametrize("kind", ["task", "agent"])
def test_unknown_queued_claim_recovers_without_allocating_provider_capacity(work, kind):
    container, owner = work
    publish(container, owner, "PAID")
    item = make_task(container, owner) if kind == "task" else make_agent(container, owner)
    repo = container.repository if kind == "task" else container.agent
    outbox = Outbox if kind == "task" else AgentOutbox
    row_model = Task if kind == "task" else AgentRun
    identity = worker(container)
    publish(container, owner, "UNKNOWN")
    assert repo.claim_outbox(worker_id=identity) == []
    with container.repository.sessions.begin() as db:
        row = db.get(outbox, item["id"])
        assert not row.delivered and row.lease_until is not None
        assert db.get(row_model, item["id"]).phase == "entitlement_pending"
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0
        row.lease_until = utcnow() - timedelta(seconds=1)
    publish(container, owner, "PAID")
    assert repo.claim_outbox(worker_id=identity) == [item["id"]]


@pytest.mark.parametrize("kind", ["task", "agent"])
def test_confirmed_free_closes_queued_work_without_restarting_on_upgrade(work, kind):
    container, owner = work
    publish(container, owner, "PAID")
    item = make_task(container, owner) if kind == "task" else make_agent(container, owner)
    repo = container.repository if kind == "task" else container.agent
    outbox = Outbox if kind == "task" else AgentOutbox
    row_model = Task if kind == "task" else AgentRun
    identity = worker(container)
    publish(container, owner, "FREE")
    assert repo.claim_outbox(worker_id=identity) == []
    with container.repository.sessions() as db:
        assert db.get(outbox, item["id"]).delivered
        assert db.get(row_model, item["id"]).error_code == "paid_access_required"
    publish(container, owner, "PAID")
    assert repo.claim_outbox(worker_id=identity) == []


@pytest.mark.parametrize("profile", ["goal", "reminder"])
def test_unknown_occurrence_recovers_exactly_once_without_premature_effect(work, profile):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner, profile=profile)
    due = utcnow()
    publish(container, owner, "UNKNOWN")
    pending = container.automations.accept_occurrence(automation["id"], automation["revision"], due)
    assert pending["state"] == "accepting" and pending["reason"] == "entitlement_unavailable"
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(AgentRun)) == 0
        assert db.scalar(select(func.count()).select_from(Notification)) == 0
    publish(container, owner, "PAID")
    recovered = container.automations.accept_occurrence(automation["id"], automation["revision"], due)
    replay = container.automations.accept_occurrence(automation["id"], automation["revision"], due)
    assert recovered["occurrence_id"] == replay["occurrence_id"] == pending["occurrence_id"]
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(AutomationOccurrence)) == 1
        assert db.scalar(select(func.count()).select_from(AgentRun)) == (1 if profile == "goal" else 0)
        assert db.scalar(select(func.count()).select_from(Notification)) == 1


def test_downgrade_persistently_pauses_automation_and_upgrade_requires_explicit_resume(work):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner)
    due = utcnow()
    publish(container, owner, "FREE")
    blocked = container.automations.accept_occurrence(automation["id"], automation["revision"], due)
    assert blocked["state"] == "blocked" and blocked["reason"] == "paid_access_required"
    paused = container.automations.get(owner, automation["id"])
    assert paused["state"] == "paused" and paused["revision"] == automation["revision"] + 1
    publish(container, owner, "PAID")
    replay = container.automations.accept_occurrence(automation["id"], automation["revision"], due)
    assert replay["state"] == "blocked" and replay["run_id"] is None
    assert container.automations.get(owner, automation["id"])["state"] == "paused"
    resumed = container.automations.resume(owner, automation["id"], paused["revision"])
    assert resumed["state"] == "active" and resumed["revision"] > paused["revision"]


def test_unknown_occurrence_is_bounded_by_original_catchup_window(work):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner)
    publish(container, owner, "UNKNOWN")
    expired = container.automations.accept_occurrence(
        automation["id"], automation["revision"], utcnow() - timedelta(hours=2),
    )
    assert expired["state"] == "skipped" and expired["reason"] == "catchup_window"


@pytest.mark.parametrize("tier,persisted", [("UNKNOWN", "active"), ("FREE", "paused")])
def test_schedule_reconciliation_stops_dispatch_and_bounds_unknown_rechecks(work, tier, persisted):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner)
    publish(container, owner, tier)
    desired = container.automations.claim_reconciliation()
    assert len(desired) == 1 and desired[0]["state"] == "paused"
    container.automations.reconciliation_applied(automation["id"], desired[0]["desired_revision"], False)
    with container.repository.sessions() as db:
        assert db.get(Automation, automation["id"]).state == persisted
        outbox = db.get(AutomationScheduleOutbox, automation["id"])
        if tier == "UNKNOWN":
            assert outbox.lease_until is not None
    assert container.automations.claim_reconciliation() == []


@pytest.mark.parametrize("kind", ["browser", "sandbox"])
def test_queued_browser_and_sandbox_do_not_start_after_downgrade(work, kind):
    container, owner = work
    publish(container, owner, "PAID")
    if kind == "browser":
        container.browser.settings = replace(container.settings, browser_enabled=True)
        session, _ = container.browser.create(owner, BrowserSessionCreate(
            purpose="research", start_url="https://example.com/",
        ), "browser-access")
        command = container.browser.prepare_navigation(owner, session["id"], BrowserNavigateCreate(url="https://example.com/"))
    else:
        container.sandbox.settings = replace(container.settings, code_execution_enabled=True)
        session, _ = container.sandbox.create(owner, SandboxSessionCreate(purpose="data_analysis"), "sandbox-access")
        command = container.sandbox.prepare_execution(owner, session["id"], SandboxExecutionCreate(source="print(2 + 2)"))
    publish(container, owner, "FREE")
    claimed = container.browser.claim_commands("browser-test") if kind == "browser" else container.sandbox.claim_executions("sandbox-test")
    assert claimed == []
    with container.repository.sessions() as db:
        model = BrowserCommand if kind == "browser" else SandboxExecution
        row = db.get(model, command["id"])
        assert row.state == "failed" and row.error_code == "paid_access_required"
        model = BrowserSession if kind == "browser" else SandboxSession
        assert db.get(model, session["id"]).state in {"cancelled", "failed"}


def test_paid_transaction_creation_replays_but_free_new_intent_is_denied(work):
    container, owner = work
    publish(container, owner, "PAID")
    container.transactions.settings = replace(container.settings, personal_transactions_enabled=True)
    request = TransactionCreate(transaction_kind="purchase", currency="USD", counterparty="Example")
    first, _ = container.transactions.create_public(owner, request, "transaction-access")
    publish(container, owner, "FREE")
    replay, created = container.transactions.create_public(owner, request, "transaction-access")
    assert not created and replay["id"] == first["id"]
    assert_denied("paid_access_required", lambda: container.transactions.create_public(owner, request, "new-transaction"))
    cancelled = container.transactions.transition(owner, first["id"], first["revision"], "cancelled")
    assert cancelled["state"] == "cancelled"


def test_worker_error_classification_never_retries_confirmed_downgrade():
    assert _agent_error_is_retryable(CoworkerError("entitlement_unavailable", "Pending", 503))
    assert not _agent_error_is_retryable(CoworkerError("paid_access_required", "Paid only", 403))
    assert not _agent_error_is_retryable(CoworkerError("planner_outcome_unknown", "Unknown provider outcome", 502))


def test_disabled_policy_preserves_legacy_admission_without_projection(work):
    container, owner = work
    container.repository.settings = replace(container.settings, access_policy_enabled=False)
    task = make_task(container, owner)
    assert task["state"] == "queued"
    with container.repository.sessions() as db:
        assert db.get(AccountEntitlement, owner) is None


@pytest.mark.parametrize("tier", ["FREE", "UNKNOWN"])
def test_notification_worker_rechecks_reminder_access_after_occurrence_admission(work, tier):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner, profile="reminder")
    occurrence = container.automations.accept_occurrence(automation["id"], automation["revision"], utcnow())
    with container.repository.sessions.begin() as db:
        notification = db.scalar(select(Notification).where(Notification.occurrence_id == occurrence["occurrence_id"]))
        notification.visible_at = utcnow() - timedelta(seconds=1)
        notification_id = notification.id
    # Recheck even when the notification was claimed while the owner was paid.
    assert container.notifications.claim_notifications() == [notification_id]
    publish(container, owner, tier)
    container.notifications.deliver_notification(notification_id)
    with container.repository.sessions.begin() as db:
        notification = db.get(Notification, notification_id)
        outbox = db.get(NotificationOutbox, notification_id)
        assert notification.state == ("suppressed" if tier == "FREE" else "pending")
        assert outbox.delivered is (tier == "FREE")
        if tier == "UNKNOWN":
            assert outbox.lease_until is not None
            outbox.lease_until = utcnow() - timedelta(seconds=1)
    publish(container, owner, "PAID")
    if tier == "UNKNOWN":
        assert container.notifications.claim_notifications() == [notification_id]
        container.notifications.deliver_notification(notification_id)
        with container.repository.sessions() as db:
            assert db.get(Notification, notification_id).state == "delivered"
    else:
        assert container.notifications.claim_notifications() == []


def test_work_status_notification_remains_settleable_after_downgrade(work):
    container, owner = work
    publish(container, owner, "PAID")
    automation, _ = make_automation(container, owner)
    container.automations.accept_occurrence(automation["id"], automation["revision"], utcnow())
    with container.repository.sessions.begin() as db:
        notification = db.scalar(select(Notification))
        assert notification.kind == "automation_started"
        notification.visible_at = utcnow() - timedelta(seconds=1)
        notification_id = notification.id
    publish(container, owner, "FREE")
    assert container.notifications.claim_notifications() == [notification_id]
    container.notifications.deliver_notification(notification_id)
    with container.repository.sessions() as db:
        assert db.get(Notification, notification_id).state == "delivered"


def test_action_transport_is_not_contacted_when_queued_owner_downgrades(work):
    from action_samples import enable_actions, approved
    container, owner = work
    publish(container, owner, "PAID")
    transport = enable_actions(container)
    action = approved(container.actions.repo, owner)
    publish(container, owner, "FREE")
    asyncio.run(container.actions.execute(action["id"]))
    assert transport.requests == [] and transport.sent == []
    current = container.actions.repo.get(owner, action["id"])
    assert current["state"] == "cancelled" and current["error_code"] == "paid_access_required"


def test_action_unknown_admission_recovers_and_uncertain_provider_result_never_resends(work):
    from action_samples import enable_actions, approved
    container, owner = work
    publish(container, owner, "PAID")
    transport = enable_actions(container)
    action = approved(container.actions.repo, owner, capability="calendar")
    publish(container, owner, "UNKNOWN")
    assert_denied("entitlement_unavailable", lambda: asyncio.run(container.actions.execute(action["id"])))
    assert transport.requests == []
    assert container.actions.repo.get(owner, action["id"])["state"] == "queued"
    publish(container, owner, "PAID")
    transport.lose_reply = True
    # Delay the provider's read-only confirmation until after the downgrade.
    # The production executor already attempts immediate reconciliation.
    from services.coworker.google_actions import EVENTS_URL
    allow_confirmation = False
    def delayed_confirmation(request):
        if request.method == "GET" and str(request.url).startswith(EVENTS_URL + "/") and not allow_confirmation:
            return httpx.Response(503, json={"error": "temporarily unavailable"})
        return transport.transport(request)
    container.actions.providers["google"].transport = httpx.MockTransport(delayed_confirmation)
    asyncio.run(container.actions.execute(action["id"]))
    assert container.actions.repo.get(owner, action["id"])["state"] == "outcome_unknown"
    publish(container, owner, "FREE")
    allow_confirmation = True
    asyncio.run(container.actions.reconcile_owned(owner, action["id"]))
    assert container.actions.repo.get(owner, action["id"])["state"] == "succeeded"
    assert len(transport.events) == 1


def test_connector_transport_is_not_contacted_after_downgrade(work):
    from test_connector_reads import enable_reads, connect_read, create_grant
    container, owner = work
    publish(container, owner, "PAID")
    transport = enable_reads(container)
    connection = connect_read(container, owner)
    grant = create_grant(container, owner, connection)
    transport.requests.clear()
    publish(container, owner, "FREE")
    assert_denied("paid_access_required", lambda: asyncio.run(container.connector_reads.sync(owner, grant["id"])))
    assert_denied("paid_access_required", lambda: asyncio.run(container.connector_reads.subscribe(owner, grant["id"])))
    assert transport.requests == []


def test_dispatched_code_output_survives_downgrade_without_authorizing_approval_or_execution(work):
    from pydantic import ValidationError
    from test_sandbox_control_plane import enable_sandbox
    from services.coworker.agent_planning_model import DeepSeekAgentPlanner
    from services.coworker.code_proposal_schemas import CodeProposalEnvelope, CodeProposalHumanDecision
    from services.coworker.model_code_producer import ModelCodeProposalService
    from services.coworker.models import AgentCheckpoint
    container, owner = work
    enable_sandbox(container)
    settings = replace(container.settings, agent_sandbox_tool_enabled=True,
                       model_code_proposals_enabled=True, code_proposal_dispatch_enabled=True)
    settings.validate()
    container.settings = container.agent.settings = container.repository.settings = container.sandbox.settings = settings
    publish(container, owner, "PAID")
    run = make_agent(container, owner)
    calls = []
    def transport(request):
        calls.append(request)
        publish(container, owner, "FREE")
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"source": "print('retained output')\n"})}}],
            "usage": {"total_tokens": 35},
        })
    service = ModelCodeProposalService(container, DeepSeekAgentPlanner(settings, httpx.MockTransport(transport)))
    result, created = asyncio.run(service.generate(owner, run["id"], "code-settlement-key"))
    assert created and result["proposal"]["source"] == "print('retained output')\n"
    assert result["state"] == "unreviewed" and not result["code_executed"]
    replay, created = asyncio.run(service.generate(owner, run["id"], "code-settlement-key"))
    assert not created and replay["id"] == result["id"] and len(calls) == 1
    approval = CodeProposalHumanDecision(
        decision="approve", review_sha256=result["review_sha256"],
        expires_at=utcnow() + timedelta(minutes=1),
    )
    assert_denied("paid_access_required", lambda: container.agent.decide_code_proposal(owner, run["id"], result["id"], approval))
    envelope = CodeProposalEnvelope.model_validate(result["proposal"])
    # A valid call number alone cannot authorize another request or a client field.
    assert_denied("planner_admission_missing", lambda: container.agent.prepare_code_proposal(
        owner, run["id"], envelope, "other-result-key", admitted_planner_call=1,
    ))
    with pytest.raises(ValidationError):
        CodeProposalEnvelope.model_validate(result["proposal"] | {"admitted_planner_call": 1})
    with container.repository.sessions() as db:
        receipt = db.scalar(select(AgentCheckpoint).where(AgentCheckpoint.run_id == run["id"], AgentCheckpoint.kind == "planner_work_admitted"))
        assert receipt.evidence["purpose"] == "code_proposal"
        assert receipt.evidence["entitlement_tier"] == "PAID"
        assert db.scalar(select(func.count()).select_from(ProviderLease)) == 0
        assert db.get(AgentRun, run["id"]).planner_actual_tokens == 35
    # A later reviewed approval cannot be used for new execution after another downgrade.
    publish(container, owner, "PAID")
    container.agent.decide_code_proposal(owner, run["id"], result["id"], approval)
    publish(container, owner, "FREE")
    assert_denied("paid_access_required", lambda: container.sandbox.dispatch_reviewed_proposal(
        owner, run["id"], result["id"], result["review_sha256"],
    ))
    with container.repository.sessions() as db:
        assert db.scalar(select(func.count()).select_from(SandboxExecution)) == 0


def test_dispatched_planner_memory_output_is_retained_but_cannot_be_accepted_or_executed(work):
    from test_context_memory import enable_pa04
    from services.coworker.agent_planning_model import DeepSeekAgentPlanner
    from services.coworker.agent_runtime import AgentRuntime
    from services.coworker.agent_schemas import AgentMemoryProposal
    from services.coworker.models import AgentDecision, MemoryFact, MemoryProposal
    container, owner = work
    enable_pa04(container)
    publish(container, owner, "PAID")
    run, _ = container.agent.create(owner, AgentRunCreate(goal="Create a concise weekly update."), "memory-settlement-run")
    payload = {
        "decision": "next_step", "tool": "email.draft", "objective": "Draft a concise weekly update.",
        "memory_proposal": {"namespace": "preferences", "key": "update_style", "value": "Use concise updates.",
                            "language": "en", "source_ids": ["goal"]},
    }
    calls = []
    def transport(request):
        calls.append(request)
        publish(container, owner, "FREE")
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}],
            "usage": {"total_tokens": 24},
        })
    runtime = AgentRuntime(container, None, planner=DeepSeekAgentPlanner(container.settings, httpx.MockTransport(transport)))
    result = asyncio.run(runtime.decide_v3(run["id"], activity_key="memory-settlement-activity"))
    assert result == {"decision": "next_step", "ordinal": 1}
    assert asyncio.run(runtime.decide_v3(run["id"], activity_key="memory-settlement-activity")) == result
    assert len(calls) == 1
    with container.repository.sessions() as db:
        proposal = db.scalar(select(MemoryProposal).where(MemoryProposal.run_id == run["id"]))
        proposal_id = proposal.id
        assert proposal.state == "proposed" and proposal.value == "Use concise updates."
        decision = db.scalar(select(AgentDecision).where(AgentDecision.run_id == run["id"]))
        assert decision.payload["memory_proposal"] == payload["memory_proposal"]
        assert db.scalar(select(func.count()).select_from(MemoryFact)) == 0
        assert db.get(AgentRun, run["id"]).planner_actual_tokens == 24
    assert_denied("paid_access_required", lambda: container.memory.accept_proposal(owner, proposal_id))
    assert_denied("paid_access_required", lambda: container.agent.begin_invocation(run["id"], 1))
    _context, sources = container.context.planner_context(owner, run["id"])
    changed = AgentMemoryProposal.model_validate(payload["memory_proposal"] | {"key": "forged", "value": "Different output"})
    assert_denied("planner_result_mismatch", lambda: container.memory.propose_from_agent(
        owner, run["id"], changed, sources, admitted_planner_call=1,
    ))
    assert_denied("planner_admission_missing", lambda: container.memory.propose_from_agent(
        owner, run["id"], changed, sources, admitted_planner_call=2,
    ))
