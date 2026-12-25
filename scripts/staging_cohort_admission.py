from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jwt
from sqlalchemy import select

from scripts.staging_api_exercise import ExerciseFailure, env_secret, require_https_base
from scripts.cohort_release_gate import validate_rollout
from scripts.release_contract import pilot_canonical_only_capabilities_disabled
from scripts.staging_day2_execution import EXPECTED_STAGING_API_ORIGIN
from scripts.staging_prerequisite_preflight import (
    EXPECTED_AUTH_AUDIENCE, EXPECTED_AUTH_ISSUER, PreflightFailure,
    _validate_postgresql_url,
)
from scripts.staging_release_evidence import (
    StagingReleaseEvidenceError, _read_rollout_manifest, passed as release_passed,
    require_revision, write_private_json,
)
from scripts.staging_release_freeze import (
    RUNTIME_CAPABILITY_KEYS, StagingReleaseFreezeError, api_runtime_capabilities_match_rollout,
    json_object, reviewed_skills_manifest_ok,
)
from scripts.staging_restored_api_access import (
    RestoredAPIReadbackFailure, _validate_expected_runtime, _verify_v3_runtime,
)
from services.coworker.runtime_identity import WORKER_IDENTITY_KEYS
from services.coworker.auth import Principal
from services.coworker.config import Settings
from services.coworker.database import session_factory
from services.coworker.models import Account


class CohortAdmissionFailure(RuntimeError):
    pass


def passed(evidence: str) -> dict:
    return {"status": "passed", "evidence": evidence}


def token_account_id(token: str, settings: Settings) -> str:
    try:
        claims = jwt.decode(
            token,
            options={
                "verify_signature": False,
                "verify_exp": False,
                "verify_aud": False,
                "verify_iss": False,
            },
        )
    except jwt.PyJWTError:
        raise CohortAdmissionFailure("Could not inspect the staging token subject.") from None
    subject = claims.get("sub")
    issuer = claims.get("iss")
    if not isinstance(subject, str) or not subject:
        raise CohortAdmissionFailure("Staging token has no usable subject.")
    if issuer != settings.auth_issuer:
        raise CohortAdmissionFailure("Staging token issuer does not match SHUDDHO_AUTH_ISSUER.")
    return Principal(settings.auth_issuer, subject, 0).account_id


def require_configuration(settings: Settings, allowed_id: str, denied_id: str) -> None:
    if not settings.cohort_enforced:
        raise CohortAdmissionFailure("SHUDDHO_COWORKER_COHORT_ENFORCED must be true.")
    if not settings.cohort_account_ids:
        raise CohortAdmissionFailure("The configured Coworker cohort is empty.")
    if len(settings.cohort_account_ids) > settings.cohort_max_users:
        raise CohortAdmissionFailure("The configured Coworker cohort exceeds its maximum size.")
    if allowed_id not in settings.cohort_account_ids:
        raise CohortAdmissionFailure("The invited staging account is not in the backend cohort allowlist.")
    if denied_id in settings.cohort_account_ids:
        raise CohortAdmissionFailure("The denied staging account is unexpectedly in the backend cohort allowlist.")


def assert_denied_unprovisioned(settings: Settings, denied_id: str) -> None:
    sessions = session_factory(settings.database_url)
    engine = sessions.kw["bind"]
    try:
        with sessions() as db:
            if db.scalar(select(Account.id).where(Account.id == denied_id)) is not None:
                raise CohortAdmissionFailure(
                    "The denied staging identity already has a Coworker account row. Use a fresh non-member staging identity for this exercise."
                )
    finally:
        engine.dispose()


def merge_evidence(path: Path | None, update: dict) -> dict:
    base = {}
    if path:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise CohortAdmissionFailure("Base staging evidence must be a JSON object.")
        base.update(value)
    base.update(update)
    return base


def require_release_target(settings: Settings, base_url: str) -> None:
    """Reject unapproved credential destinations before connecting to any service."""
    if (os.getenv("SHUDDHO_STAGING_ALLOW_COHORT_ADMISSION", "").lower() != "true"
            or os.getenv("SHUDDHO_STAGING_SYNTHETIC_ACCOUNT", "").lower() != "true"):
        raise CohortAdmissionFailure("Release admission requires explicit staging and synthetic-account guards.")
    if (settings.environment != "staging" or base_url != EXPECTED_STAGING_API_ORIGIN
            or settings.auth_issuer != EXPECTED_AUTH_ISSUER
            or settings.auth_audience != EXPECTED_AUTH_AUDIENCE):
        raise CohortAdmissionFailure("Release admission requires the reviewed staging API and identity project.")
    _validate_postgresql_url(env_secret("SHUDDHO_COWORKER_DATABASE_URL"))


def read_release_inputs(settings: Settings, rollout_path: Path, digest: str) -> tuple[dict, dict]:
    """Read and hash one stable rollout snapshot, not a retrospective receipt."""
    rollout, rollout_hash = _read_rollout_manifest(rollout_path)
    if (not isinstance(rollout, dict) or validate_rollout(rollout, max_cohort_users=10)
            or not 5 <= rollout["cohort"]["max_users"] <= 10
            or set(rollout["capabilities"]) != RUNTIME_CAPABILITY_KEYS
            or settings.cohort_max_users != rollout["cohort"]["max_users"]
            or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        raise CohortAdmissionFailure("Release admission requires a reviewed pilot rollout and exact runtime digest.")
    return rollout, {
        "release_id": rollout["release_id"],
        "source_revision": require_revision(settings.source_revision),
        "rollout_manifest_sha256": rollout_hash,
        "exercise_started_at": datetime.now(timezone.utc).isoformat(),
    }


def read_admission_json(client: httpx.Client, route: str, token: str,
                        status: int, label: str) -> dict:
    try:
        with client.stream("GET", route, headers={
            "Authorization": "Bearer " + token, "Accept-Encoding": "identity",
        }) as response:
            return json_object(response, label, expected_status=status)
    except (StagingReleaseFreezeError, httpx.HTTPError):
        raise CohortAdmissionFailure(label + " could not be verified.") from None


def verify_admission_runtime(client: httpx.Client, token: str, settings: Settings,
                             rollout: dict, context: dict, digest: str) -> dict:
    runtime = read_admission_json(client, "/api/v1/runtime-manifest/v3", token, 200, "Staging runtime")
    expected = {key: runtime.get(key) for key in WORKER_IDENTITY_KEYS}
    expected["runtime_manifest_sha256"] = digest
    try:
        _validate_expected_runtime(expected, context["source_revision"])
        observed = _verify_v3_runtime(runtime, expected)
    except RestoredAPIReadbackFailure:
        raise CohortAdmissionFailure("Staging runtime does not match the reviewed candidate.") from None
    if (not api_runtime_capabilities_match_rollout(runtime.get("capabilities"), rollout.get("capabilities"))
            or not pilot_canonical_only_capabilities_disabled(runtime.get("canonical_only_capabilities"))
            or not reviewed_skills_manifest_ok(runtime.get("reviewed_skills"))
            or runtime.get("action_providers") != rollout.get("action_providers", [])
            or runtime.get("cohort") != {
                "enforced": True, "configured_members": len(settings.cohort_account_ids),
                "max_users": settings.cohort_max_users,
            }):
        raise CohortAdmissionFailure("Staging runtime scope differs from the reviewed cohort rollout.")
    # Explicit types prevent True and 1 (or floats) from comparing equal.
    cohort = runtime["cohort"]
    if (cohort["enforced"] is not True or type(cohort["configured_members"]) is not int
            or type(cohort["max_users"]) is not int):
        raise CohortAdmissionFailure("Staging runtime cohort controls are malformed.")
    return observed


def qualify_release_admission(client: httpx.Client, settings: Settings,
                              allowed_token: str, denied_token: str,
                              allowed_id: str, denied_id: str,
                              rollout: dict, context: dict, digest: str) -> dict:
    """Collect fresh release-bound synthetic evidence; never relabel a legacy pass."""
    before = verify_admission_runtime(client, allowed_token, settings, rollout, context, digest)
    assert_denied_unprovisioned(settings, denied_id)
    invited = read_admission_json(client, "/api/v1/me", allowed_token, 200, "Invited identity")
    if invited.get("account_id") != allowed_id:
        raise CohortAdmissionFailure("Invited identity does not match the approved synthetic account.")
    denied = read_admission_json(client, "/api/v1/me", denied_token, 403, "Nonmember denial")
    if not isinstance(denied.get("error"), dict) or denied["error"].get("code") != "cohort_not_enabled":
        raise CohortAdmissionFailure("Nonmember denial must return cohort_not_enabled.")
    assert_denied_unprovisioned(settings, denied_id)
    after = verify_admission_runtime(client, allowed_token, settings, rollout, context, digest)
    if before != after:
        raise CohortAdmissionFailure("Staging runtime changed during the cohort exercise.")
    return {
        **release_passed("Exact reviewed staging runtime admitted one invited synthetic account "
                         "and rejected one fresh nonmember before provisioning.", context),
        "runtime_manifest_sha256": before["runtime_manifest_sha256"],
        "worker_inventory_sha256": before["worker_inventory_sha256"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate server-enforced Coworker cohort admission with invited and denied staging identities."
    )
    parser.add_argument("--base-evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rollout", type=Path, help="Reviewed Day 10 rollout; enables release-bound evidence.")
    parser.add_argument("--runtime-manifest-sha256", help="Operator-reviewed staging v3 manifest digest.")
    args = parser.parse_args()

    if (args.rollout is None) != (args.runtime_manifest_sha256 is None):
        parser.error("--rollout and --runtime-manifest-sha256 must be supplied together.")
    settings = Settings.from_env()
    base_url = require_https_base(env_secret("SHUDDHO_STAGING_API_BASE_URL"))
    allowed_token = env_secret("SHUDDHO_STAGING_TOKEN_A")
    denied_token = env_secret("SHUDDHO_STAGING_TOKEN_DENIED")
    if allowed_token == denied_token:
        raise SystemExit("Invited and denied staging tokens must be different.")

    try:
        allowed_id = token_account_id(allowed_token, settings)
        denied_id = token_account_id(denied_token, settings)
        if allowed_id == denied_id:
            raise CohortAdmissionFailure("Invited and denied tokens resolve to the same account.")
        require_configuration(settings, allowed_id, denied_id)
        if args.rollout is not None:
            require_release_target(settings, base_url)
            rollout, context = read_release_inputs(settings, args.rollout, args.runtime_manifest_sha256)
            if args.output.exists() or args.output.is_symlink():
                raise CohortAdmissionFailure("Refusing to overwrite existing release evidence.")
            # Do not open arbitrary historical evidence after beginning the exercise.
            base = {}
            if args.base_evidence is not None:
                base, _ = _read_rollout_manifest(args.base_evidence)
                if not isinstance(base, dict):
                    raise CohortAdmissionFailure("Base staging evidence must be a JSON object.")
            with httpx.Client(base_url=base_url, timeout=20, follow_redirects=False, trust_env=False) as client:
                receipt = qualify_release_admission(client, settings, allowed_token, denied_token,
                                                    allowed_id, denied_id, rollout, context,
                                                    args.runtime_manifest_sha256)
            write_private_json(args.output, {**base, "cohort_admission": receipt})
            print(json.dumps({"written": str(args.output), "checks": {"cohort_admission": "passed"},
                              "release_bound": True}, indent=2))
            return

        assert_denied_unprovisioned(settings, denied_id)

        with httpx.Client(base_url=base_url, timeout=20, follow_redirects=False) as client:
            invited = client.get(
                "/api/v1/me",
                headers={"Authorization": "Bearer " + allowed_token},
            )
            if invited.status_code != 200:
                raise CohortAdmissionFailure(
                    f"Invited cohort account returned HTTP {invited.status_code}; expected 200."
                )

            denied = client.get(
                "/api/v1/me",
                headers={"Authorization": "Bearer " + denied_token},
            )
            if denied.status_code != 403:
                raise CohortAdmissionFailure(
                    f"Non-member staging account returned HTTP {denied.status_code}; expected 403."
                )
            try:
                body = denied.json()
            except ValueError:
                raise CohortAdmissionFailure("Denied cohort response did not return JSON.") from None
            if not isinstance(body, dict) or body.get("error", {}).get("code") != "cohort_not_enabled":
                raise CohortAdmissionFailure("Denied cohort response did not return cohort_not_enabled.")

        assert_denied_unprovisioned(settings, denied_id)
        evidence = merge_evidence(
            args.base_evidence,
            {
                "cohort_admission": passed(
                    f"backend allowlist admitted 1 invited staging account, denied 1 fresh non-member before provisioning, configured_members={len(settings.cohort_account_ids)}, max_users={settings.cohort_max_users}"
                )
            },
        )
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "written": str(args.output),
            "checks": {"cohort_admission": "passed"},
            "configured_members": len(settings.cohort_account_ids),
            "max_users": settings.cohort_max_users,
        }, indent=2))
    except (CohortAdmissionFailure, StagingReleaseEvidenceError, PreflightFailure,
            ExerciseFailure, httpx.HTTPError, OSError, ValueError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
