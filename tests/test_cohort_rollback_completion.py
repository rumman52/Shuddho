from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="Install the coworker extra for rollback completion tests")

from scripts import cohort_rollback_completion as rollback
from services.coworker.auth import Principal
from services.coworker.config import Settings
from services.coworker.container import Container
from services.coworker.migrate import upgrade
from services.coworker.models import Outbox, Task
from services.coworker.schemas import TaskCreate


ISSUER = "https://identity.example.test/auth/v1"


def rollout():
    return {
        "release_id": "coworker-cohort-001",
        "rollback": {
            "global_kill_switch": "SHUDDHO_COWORKER_ENABLED=false",
            "agent_kill_switch": "SHUDDHO_AGENT_RUNTIME_ENABLED=false",
            "parallel_kill_switch": "SHUDDHO_AGENT_PARALLEL_EXECUTION_ENABLED=false",
            "research_kill_switch": "SHUDDHO_RESEARCH_SERVICES_ENABLED=false",
            "actions_kill_switch": "SHUDDHO_ACTIONS_ENABLED=false",
        },
    }


def test_global_switch_must_actually_be_disabled(monkeypatch):
    monkeypatch.setenv("SHUDDHO_COWORKER_ENABLED", "false")
    assert rollback.require_switch_state("global", rollout()) == "SHUDDHO_COWORKER_ENABLED=false"
    monkeypatch.setenv("SHUDDHO_COWORKER_ENABLED", "true")
    with pytest.raises(rollback.RollbackCompletionError, match="still enabled"):
        rollback.require_switch_state("global", rollout())


def test_agent_browser_read_rollback_needs_exact_switch_and_disabled_environment(monkeypatch):
    value = rollout()
    value["rollback"]["agent_browser_read_kill_switch"] = (
        "SHUDDHO_AGENT_BROWSER_READ_ENABLED=false"
    )
    monkeypatch.setenv("SHUDDHO_AGENT_BROWSER_READ_ENABLED", "false")
    assert rollback.require_switch_state("agent_browser_read", value) == (
        "SHUDDHO_AGENT_BROWSER_READ_ENABLED=false"
    )
    monkeypatch.setenv("SHUDDHO_AGENT_BROWSER_READ_ENABLED", "true")
    with pytest.raises(rollback.RollbackCompletionError, match="still enabled"):
        rollback.require_switch_state("agent_browser_read", value)
    monkeypatch.setenv("SHUDDHO_AGENT_BROWSER_READ_ENABLED", "false")
    value["rollback"]["agent_browser_read_kill_switch"] = "SHUDDHO_BROWSER_ENABLED=false"
    with pytest.raises(rollback.RollbackCompletionError, match="does not match"):
        rollback.require_switch_state("agent_browser_read", value)


def test_post_status_must_be_fresh_and_healthy():
    deployed = datetime(2026, 9, 22, 7, 0, tzinfo=timezone.utc)
    status = {
        "release_id": "coworker-cohort-001",
        "decision": "CONTINUE_COHORT",
        "generated_at": "2026-09-22T07:05:00+00:00",
        "cohort_members_configured": 5,
        "breaches": [],
    }
    result = rollback.validate_post_status(
        status,
        release_id="coworker-cohort-001",
        deployed_at=deployed,
    )
    assert result["cohort_members_configured"] == 5

    status["generated_at"] = "2026-09-22T06:59:00+00:00"
    with pytest.raises(rollback.RollbackCompletionError, match="predates"):
        rollback.validate_post_status(
            status,
            release_id="coworker-cohort-001",
            deployed_at=deployed,
        )


def test_cohort_counts_require_drain_and_delivered_outbox(tmp_path):
    invited = Principal(ISSUER, "rollback-user", 0)
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'rollback.sqlite3'}",
        auth_issuer=ISSUER,
        environment="development",
        storage_backend="local",
        local_storage_path=tmp_path / "objects",
        cohort_enforced=True,
        cohort_account_ids=frozenset({invited.account_id}),
        cohort_max_users=5,
    )
    upgrade(settings.database_url)
    container = Container.create(settings)
    try:
        container.repository.ensure_account(invited)
        task, _ = container.repository.create_task(
            invited.account_id,
            TaskCreate(
                instruction="Synthetic rollback drain task.",
                notes="Synthetic rollback verification.",
                output_language="en",
            ),
            "rollback-task",
        )
        with pytest.raises(rollback.RollbackCompletionError, match="active_tasks=1"):
            rollback.cohort_counts(settings, "global")

        with container.repository.sessions.begin() as db:
            row = db.get(Task, task["id"])
            row.state = "cancelled"
            row.cancel_requested = True
            outbox = db.get(Outbox, task["id"])
            outbox.delivered = True

        result = rollback.cohort_counts(settings, "global")
        assert all(value == 0 for value in result.values())
    finally:
        container.repository.sessions.kw["bind"].dispose()


@pytest.fixture
def rollback_cohort(tmp_path):
    from services.coworker.agent_schemas import AgentRunCreate

    member = Principal(ISSUER, "rollback-mode-member", 0)
    outsider = Principal(ISSUER, "rollback-mode-outsider", 0)
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'rollback-mode.sqlite3'}",
        auth_issuer=ISSUER, environment="development", storage_backend="local",
        local_storage_path=tmp_path / "objects", cohort_enforced=True,
        cohort_account_ids=frozenset({member.account_id}), cohort_max_users=5,
        agent_runtime_enabled=True,
    )
    upgrade(settings.database_url)
    container = Container.create(settings)
    try:
        for principal in (member, outsider):
            container.repository.ensure_account(principal)
        yield settings, container, member, outsider, AgentRunCreate
    finally:
        container.repository.sessions.kw["bind"].dispose()


@pytest.mark.parametrize("mode", ["runtime_v3", "agent_browser_read", "agent_sandbox_tool"])
def test_agent_specific_rollback_modes_require_agent_work_and_outbox_drain(rollback_cohort, mode):
    from services.coworker.models import AgentRun, AgentOutbox

    settings, container, member, outsider, AgentRunCreate = rollback_cohort
    run, _ = container.agent.create(member.account_id, AgentRunCreate(goal="Synthetic rollback run"), "member-run")
    container.agent.create(outsider.account_id, AgentRunCreate(goal="Unrelated synthetic run"), "outsider-run")
    with pytest.raises(rollback.RollbackCompletionError, match="active_agent_runs=1"):
        rollback.cohort_counts(settings, mode)
    with container.repository.sessions.begin() as db:
        db.get(AgentRun, run["id"]).state = "cancelled"
    with pytest.raises(rollback.RollbackCompletionError, match="undelivered_agent_outbox=1"):
        rollback.cohort_counts(settings, mode)
    with container.repository.sessions.begin() as db:
        db.get(AgentOutbox, run["id"]).delivered = True
    result = rollback.cohort_counts(settings, mode)
    assert result["active_agent_runs"] == 0
    assert result["undelivered_agent_outbox"] == 0


@pytest.mark.parametrize("mode,kind", [
    ("runtime_v3", "browser"), ("runtime_v3", "sandbox"),
    ("agent_browser_read", "browser"), ("agent_sandbox_tool", "sandbox"),
])
def test_agent_rollback_requires_affected_sessions_to_drain(rollback_cohort, mode, kind):
    from datetime import timedelta
    from services.coworker.models import AgentRun, AgentOutbox, BrowserSession, SandboxSession

    settings, container, member, _, AgentRunCreate = rollback_cohort
    run, _ = container.agent.create(member.account_id, AgentRunCreate(goal="Synthetic rollback run"), "drained-run")
    now = datetime.now(timezone.utc)
    with container.repository.sessions.begin() as db:
        agent = db.get(AgentRun, run["id"])
        agent.state = "cancelled"
        db.get(AgentOutbox, run["id"]).delivered = True
        common = dict(id="synthetic-session", owner_id=member.account_id, workspace_id=agent.workspace_id,
                      idempotency_key=f"agent:{run['id']}:1", fingerprint="synthetic", expires_at=now + timedelta(hours=1))
        if kind == "browser":
            db.add(BrowserSession(**common, purpose="research", start_url="https://example.test/",
                                  start_origin="https://example.test", state="prepared"))
        else:
            db.add(SandboxSession(**common, purpose="code_task", runtime="python311", state="prepared"))
    with pytest.raises(rollback.RollbackCompletionError, match=f"active_{kind}_sessions=1"):
        rollback.cohort_counts(settings, mode)
    with container.repository.sessions.begin() as db:
        row = db.get(BrowserSession if kind == "browser" else SandboxSession, "synthetic-session")
        row.state = "cancelled"
    assert rollback.cohort_counts(settings, mode)[f"active_{kind}_sessions"] == 0


def test_personal_transaction_rollback_requires_provider_actions_and_unknowns_to_clear(rollback_cohort):
    from datetime import timedelta
    from services.coworker.models import Connection, ExternalAction

    settings, container, member, outsider, _ = rollback_cohort
    now = datetime.now(timezone.utc)
    with container.repository.sessions.begin() as db:
        for index, principal in enumerate((member, outsider)):
            db.add(Connection(id=f"rollback-conn-{index}", owner_id=principal.account_id, provider="google",
                              capability="email", subject="synthetic", email="fixture@example.test",
                              scopes=[], token_ciphertext="synthetic"))
        db.flush()
        for index, principal in enumerate((member, outsider)):
            db.add(ExternalAction(id=f"synthetic-action-{index}", owner_id=principal.account_id,
                                  connection_id=f"rollback-conn-{index}", idempotency_key="synthetic-roll-back",
                                  fingerprint="synthetic", kind="negotiation_commitment_email", preview={},
                                  preview_hash="synthetic", state="queued", expires_at=now + timedelta(hours=1)))
    with pytest.raises(rollback.RollbackCompletionError, match="active_provider_actions=1"):
        rollback.cohort_counts(settings, "personal_transactions")
    with container.repository.sessions.begin() as db:
        db.get(ExternalAction, "synthetic-action-0").state = "outcome_unknown"
    with pytest.raises(rollback.RollbackCompletionError, match="outcome_unknown_actions=1"):
        rollback.cohort_counts(settings, "personal_transactions")
    with container.repository.sessions.begin() as db:
        db.get(ExternalAction, "synthetic-action-0").state = "cancelled"
    assert rollback.cohort_counts(settings, "personal_transactions")["active_provider_actions"] == 0


def test_unknown_rollback_mode_fails_closed_before_database_access():
    with pytest.raises(rollback.RollbackCompletionError, match="unsupported rollback mode"):
        rollback.cohort_counts(SimpleNamespace(), "unknown")

def test_build_evidence_binds_rollout_and_post_status(monkeypatch, tmp_path):
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(json.dumps(rollout()), encoding="utf-8")
    status_path = tmp_path / "status.json"
    status_path.write_text(json.dumps({
        "schema_version": 1,
        "release_id": "coworker-cohort-001",
        "decision": "CONTINUE_COHORT",
        "generated_at": "2026-09-22T07:05:00+00:00",
        "window_minutes": 15,
        "cohort_members_configured": 5,
        "breaches": [],
        "rollback": None,
    }), encoding="utf-8")
    monkeypatch.setenv("SHUDDHO_COWORKER_ENABLED", "false")
    monkeypatch.setattr(
        rollback,
        "cohort_counts",
        lambda _settings, _mode: {
            "active_tasks": 0,
            "active_agent_runs": 0,
            "active_provider_actions": 0,
            "outcome_unknown_actions": 0,
            "undelivered_task_outbox": 0,
            "undelivered_agent_outbox": 0,
        },
    )
    value = rollback.build_evidence(
        settings=SimpleNamespace(),
        rollout=rollout(),
        rollout_path=rollout_path,
        post_status_path=status_path,
        mode="global",
        deployment_reference="deploy-rollback-123",
        deployed_at="2026-09-22T07:00:00+00:00",
    )
    assert value["status"] == "rollback_completed"
    assert value["applied_switch"] == "SHUDDHO_COWORKER_ENABLED=false"
    assert value["artifact_sha256"]["rollout_manifest"] == rollback.sha256_file(rollout_path)
    assert value["artifact_sha256"]["operator_status"] == rollback.sha256_file(status_path)


def _snapshot_inputs(tmp_path, monkeypatch):
    import hashlib
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    rollout_path = tmp_path / "rollout.json"
    rollout_path.write_text(json.dumps(rollout()))
    status_path = tmp_path / "operator-status.json"
    status_path.write_text(json.dumps({
        "release_id": "coworker-cohort-001", "decision": "CONTINUE_COHORT", "breaches": [],
        "generated_at": (now - timedelta(minutes=1)).isoformat(), "cohort_members_configured": 5,
    }))
    monkeypatch.setenv("SHUDDHO_COWORKER_ENABLED", "false")
    monkeypatch.setattr(rollback, "cohort_counts", lambda *_: {"active_tasks": 0})
    args = dict(settings=SimpleNamespace(), rollout=rollout(), rollout_path=rollout_path,
                post_status_path=status_path, mode="global", deployment_reference="synthetic-rollback",
                deployed_at=(now - timedelta(minutes=2)).isoformat())
    hashes = {"rollout_manifest": hashlib.sha256(rollout_path.read_bytes()).hexdigest(),
              "operator_status": hashlib.sha256(status_path.read_bytes()).hexdigest()}
    return args, hashes


def test_rollback_snapshot_digests_describe_the_bytes_actually_validated(tmp_path, monkeypatch):
    args, hashes = _snapshot_inputs(tmp_path, monkeypatch)
    validate = rollback.validate_post_status

    def validated_then_replaced(*a, **k):
        result = validate(*a, **k)
        args["rollout_path"].write_text('{"release_id":"different"}')
        args["post_status_path"].write_text('{"release_id":"different"}')
        return result

    monkeypatch.setattr(rollback, "validate_post_status", validated_then_replaced)
    result = rollback.build_evidence(**args)
    assert result["artifact_sha256"] == hashes


@pytest.mark.parametrize("variant", ["duplicate-status", "duplicate-rollout", "wrong-rollout", "future-status"])
def test_rollback_evidence_rejects_unbound_or_impossible_snapshot(tmp_path, monkeypatch, variant):
    from datetime import timedelta

    args, _ = _snapshot_inputs(tmp_path, monkeypatch)
    if variant == "duplicate-status":
        p = args["post_status_path"]
        p.write_text('{"release_id":"different",' + p.read_text().lstrip()[1:])
    elif variant == "duplicate-rollout":
        p = args["rollout_path"]
        p.write_text('{"release_id":"different",' + p.read_text().lstrip()[1:])
    elif variant == "wrong-rollout":
        args["rollout_path"].write_text(json.dumps({**rollout(), "release_id": "other"}))
    else:
        p = args["post_status_path"]
        value = json.loads(p.read_text())
        value["generated_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        p.write_text(json.dumps(value))
    with pytest.raises(rollback.RollbackCompletionError):
        rollback.build_evidence(**args)


@pytest.mark.parametrize("variant", ["existing", "input-alias", "new"])
def test_rollback_cli_preserves_original_private_evidence(tmp_path, monkeypatch, variant):
    import stat
    import sys

    args, _ = _snapshot_inputs(tmp_path, monkeypatch)
    output = args["post_status_path"] if variant == "input-alias" else tmp_path / "rollback.json"
    if variant == "existing":
        output.write_text("preserved receipt")
    original = output.read_bytes() if output.exists() else None
    monkeypatch.setattr(rollback.Settings, "from_env", lambda: SimpleNamespace())
    monkeypatch.setattr(rollback, "build_evidence", lambda **_: {
        "status": "rollback_completed", "mode": "global", "deployment_reference": "synthetic",
    })
    monkeypatch.setattr(sys, "argv", ["rollback", "--rollout", str(args["rollout_path"]),
                                     "--post-status", str(args["post_status_path"]),
                                     "--deployment-reference", "synthetic", "--deployed-at", args["deployed_at"],
                                     "--output", str(output)])
    if variant == "new":
        rollback.main()
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
    else:
        with pytest.raises(SystemExit) as exc:
            rollback.main()
        assert exc.value.code == 1
        assert output.read_bytes() == original
