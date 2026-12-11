"""Admission regressions for explicitly reviewed recurring briefing revisions.

These are controlled database admissions, not observations of a natural
Temporal schedule or proof of generated content.
"""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from services.coworker.models import AgentRun, AutomationRevision, ExternalAction
from services.coworker.time import utcnow
from test_automations import (
    _enable_briefings,
    automation_client,
    automation_container,
    briefing_automation_payload,
    create_project_document_goal,
)


def test_weekly_briefing_rebinds_only_explicitly_reviewed_goal_revision(
    automation_client, automation_container, monkeypatch,
):
    client, headers = automation_client
    auth = headers()
    _enable_briefings(automation_container)
    goal, _, _, _ = create_project_document_goal(
        client, auth, automation_container, key="weekly-brief-rebind-goal",
    )
    goal_url = f'/api/v1/goals/{goal["id"]}'
    spanish = client.patch(goal_url, headers=auth, json={
        "expected_revision": goal["revision"],
        "objective": "প্রতি বৃহস্পতিবার সকাল ৯টায়, ঢাকা সময়, আমার প্রজেক্টের সারাংশ স্প্যানিশে বানাও। টিমকে পাঠানোর আগে আমাকে দেখাও।",
    })
    assert spanish.status_code == 200, spanish.text
    goal = spanish.json()
    body = briefing_automation_payload(goal)
    body.update(
        output_language="es",
        schedule={"kind": "weekly", "hour": 9, "minute": 0, "weekdays": ["thu"]},
        expires_at=(utcnow() + timedelta(days=30)).isoformat(),
    )
    created = client.post("/api/v1/automations", headers=auth | {
        "Idempotency-Key": "weekly-brief-rebind-automation",
    }, json=body)
    assert created.status_code == 201, created.text
    automation = created.json()
    aid = automation["id"]
    url = f"/api/v1/automations/{aid}"

    # Explicitly simulate two distinct Thursday 09:00 Dhaka admissions.
    local = utcnow().astimezone(ZoneInfo("Asia/Dhaka"))
    due = (local + timedelta(days=(3 - local.weekday()) % 7)).replace(
        hour=9, minute=0, second=0, microsecond=0,
    ).astimezone(timezone.utc)
    assert due.hour == 3 and due.weekday() == 3
    with monkeypatch.context() as patch:
        patch.setattr("services.coworker.automation_repository.utcnow", lambda: due)
        first = automation_container.automations.accept_occurrence(aid, 1, due)
        replay = automation_container.automations.accept_occurrence(aid, 1, due)
    assert first["state"] == "accepted", first
    assert replay["replayed"] and replay["run_id"] == first["run_id"]
    with automation_container.repository.sessions.begin() as db:
        run = db.get(AgentRun, first["run_id"])
        assert run.goal_revision == goal["revision"]
        assert run.output_language == "es" and run.action_ids == []
        # Only an admission test: represent a finished predecessor to avoid
        # overlap suppression. No artifact or completion claim is made.
        run.state = "completed"

    arabic = client.patch(goal_url, headers=auth, json={
        "expected_revision": goal["revision"],
        "objective": "প্রতি বৃহস্পতিবার সকাল ৯টায়, ঢাকা সময়, আমার প্রজেক্টের সারাংশ আরবিতে বানাও। টিমকে পাঠানোর আগে আমাকে দেখাও।",
    })
    assert arabic.status_code == 200, arabic.text
    revised = arabic.json()

    stale = client.patch(url, headers=auth, json={
        "expected_revision": 1, "goal_revision": goal["revision"], "output_language": "ar",
    })
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "goal_revision_conflict"
    assert client.patch(url, headers=headers("bob"), json={
        "expected_revision": 1, "goal_revision": revised["revision"], "output_language": "ar",
    }).status_code == 404
    assert client.patch(url, headers=auth, json={
        "expected_revision": 1, "goal_revision": None,
    }).status_code == 422

    rebound = client.patch(url, headers=auth, json={
        "expected_revision": 1, "goal_revision": revised["revision"], "output_language": "ar",
    })
    assert rebound.status_code == 200, rebound.text
    current = rebound.json()
    assert current["id"] == aid and current["revision"] == 2
    assert current["goal_revision"] == revised["revision"]
    assert current["output_language"] == "ar" and current["schedule"] == automation["schedule"]

    second_due = due + timedelta(days=7)
    with monkeypatch.context() as patch:
        patch.setattr("services.coworker.automation_repository.utcnow", lambda: second_due)
        stale_tick = automation_container.automations.accept_occurrence(aid, 1, second_due)
        second = automation_container.automations.accept_occurrence(aid, 2, second_due)
        retry = automation_container.automations.accept_occurrence(aid, 2, second_due)
    assert stale_tick["reason"] == "stale_revision" and stale_tick["run_id"] is None
    assert second["state"] == "accepted", second
    assert retry["replayed"] and retry["run_id"] == second["run_id"]

    with automation_container.repository.sessions() as db:
        runs = db.scalars(select(AgentRun).where(AgentRun.goal_id == goal["id"])).all()
        assert len(runs) == 2
        assert {r.goal_revision: r.output_language for r in runs} == {
            goal["revision"]: "es", revised["revision"]: "ar",
        }
        assert all(r.action_ids == [] for r in runs)
        assert db.scalars(select(ExternalAction)).all() == []
        revisions = db.scalars(select(AutomationRevision).where(
            AutomationRevision.automation_id == aid,
        ).order_by(AutomationRevision.revision)).all()
        assert [(r.snapshot["goal_revision"], r.snapshot["output_language"]) for r in revisions] == [
            (goal["revision"], "es"), (revised["revision"], "ar"),
        ]
