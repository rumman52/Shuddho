from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from scripts.staging_prerequisite_preflight import (
    EXPECTED_S3_ENDPOINT, PreflightFailure, _validate_https_endpoint,
)

from scripts.staging_release_evidence import (
    StagingReleaseEvidenceError, _read_rollout_manifest, passed as release_passed,
    require_revision, write_private_json,
)

TERMINAL = {"completed", "failed", "cancelled", "needs_input"}


class ExerciseFailure(RuntimeError):
    pass


def passed(evidence: str, **details) -> dict:
    return {"status": "passed", "evidence": evidence, **details}


def require_https_base(value: str) -> str:
    """Reject non-public or non-origin destinations before using two bearer tokens.

    This is a conservative syntax check, not proof of DNS ownership or TLS
    certificate identity. Live operator approval must still bind the endpoint
    to the intended staging service.
    """
    message = "SHUDDHO_STAGING_API_BASE_URL must be a clean public HTTPS origin."
    # urlparse removes some control characters (including CR/LF/TAB), so
    # validate the unmodified operator input before any URL parsing.
    if (
        not isinstance(value, str)
        or value != value.strip()
        or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise ExerciseFailure(message)

    # Keep the existing documented single trailing slash convenience, but
    # reject paths (including //), an empty query/fragment, and user-info.
    origin = value[:-1] if value.endswith("/") else value
    try:
        _validate_https_endpoint(origin, "SHUDDHO_STAGING_API_BASE_URL")
        parsed = urlparse(origin)
    except (PreflightFailure, ValueError):
        raise ExerciseFailure(message) from None

    if origin != f"https://{parsed.netloc}":
        raise ExerciseFailure(message)
    return origin


def env_secret(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise ExerciseFailure(f"{name} is required.")
    return value


def auth(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def verified_staging_owner(
    token: str, *, origin: str, minimum_validity_seconds: int = 300,
) -> str:
    """Bind a synthetic managed owner before recovery/restore can mutate data.

    This local JWT claim check prevents accidental off-project bearer
    transmission. It is NOT signature verification: the pinned hosted API
    must verify the JWT signature and claims before returning /me.
    """
    from scripts.staging_day2_execution import (
        Day2Failure, EXPECTED_STAGING_API_ORIGIN, _managed_identity_claims,
    )
    from scripts.staging_prerequisite_preflight import (
        EXPECTED_AUTH_AUDIENCE, EXPECTED_AUTH_ISSUER,
    )

    try:
        checked_origin = require_https_base(origin)
    except ExerciseFailure:
        raise ExerciseFailure("Staging owner API origin is not an approved HTTPS origin.") from None
    if checked_origin != EXPECTED_STAGING_API_ORIGIN:
        raise ExerciseFailure("Staging owner API origin does not match the reviewed Render service.")

    # Verify locally before making ANY credentialed network request.
    try:
        _, derived_account = _managed_identity_claims(
            token,
            expected_issuer=EXPECTED_AUTH_ISSUER,
            expected_audience=EXPECTED_AUTH_AUDIENCE,
            minimum_validity_seconds=minimum_validity_seconds,
        )
    except Day2Failure:
        raise ExerciseFailure("Staging synthetic owner JWT claims are invalid.") from None

    try:
        response = httpx.get(
            checked_origin + "/api/v1/me",
            headers=auth(token),
            timeout=20,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise ExerciseFailure("Approved staging owner /me request failed.") from None
    if response.status_code != 200:
        raise ExerciseFailure(
            f"Approved staging owner /me returned HTTP {response.status_code}."
        )
    try:
        identity = response.json()
    except ValueError:
        raise ExerciseFailure("Approved staging owner /me returned invalid JSON.") from None
    if (
        not isinstance(identity, dict)
        or identity.get("account_id") != derived_account
        or not isinstance(identity.get("workspace_id"), str)
        or not identity["workspace_id"].strip()
    ):
        raise ExerciseFailure(
            "Staging owner JWT subject did not bind to the authenticated API account and workspace."
        )
    return derived_account


def expect(response: httpx.Response, status: int, label: str) -> httpx.Response:
    if response.status_code != status:
        raise ExerciseFailure(f"{label} returned HTTP {response.status_code}; expected {status}.")
    return response


def json_object(response: httpx.Response, label: str) -> dict:
    try:
        value = response.json()
    except ValueError:
        raise ExerciseFailure(f"{label} did not return JSON.") from None
    if not isinstance(value, dict):
        raise ExerciseFailure(f"{label} returned an unexpected JSON shape.")
    return value


REMAINING_OWNER_RESOURCE_KEYS = {
    "agent_run_id",
    "notification_id",
    "action_id",
    "artifact_id",
    "connector_read_grant_id",
    "connector_snapshot_id",
}


def owned_resource_manifest(path: Path, *, strict: bool = False) -> dict[str, str]:
    try:
        value = _read_rollout_manifest(path)[0] if strict else json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, StagingReleaseEvidenceError) as error:
        raise ExerciseFailure(
            f"Could not read owned-resource manifest: {type(error).__name__}."
        ) from None
    if not isinstance(value, dict):
        raise ExerciseFailure("Owned-resource manifest must contain a JSON object.")
    keys = set(value)
    missing = sorted(REMAINING_OWNER_RESOURCE_KEYS - keys)
    unexpected = sorted(keys - REMAINING_OWNER_RESOURCE_KEYS)
    if missing or unexpected:
        details = []
        if missing:
            details.append("missing=" + ",".join(missing))
        if unexpected:
            details.append("unexpected=" + ",".join(unexpected))
        raise ExerciseFailure(
            "Owned-resource manifest must contain only the required non-secret resource IDs ("
            + "; ".join(details)
            + ")."
        )
    result = {}
    for key in sorted(REMAINING_OWNER_RESOURCE_KEYS):
        raw = value.get(key)
        if not isinstance(raw, str) or not raw.strip():
            raise ExerciseFailure(f"{key} must be a non-empty UUID string.")
        try:
            parsed = uuid.UUID(raw.strip())
        except ValueError:
            raise ExerciseFailure(f"{key} must be a valid UUID.") from None
        result[key] = str(parsed)
    return result


def owner_isolation(client: httpx.Client, token_a: str, token_b: str, *,
                    expected_owner_ids: tuple[str, str] | None = None) -> dict:
    from scripts.staging_day2_execution import Day2Failure, _document_catalog_ids

    owner, foreign = auth(token_a), auth(token_b)
    if expected_owner_ids is None:
        me_a = json_object(expect(client.get("/api/v1/me", headers=owner), 200, "account A /me"), "account A /me")
        me_b = json_object(expect(client.get("/api/v1/me", headers=foreign), 200, "account B /me"), "account B /me")
    else:
        me_a = read_bound_json(client, "/api/v1/me", token_a, "account A identity")
        me_b = read_bound_json(client, "/api/v1/me", token_b, "account B identity")
        if (me_a.get("account_id"), me_b.get("account_id")) != expected_owner_ids:
            raise ExerciseFailure("Authenticated account does not match the expected synthetic owner.")
    for field, label in (("account_id", "owned accounts"), ("workspace_id", "workspaces")):
        a, b = me_a.get(field), me_b.get(field)
        if any(not isinstance(value, str) or not value.strip() for value in (a, b)) or a == b:
            raise ExerciseFailure(f"The two staging tokens did not resolve to distinct {label}.")

    marker = uuid.uuid4().hex
    body = ("shuddho-owner-isolation-" + marker).encode()
    digest = hashlib.sha256(body).hexdigest()
    upload = json_object(expect(client.post(
        "/api/v1/documents",
        headers=owner,
        json={"filename": "staging-owner-probe.txt", "byte_size": len(body), "sha256": digest},
    ), 201, "create owned upload"), "create owned upload")
    document_id = str(upload.get("id") or "")
    if not document_id:
        raise ExerciseFailure("Upload creation did not return a document id.")
    document_path = f"/api/v1/documents/{document_id}"
    content_path = document_path + "/content"
    try:
        expect(client.put(content_path, headers=foreign, content=body), 404, "cross-account upload write")
        expect(client.put(content_path, headers=owner, content=body), 200, "owned upload write")
        expect(client.get(content_path, headers=foreign), 404, "cross-account document read")
        owned = expect(client.get(content_path, headers=owner), 200, "owned document read")
        if owned.content != body:
            raise ExerciseFailure("Account A's private document did not match the uploaded bytes.")
        if document_id not in _document_catalog_ids(client, owner, "account A documents"):
            raise ExerciseFailure("The account A document catalog omitted its own document.")
        if document_id in _document_catalog_ids(client, foreign, "account B documents"):
            raise ExerciseFailure("Account B could enumerate account A's document.")
        expect(client.delete(document_path, headers=foreign), 404, "cross-account document delete")
    except (Day2Failure, ExerciseFailure, httpx.HTTPError) as error:
        try:
            expect(client.delete(document_path, headers=owner), 202, "owned document cleanup")
        except (ExerciseFailure, httpx.HTTPError):
            raise ExerciseFailure(f"{error} Owned document cleanup also failed.") from None
        raise ExerciseFailure(str(error)) from None
    expect(client.delete(document_path, headers=owner), 202, "owned document cleanup")

    idempotency_key = "staging-isolation-" + marker
    task = json_object(expect(client.post(
        "/api/v1/tasks",
        headers=auth(token_a) | {"Idempotency-Key": idempotency_key},
        json={
            "skill_id": "report_email",
            "instruction": "Create a short staging validation report.",
            "notes": "Synthetic staging probe only. No user data.",
            "document_ids": [],
            "output_language": "en",
        },
    ), 202, "create staging task"), "create staging task")
    task_id = str(task.get("id") or "")
    if not task_id:
        raise ExerciseFailure("Task creation did not return a task id.")
    task_path = f"/api/v1/tasks/{task_id}"
    def cleanup_task() -> None:
        cancelled = expect(client.post(task_path + "/cancel", headers=auth(token_a)), 200, "owned task cleanup")
        if expected_owner_ids is not None:
            result = json_object(cancelled, "owned task cancellation")
            deadline = time.monotonic() + 30
            while result.get("id") == task_id and result.get("state") == "cancelling" and time.monotonic() < deadline:
                time.sleep(0.5)
                result = read_bound_json(client, task_path, token_a, "owned task cancellation readback")
            if result.get("id") != task_id or result.get("state") != "cancelled":
                raise ExerciseFailure("Owned task cleanup did not verify the exact task reached cancelled.")

    try:
        expect(client.get(task_path, headers=auth(token_b)), 404, "cross-account task read")
        expect(client.get(task_path + "/events", headers=auth(token_b)), 404, "cross-account task events")
        expect(client.post(task_path + "/cancel", headers=auth(token_b)), 404, "cross-account task cancel")
    except (ExerciseFailure, httpx.HTTPError) as error:
        # A failed negative control still owns a synthetic task. Attempt
        # the already-authorized cleanup without converting failure into GO.
        try:
            cleanup_task()
        except (ExerciseFailure, httpx.HTTPError):
            raise ExerciseFailure("Cross-owner task check failed; owned task cleanup also failed.") from None
        raise error
    cleanup_task()

    return passed(
        "two distinct managed identities passed workspace, exact document-byte, task, "
        "event, cancel and cleanup owner-isolation checks",
        document_sha256=digest,
        document_bytes=len(body),
    )



def personal_agent_owner_isolation(
    client: httpx.Client,
    token_a: str,
    token_b: str,
) -> dict:
    """Exercise PA-10 owner boundaries without invoking a model or provider write."""
    marker = uuid.uuid4().hex
    alice = auth(token_a)
    bob = auth(token_b)

    goal_response = expect(
        client.post(
            "/api/v1/goals",
            headers=alice | {"Idempotency-Key": "staging-owner-goal-" + marker},
            json={
                "objective": "Validate PA-10 owner isolation with synthetic staging data.",
                "success_criteria": ["Keep every created resource owner scoped."],
                "constraints": ["Do not perform external actions."],
                "deadline_at": None,
                "timezone": "UTC",
                "state": "active",
                "milestones": [],
                "budget": {"max_runs": 1, "max_planner_tokens": 1000},
                "authorized_resources": [],
                "next_review_at": None,
            },
        ),
        201,
        "create owner-isolation goal",
    )
    goal = json_object(goal_response, "create owner-isolation goal")
    goal_id = str(goal.get("id") or "")
    goal_revision = int(goal.get("revision") or 0)
    if not goal_id or goal_revision < 1:
        raise ExerciseFailure("Owner-isolation goal did not return a usable id/revision.")

    expect(
        client.get(f"/api/v1/goals/{goal_id}", headers=bob),
        404,
        "cross-account goal read",
    )
    expect(
        client.patch(
            f"/api/v1/goals/{goal_id}",
            headers=bob,
            json={"expected_revision": goal_revision, "objective": "cross-owner write"},
        ),
        404,
        "cross-account goal edit",
    )

    memory_response = expect(
        client.post(
            "/api/v1/memory",
            headers=alice,
            json={
                "namespace": "preferences",
                "key": "staging.owner_isolation." + marker,
                "value": "Synthetic staging owner-isolation fact.",
                "language": "en",
            },
        ),
        201,
        "create owner-isolation memory",
    )
    memory = json_object(memory_response, "create owner-isolation memory")
    memory_id = str(memory.get("id") or "")
    if not memory_id:
        raise ExerciseFailure("Owner-isolation memory did not return an id.")

    bob_memory = json_object(
        expect(client.get("/api/v1/memory", headers=bob), 200, "account B memory"),
        "account B memory",
    )
    if any(str(item.get("id")) == memory_id for item in bob_memory.get("facts", [])):
        raise ExerciseFailure("Account B could enumerate account A's memory.")
    expect(
        client.put(
            f"/api/v1/memory/{memory_id}",
            headers=bob,
            json={"value": "cross-owner write", "language": "en"},
        ),
        404,
        "cross-account memory edit",
    )
    expect(
        client.delete(f"/api/v1/memory/{memory_id}", headers=bob),
        404,
        "cross-account memory delete",
    )

    automation_response = expect(
        client.post(
            "/api/v1/automations",
            headers=alice | {"Idempotency-Key": "staging-owner-automation-" + marker},
            json={
                "goal_id": goal_id,
                "goal_revision": goal_revision,
                "timezone": "UTC",
                "schedule": {
                    "kind": "daily",
                    "hour": 23,
                    "minute": 59,
                    "weekdays": [],
                },
                "output_language": "en",
                "overlap_policy": "skip",
                "catchup_window_seconds": 60,
                "quiet_hours": None,
                "expires_at": None,
            },
        ),
        201,
        "create owner-isolation automation",
    )
    automation = json_object(
        automation_response,
        "create owner-isolation automation",
    )
    automation_id = str(automation.get("id") or "")
    automation_revision = int(automation.get("revision") or 0)
    if not automation_id or automation_revision < 1:
        raise ExerciseFailure(
            "Owner-isolation automation did not return a usable id/revision."
        )

    expect(
        client.get(f"/api/v1/automations/{automation_id}", headers=bob),
        404,
        "cross-account automation read",
    )
    expect(
        client.get(
            f"/api/v1/automations/{automation_id}/history",
            headers=bob,
        ),
        404,
        "cross-account automation history",
    )
    expect(
        client.patch(
            f"/api/v1/automations/{automation_id}",
            headers=bob,
            json={
                "expected_revision": automation_revision,
                "catchup_window_seconds": 120,
            },
        ),
        404,
        "cross-account automation edit",
    )
    expect(
        client.post(
            f"/api/v1/automations/{automation_id}/cancel",
            headers=bob,
            json={"expected_revision": automation_revision},
        ),
        404,
        "cross-account automation cancel",
    )

    automations_b = json_object(
        expect(
            client.get("/api/v1/automations", headers=bob),
            200,
            "account B automations",
        ),
        "account B automations",
    )
    if any(
        str(item.get("id")) == automation_id
        for item in automations_b.get("automations", [])
    ):
        raise ExerciseFailure("Account B could enumerate account A's automation.")

    cancelled_automation = json_object(
        expect(
            client.post(
                f"/api/v1/automations/{automation_id}/cancel",
                headers=alice,
                json={"expected_revision": automation_revision},
            ),
            200,
            "owned automation cleanup",
        ),
        "owned automation cleanup",
    )
    if cancelled_automation.get("state") != "cancelled":
        raise ExerciseFailure("Owned automation cleanup did not cancel the automation.")

    deleted_memory = json_object(
        expect(
            client.delete(f"/api/v1/memory/{memory_id}", headers=alice),
            200,
            "owned memory cleanup",
        ),
        "owned memory cleanup",
    )
    if deleted_memory.get("deleted") is not True:
        raise ExerciseFailure("Owned memory cleanup did not confirm deletion.")

    cancelled_goal = json_object(
        expect(
            client.post(
                f"/api/v1/goals/{goal_id}/cancel",
                headers=alice,
                json={"expected_revision": goal_revision},
            ),
            200,
            "owned goal cleanup",
        ),
        "owned goal cleanup",
    )
    if cancelled_goal.get("state") != "cancelled":
        raise ExerciseFailure("Owned goal cleanup did not cancel the goal.")

    return passed(
        "two distinct managed identities passed PA-10 goal, automation, history, "
        "memory enumeration/write/delete and owner-cleanup isolation checks; no "
        "Agent run, model call, provider read or provider write was created"
    )

def remaining_owner_isolation(
    client: httpx.Client,
    token_a: str,
    token_b: str,
    resources: dict[str, str],
) -> dict:
    """Verify already-created PA-10 resources remain invisible and immutable cross-owner."""
    alice = auth(token_a)
    bob = auth(token_b)

    run_id = resources["agent_run_id"]
    run = json_object(
        expect(
            client.get(f"/api/v1/agent-runs/{run_id}", headers=alice),
            200,
            "owned Agent run",
        ),
        "owned Agent run",
    )
    if str(run.get("id") or "") != run_id:
        raise ExerciseFailure("Owned Agent run response did not match the requested id.")
    bob_runs = json_object(
        expect(client.get("/api/v1/agent-runs", headers=bob), 200, "account B Agent runs"),
        "account B Agent runs",
    )
    if any(str(item.get("id")) == run_id for item in bob_runs.get("runs", [])):
        raise ExerciseFailure("Account B could enumerate account A's Agent run.")
    expect(
        client.get(f"/api/v1/agent-runs/{run_id}", headers=bob),
        404,
        "cross-account Agent run read",
    )
    expect(
        client.get(f"/api/v1/agent-runs/{run_id}/events", headers=bob),
        404,
        "cross-account Agent run events",
    )
    expect(
        client.post(f"/api/v1/agent-runs/{run_id}/cancel", headers=bob),
        404,
        "cross-account Agent run cancel",
    )

    notification_id = resources["notification_id"]
    alice_notifications = json_object(
        expect(client.get("/api/v1/notifications", headers=alice), 200, "account A notifications"),
        "account A notifications",
    )
    if alice_notifications.get("enabled") is not True:
        raise ExerciseFailure("Notifications are not enabled for the owned-resource exercise.")
    if not any(
        str(item.get("id")) == notification_id
        for item in alice_notifications.get("notifications", [])
    ):
        raise ExerciseFailure("Account A notification was not present in its owned inbox.")
    bob_notifications = json_object(
        expect(client.get("/api/v1/notifications", headers=bob), 200, "account B notifications"),
        "account B notifications",
    )
    if any(
        str(item.get("id")) == notification_id
        for item in bob_notifications.get("notifications", [])
    ):
        raise ExerciseFailure("Account B could enumerate account A's notification.")
    expect(
        client.post(f"/api/v1/notifications/{notification_id}/read", headers=bob),
        404,
        "cross-account notification read receipt",
    )

    action_id = resources["action_id"]
    action = json_object(
        expect(client.get(f"/api/v1/actions/{action_id}", headers=alice), 200, "owned action"),
        "owned action",
    )
    if str(action.get("id") or "") != action_id:
        raise ExerciseFailure("Owned action response did not match the requested id.")
    preview_hash = action.get("preview_hash")
    if not isinstance(preview_hash, str) or not preview_hash:
        raise ExerciseFailure("Owned action does not expose an immutable preview_hash.")
    before_action_state = action.get("state")
    bob_actions = json_object(
        expect(client.get("/api/v1/actions", headers=bob), 200, "account B actions"),
        "account B actions",
    )
    if any(str(item.get("id")) == action_id for item in bob_actions.get("actions", [])):
        raise ExerciseFailure("Account B could enumerate account A's action.")
    expect(
        client.get(f"/api/v1/actions/{action_id}", headers=bob),
        404,
        "cross-account action read",
    )
    expect(
        client.post(
            f"/api/v1/actions/{action_id}/approve",
            headers=bob,
            json={"preview_hash": preview_hash},
        ),
        404,
        "cross-account action approval",
    )
    expect(
        client.post(f"/api/v1/actions/{action_id}/cancel", headers=bob),
        404,
        "cross-account action cancel",
    )
    after_action = json_object(
        expect(
            client.get(f"/api/v1/actions/{action_id}", headers=alice),
            200,
            "owned action after denied cross-owner attempts",
        ),
        "owned action after denied cross-owner attempts",
    )
    if (
        after_action.get("state") != before_action_state
        or after_action.get("preview_hash") != preview_hash
    ):
        raise ExerciseFailure(
            "Denied cross-owner action attempts changed the owned action."
        )

    artifact_id = resources["artifact_id"]
    alice_artifacts = json_object(
        expect(client.get("/api/v1/artifacts", headers=alice), 200, "account A artifacts"),
        "account A artifacts",
    )
    if not any(
        str(item.get("id")) == artifact_id
        for item in alice_artifacts.get("artifacts", [])
    ):
        raise ExerciseFailure("Account A artifact was not present in its owned catalog.")
    bob_artifacts = json_object(
        expect(client.get("/api/v1/artifacts", headers=bob), 200, "account B artifacts"),
        "account B artifacts",
    )
    if any(
        str(item.get("id")) == artifact_id
        for item in bob_artifacts.get("artifacts", [])
    ):
        raise ExerciseFailure("Account B could enumerate account A's artifact.")
    expect(
        client.get(f"/api/v1/artifacts/{artifact_id}/download", headers=bob),
        404,
        "cross-account artifact download",
    )
    expect(
        client.get(f"/api/v1/artifacts/{artifact_id}/content", headers=bob),
        404,
        "cross-account artifact content",
    )
    json_object(
        expect(
            client.get(f"/api/v1/artifacts/{artifact_id}/download", headers=alice),
            200,
            "owned artifact download authorization",
        ),
        "owned artifact download authorization",
    )

    grant_id = resources["connector_read_grant_id"]
    snapshot_id = resources["connector_snapshot_id"]
    alice_grants = json_object(
        expect(
            client.get("/api/v1/connector-read-grants", headers=alice),
            200,
            "account A connector read grants",
        ),
        "account A connector read grants",
    )
    if alice_grants.get("enabled") is not True:
        raise ExerciseFailure("Connector reads are not enabled for the owned-resource exercise.")
    if not any(
        str(item.get("id")) == grant_id
        for item in alice_grants.get("grants", [])
    ):
        raise ExerciseFailure("Account A connector read grant was not present.")
    bob_grants = json_object(
        expect(
            client.get("/api/v1/connector-read-grants", headers=bob),
            200,
            "account B connector read grants",
        ),
        "account B connector read grants",
    )
    if any(str(item.get("id")) == grant_id for item in bob_grants.get("grants", [])):
        raise ExerciseFailure("Account B could enumerate account A's connector read grant.")
    snapshots = json_object(
        expect(
            client.get(
                f"/api/v1/connector-read-grants/{grant_id}/snapshots",
                headers=alice,
            ),
            200,
            "owned connector snapshots",
        ),
        "owned connector snapshots",
    )
    if not any(
        str(item.get("id")) == snapshot_id
        for item in snapshots.get("snapshots", [])
    ):
        raise ExerciseFailure(
            "Account A connector snapshot was not present for the selected grant."
        )
    expect(
        client.get(
            f"/api/v1/connector-read-grants/{grant_id}/snapshots",
            headers=bob,
        ),
        404,
        "cross-account connector snapshots",
    )
    expect(
        client.get(
            f"/api/v1/connector-read-grants/{grant_id}/subscription",
            headers=bob,
        ),
        404,
        "cross-account connector subscription",
    )

    return passed(
        "two distinct managed identities passed remaining PA-10 owner isolation for "
        "Agent run/events/cancel, notification inbox/read receipt, action read/approval/"
        "cancel immutability, artifact catalog/download/content, and provider-derived "
        "connector grant/snapshot state using only pre-existing User A resources"
    )


def artifact_authorization(
    client: httpx.Client,
    token_a: str,
    token_b: str,
    timeout_seconds: int,
    signed_url_expiry_wait_seconds: int = 65,
) -> dict:
    from scripts.staging_day2_execution import (
        Day2Failure, _artifact_catalog, _artifact_entry, _verify_artifact_access,
    )

    marker = uuid.uuid4().hex
    task = json_object(expect(client.post(
        "/api/v1/tasks",
        headers=auth(token_a) | {"Idempotency-Key": "staging-artifact-" + marker},
        json={
            "skill_id": "report_email",
            "instruction": "Create a short staging artifact validation report.",
            "notes": "Synthetic staging artifact probe only. No user data.",
            "document_ids": [],
            "output_language": "en",
        },
    ), 202, "create artifact validation task"), "create artifact validation task")
    task_id = str(task.get("id") or "")
    if not task_id:
        raise ExerciseFailure("Artifact validation task did not return an id.")
    deadline = time.monotonic() + timeout_seconds
    result = task
    while time.monotonic() < deadline:
        result = json_object(expect(client.get(f"/api/v1/tasks/{task_id}", headers=auth(token_a)), 200, "artifact task status"), "artifact task status")
        if result.get("state") in TERMINAL:
            break
        time.sleep(2)
    else:
        client.post(f"/api/v1/tasks/{task_id}/cancel", headers=auth(token_a))
        raise ExerciseFailure("Artifact validation task did not reach a terminal state before timeout.")

    if result.get("state") not in {"completed", "needs_input"}:
        raise ExerciseFailure(f"Artifact validation task ended in state {result.get('state')!r}.")
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts or not isinstance(artifacts[0], dict):
        raise ExerciseFailure("Artifact validation task produced no downloadable artifact.")
    artifact_id = str(artifacts[0].get("id") or "")
    if not artifact_id:
        raise ExerciseFailure("Artifact metadata did not include an id.")

    guessed_id = str(uuid.uuid4())
    if guessed_id == artifact_id:
        guessed_id = str(uuid.uuid4())
    for label, token in (("owner guessed artifact", token_a), ("cross-account guessed artifact", token_b)):
        expect(
            client.get(
                f"/api/v1/artifacts/{guessed_id}/download",
                headers=auth(token),
            ),
            404,
            label + " download",
        )
        expect(
            client.get(
                f"/api/v1/artifacts/{guessed_id}/content",
                headers=auth(token),
            ),
            404,
            label + " content",
        )

    owner, foreign = auth(token_a), auth(token_b)
    try:
        metadata = _artifact_entry(artifacts, artifact_id, "owned task artifact")
        catalog = _artifact_catalog(client, owner, "account A artifacts")
        listed = _artifact_entry(catalog, artifact_id, "owned task artifact")
        if any(listed[key] != metadata[key] for key in ("filename", "byte_size", "sha256")):
            raise ExerciseFailure("The owned artifact catalog and task metadata disagree.")
        if any(row["id"] == artifact_id for row in _artifact_catalog(client, foreign, "account B artifacts")):
            raise ExerciseFailure("Account B could enumerate account A's artifact.")
        proof = _verify_artifact_access(
            client, owner, foreign, artifact_id, metadata,
            label="owner A probe",
            trusted_storage_host=urlparse(EXPECTED_S3_ENDPOINT).hostname,
            signed_url_expiry_wait_seconds=signed_url_expiry_wait_seconds,
        )
    except Day2Failure as error:
        raise ExerciseFailure(str(error)) from None

    return passed(
        "owner-scoped S3 artifact authorization passed with guessed-ID denial, "
        "cross-owner list/download/content denial, verified API and signed download bytes, "
        "and expired signed-URL denial",
        task_id=task_id,
        artifact_id=artifact_id,
        **proof,
    )


def merge_evidence(base: dict, updates: dict) -> dict:
    result = dict(base)
    result.update(updates)
    return result


def require_release_exercise_guard(base_url: str) -> None:
    from scripts.staging_day2_execution import EXPECTED_STAGING_API_ORIGIN

    if (base_url != EXPECTED_STAGING_API_ORIGIN
            or os.getenv("SHUDDHO_STAGING_ALLOW_API_EXERCISE", "").lower() != "true"
            or os.getenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "").lower() != "true"
            or os.getenv("SHUDDHO_STAGING_ALLOW_MODEL_EXERCISE", "").lower() != "true"):
        raise ExerciseFailure("Release exercise requires the reviewed staging origin and explicit synthetic/model-exercise guards.")


def read_release_exercise_inputs(rollout_path: Path, revision: str, runtime_digest: str) -> tuple[dict, dict]:
    from scripts.cohort_release_gate import validate_rollout
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS

    rollout, rollout_digest = _read_rollout_manifest(rollout_path)
    if (not isinstance(rollout, dict) or validate_rollout(rollout, max_cohort_users=10)
            or not 5 <= rollout["cohort"]["max_users"] <= 10
            or set(rollout["capabilities"]) != RUNTIME_CAPABILITY_KEYS
            or not isinstance(runtime_digest, str) or re.fullmatch(r"[0-9a-f]{64}", runtime_digest) is None):
        raise ExerciseFailure("Release exercise requires the exact reviewed pilot rollout and runtime digest.")
    return rollout, {
        "release_id": rollout["release_id"],
        "source_revision": require_revision(revision),
        "rollout_manifest_sha256": rollout_digest,
        "exercise_started_at": datetime.now(timezone.utc).isoformat(),
    }


def read_bound_json(client: httpx.Client, route: str, token: str, label: str) -> dict:
    from scripts.staging_release_freeze import StagingReleaseFreezeError, json_object as strict_json

    try:
        with client.stream("GET", route, headers={**auth(token), "Accept-Encoding": "identity"}) as response:
            return strict_json(response, label)
    except (StagingReleaseFreezeError, httpx.HTTPError):
        raise ExerciseFailure(f"{label} could not be verified.") from None


def verify_release_runtime(client: httpx.Client, token: str, rollout: dict, context: dict, digest: str) -> dict:
    from scripts.release_contract import pilot_canonical_only_capabilities_disabled
    from scripts.staging_release_freeze import (
        api_runtime_capabilities_match_rollout, reviewed_skills_manifest_ok,
    )
    from scripts.staging_restored_api_access import (
        RestoredAPIReadbackFailure, _validate_expected_runtime, _verify_v3_runtime,
    )
    from services.coworker.runtime_identity import WORKER_IDENTITY_KEYS

    manifest = read_bound_json(client, "/api/v1/runtime-manifest/v3", token, "Staging runtime")
    expected = {key: manifest.get(key) for key in WORKER_IDENTITY_KEYS}
    expected["runtime_manifest_sha256"] = digest
    try:
        _validate_expected_runtime(expected, context["source_revision"])
        readback = _verify_v3_runtime(manifest, expected)
    except RestoredAPIReadbackFailure:
        raise ExerciseFailure("Staging runtime does not match the reviewed candidate.") from None
    cohort = manifest.get("cohort")
    if (not api_runtime_capabilities_match_rollout(manifest.get("capabilities"), rollout.get("capabilities"))
            or not pilot_canonical_only_capabilities_disabled(manifest.get("canonical_only_capabilities"))
            or not reviewed_skills_manifest_ok(manifest.get("reviewed_skills"))
            or manifest.get("action_providers") != rollout.get("action_providers", [])
            or not isinstance(cohort, dict) or set(cohort) != {"enforced", "configured_members", "max_users"}
            or cohort["enforced"] is not True or type(cohort["max_users"]) is not int
            or type(cohort["configured_members"]) is not int
            or cohort["max_users"] != rollout["cohort"]["max_users"]
            or not 2 <= cohort["configured_members"] <= cohort["max_users"]):
        raise ExerciseFailure("Staging runtime scope does not match the reviewed two-owner cohort rollout.")
    return readback


def qualify_release_exercises(client: httpx.Client, token_a: str, token_b: str,
                              rollout: dict, context: dict, digest: str, *,
                              artifact: bool = False, personal_agent: bool = False,
                              owned_resources: dict | None = None,
                              artifact_timeout: int = 180, expiry_wait: int = 65) -> dict:
    from scripts.staging_day2_execution import Day2Failure, _prevalidate_managed_owners
    from scripts.staging_prerequisite_preflight import EXPECTED_AUTH_AUDIENCE, EXPECTED_AUTH_ISSUER

    try:
        owner_ids = _prevalidate_managed_owners(
            token_a, token_b, expected_issuer=EXPECTED_AUTH_ISSUER,
            expected_audience=EXPECTED_AUTH_AUDIENCE,
            minimum_validity_seconds=300 + (artifact_timeout + expiry_wait if artifact else 0),
        )
    except Day2Failure:
        raise ExerciseFailure("Both synthetic owner tokens must pass managed identity checks before any request.") from None
    before = verify_release_runtime(client, token_a, rollout, context, digest)
    updates = {"identity": owner_isolation(client, token_a, token_b, expected_owner_ids=owner_ids)}
    if personal_agent:
        updates["personal_agent_owner_isolation"] = personal_agent_owner_isolation(client, token_a, token_b)
    if owned_resources is not None:
        updates["remaining_owner_isolation"] = remaining_owner_isolation(client, token_a, token_b, owned_resources)
    if artifact:
        updates["storage"] = artifact_authorization(client, token_a, token_b, artifact_timeout, expiry_wait)
    after = verify_release_runtime(client, token_a, rollout, context, digest)
    if before != after:
        raise ExerciseFailure("Staging runtime changed during the synthetic exercise.")
    # These rows were collected in this invocation. Do not retroactively
    # decorate any supplied base-evidence rows with the current release.
    receipts = {}
    for key, result in updates.items():
        if not isinstance(result, dict) or result.get("status") != "passed":
            raise ExerciseFailure("The fresh staging exercise did not pass every requested check.")
        receipts[key] = {
            **result, **release_passed(result.get("evidence"), context),
            "runtime_manifest_sha256": before["runtime_manifest_sha256"],
            "worker_inventory_sha256": before["worker_inventory_sha256"],
            "managed_synthetic_owner_binding_verified": True,
        }
    return receipts


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the authenticated Shuddho Coworker staging owner-isolation exercise.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-evidence", type=Path)
    parser.add_argument("--rollout", type=Path, help="Reviewed Day 10 rollout; enables exact-release receipts.")
    parser.add_argument("--source-revision", help="Reviewed full candidate source revision.")
    parser.add_argument("--runtime-manifest-sha256", help="Reviewed staging v3 runtime manifest digest.")
    parser.add_argument("--artifact", action="store_true", help="Run one live synthetic Coworker task and validate artifact authorization/download.")
    parser.add_argument("--personal-agent", action="store_true", help="Exercise PA-10 goal, automation, history and memory owner isolation without starting an Agent run.")
    parser.add_argument("--owned-resource-manifest", type=Path, help="Strict non-secret JSON manifest of pre-existing User A Agent run, notification, action, artifact, connector grant and connector snapshot IDs.")
    parser.add_argument("--artifact-timeout", type=int, default=180)
    parser.add_argument("--artifact-signed-url-expiry-wait", type=int, default=65, help="Seconds to wait before requiring the same S3 signed artifact URL to be rejected; values below 61 are raised to 61.")
    args = parser.parse_args()
    supplied = (args.rollout is not None, args.source_revision is not None,
                args.runtime_manifest_sha256 is not None)
    if any(supplied) and not all(supplied):
        parser.error("--rollout, --source-revision and --runtime-manifest-sha256 must be supplied together.")

    base_url = require_https_base(env_secret("SHUDDHO_STAGING_API_BASE_URL"))
    token_a = env_secret("SHUDDHO_STAGING_TOKEN_A")
    token_b = env_secret("SHUDDHO_STAGING_TOKEN_B")
    if token_a == token_b:
        raise SystemExit("The two staging account tokens must be different.")

    if all(supplied):
        try:
            require_release_exercise_guard(base_url)
            rollout, context = read_release_exercise_inputs(
                args.rollout, args.source_revision, args.runtime_manifest_sha256,
            )
            from scripts.staging_pa10_scheduled_profile import (
                ScheduledProfileProbeFailure, require_publishable_evidence_path,
            )
            try:
                require_publishable_evidence_path(args.output)
            except ScheduledProfileProbeFailure as error:
                raise ExerciseFailure(str(error)) from None
            base = {}
            if args.base_evidence is not None:
                base, _ = _read_rollout_manifest(args.base_evidence)
                if not isinstance(base, dict):
                    raise ExerciseFailure("Base staging evidence must be a JSON object.")
            resources = (owned_resource_manifest(args.owned_resource_manifest, strict=True)
                         if args.owned_resource_manifest else None)
            with httpx.Client(base_url=base_url, timeout=20, follow_redirects=False, trust_env=False) as client:
                updates = qualify_release_exercises(
                    client, token_a, token_b, rollout, context, args.runtime_manifest_sha256,
                    artifact=args.artifact, personal_agent=args.personal_agent,
                    owned_resources=resources, artifact_timeout=max(30, args.artifact_timeout),
                    expiry_wait=max(61, args.artifact_signed_url_expiry_wait),
                )
            write_private_json(args.output, merge_evidence(base, updates))
        except (ExerciseFailure, StagingReleaseEvidenceError) as error:
            print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
            raise SystemExit(1) from None
        except httpx.HTTPError:
            print(json.dumps({"status": "failed", "error": "Approved staging HTTP exercise failed."}, indent=2))
            raise SystemExit(1) from None
        print(json.dumps({"written": str(args.output), "checks": {key: row["status"] for key, row in updates.items()}}, indent=2))
        return

    base = {}
    if args.base_evidence:
        value = json.loads(args.base_evidence.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise SystemExit("Base staging evidence must be a JSON object.")
        base = value

    updates = {}
    try:
        with httpx.Client(base_url=base_url, timeout=20, follow_redirects=False) as client:
            updates["identity"] = owner_isolation(client, token_a, token_b)
            if args.personal_agent:
                updates["personal_agent_owner_isolation"] = personal_agent_owner_isolation(
                    client, token_a, token_b
                )
            if args.owned_resource_manifest:
                updates["remaining_owner_isolation"] = remaining_owner_isolation(
                    client,
                    token_a,
                    token_b,
                    owned_resource_manifest(args.owned_resource_manifest),
                )
            if args.artifact:
                updates["storage"] = artifact_authorization(
                    client,
                    token_a,
                    token_b,
                    max(30, args.artifact_timeout),
                    max(61, args.artifact_signed_url_expiry_wait),
                )
    except (httpx.HTTPError, ExerciseFailure) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
        raise SystemExit(1) from None

    result = merge_evidence(base, updates)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"written": str(args.output), "checks": {key: value["status"] for key, value in updates.items()}}, indent=2))


if __name__ == "__main__":
    main()
