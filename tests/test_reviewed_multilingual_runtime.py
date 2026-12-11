"""Regression for language-bound durable reviewed tasks, using actual repositories."""
import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("temporalio")

from sqlalchemy import select

from services.coworker.agent_schemas import AgentRunCreate
from services.coworker.errors import CoworkerError
from services.coworker.models import AgentRun, AgentStep, ToolInvocation
from tests.test_context_memory import container, enable_pa04, owner


def test_reviewed_language_binding_is_authoritative_and_durable(container):
    enable_pa04(container)
    actor = owner(container)
    run, _ = container.agent.create(actor, AgentRunCreate(
        goal="Prepare decisions and an unsent team email", output_language="auto",
    ), "reviewed-language-regression")
    run_id = run["id"]
    with container.repository.sessions.begin() as db:
        db.get(AgentRun, run_id).reviewed_brief = {"brief": {
            "objective": "Prepare decisions and an unsent team email",
            "deliverables": ["Decision brief", "Team email"],
            "output_language": "auto",
            "deliverable_languages": {"Decision brief": "bn", "Team email": "en"},
        }}
    with pytest.raises(CoworkerError) as caught:
        container.agent.append_v3_step(actor, run_id, "document.create", "Decision brief",
                                       output_language="fr")
    assert caught.value.code == "reviewed_language_mismatch"
    first = container.agent.append_v3_step(actor, run_id, "document.create", "Decision brief")
    assert first == 1
    with pytest.raises(CoworkerError) as caught:
        container.agent.append_v3_step(actor, run_id, "meeting.prepare", "Decision brief")
    assert caught.value.code == "reviewed_deliverable_duplicate"
    second = container.agent.append_v3_step(actor, run_id, "email.draft", "Team email")
    assert second == 2
    with container.repository.sessions() as db:
        steps = db.scalars(select(AgentStep).where(AgentStep.run_id == run_id)
                           .order_by(AgentStep.ordinal)).all()
        assert [step.input["reviewed_deliverable"] for step in steps] == ["Decision brief", "Team email"]
        invocations = [db.scalar(select(ToolInvocation).where(ToolInvocation.step_id == step.id))
                       for step in steps]
        assert [item.arguments["output_language"] for item in invocations] == ["bn", "en"]
    assert not container.agent.v3_can_complete(run_id)
