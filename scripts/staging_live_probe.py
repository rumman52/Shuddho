from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import text
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client

from scripts.agent_eval import evaluate_live, load_cases
from scripts.cohort_release_gate import validate_rollout
from scripts.day1_staging_migration_drift import migration_graph, ordered_migrations
from scripts.staging_prerequisite_preflight import (
    PreflightFailure, STAGING_DB_USER, _validate_postgresql_url,
)
from scripts.staging_release_evidence import (
    StagingReleaseEvidenceError, _read_rollout_manifest, passed as release_passed,
    require_revision, write_private_json,
)
from scripts.staging_release_freeze import EXPECTED_SCHEMA_REVISION, RUNTIME_CAPABILITY_KEYS
from services.coworker.config import Settings, _normalize_database_url
from services.coworker.database import session_factory
from services.coworker.storage import S3ObjectStore

PROBE_PREFIX = "staging-probes"


def passed(evidence: str) -> dict:
    return {"status": "passed", "evidence": evidence}


def failed(evidence: str) -> dict:
    return {"status": "failed", "evidence": evidence}


def partial(evidence: str) -> dict:
    return {"status": "partial", "evidence": evidence}


async def probe_identity(settings: Settings) -> dict:
    url = settings.auth_issuer + "/.well-known/jwks.json"
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            body = response.json()
        keys = [
            item for item in body.get("keys", [])
            if item.get("alg") in {"RS256", "ES256"} and item.get("use", "sig") == "sig"
        ]
        if not keys:
            return failed("managed identity JWKS reachable but no supported asymmetric signing key was found")
        return partial(f"managed identity JWKS reachable with {len(keys)} supported asymmetric signing key(s); owner isolation still requires an authenticated staging exercise")
    except Exception as error:
        return failed(f"managed identity JWKS probe failed: {type(error).__name__}")


@dataclass(frozen=True)
class DatabaseProbeSettings:
    database_url: str = field(repr=False)
    environment: str
    source_revision: str | None


def database_only_settings() -> DatabaseProbeSettings:
    """Do not require identity, model, storage or Temporal credentials for this SQL-only check."""
    environment = os.getenv("SHUDDHO_COWORKER_ENV", "production")
    return DatabaseProbeSettings(
        _normalize_database_url(os.getenv("SHUDDHO_COWORKER_DATABASE_URL", ""), environment),
        environment,
        os.getenv("SHUDDHO_SOURCE_REVISION"),
    )


def probe_database(settings: Settings | DatabaseProbeSettings, *, require_staging_role: bool = False) -> dict:
    """Certify only the exact source migration head using a read-only TLS session."""
    engine = None
    try:
        graph = migration_graph()
        head, _ = ordered_migrations(graph)
        if head != EXPECTED_SCHEMA_REVISION:
            return failed("Repository migration head does not match the frozen release schema contract")
        sessions = session_factory(settings.database_url)
        engine = sessions.kw["bind"]
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            connection.execute(text("select 1")).scalar_one()
            read_only = connection.execute(text("select current_setting('transaction_read_only')")).scalar_one()
            schema = connection.execute(text("select current_schema()")).scalar_one()
            tls = connection.execute(text("select ssl from pg_stat_ssl where pid = pg_backend_pid()")).scalar_one()
            if require_staging_role:
                role = connection.execute(text("select current_user")).scalar_one()
                database = connection.execute(text("select current_database()")).scalar_one()
                if role != STAGING_DB_USER.split(".", 1)[0] or database != "postgres":
                    return failed("PostgreSQL session does not use the approved staging runtime role/database")
            versions = connection.execute(
                text("select version_num from shuddho_coworker.cw_alembic_version")
            ).scalars().all()
        if read_only != "on" or schema != "shuddho_coworker" or tls is not True:
            return failed("PostgreSQL reachable but read-only session, schema or TLS evidence is incomplete")
        if versions != [head]:
            observed = versions[0] if len(versions) == 1 and isinstance(versions[0], str) and versions[0] in graph else None
            detail = observed if observed is not None else "missing, multiple or unrecognized revisions"
            return failed(f"PostgreSQL migration drift: observed={detail}; expected={head}")
        return {**passed(f"PostgreSQL reachable over TLS in a read-only session; schema={schema}; migration={head}"),
                "schema_revision": head, "tls_verified": True, "read_only": True}
    except Exception as error:
        return failed(f"PostgreSQL probe failed: {type(error).__name__}")
    finally:
        if engine is not None:
            engine.dispose()


def database_release_inputs(settings: DatabaseProbeSettings, rollout_path: Path) -> dict:
    """Validate the approved staging DB destination and one exact rollout snapshot."""
    if (os.getenv("SHUDDHO_STAGING_ALLOW_DATABASE_PROBE", "").lower() != "true"
            or settings.environment != "staging"):
        raise StagingReleaseEvidenceError("Database-only qualification requires explicit staging authorization.")
    # Both the original operator value and the effective normalized URL must
    # satisfy the existing staging project/runtime-role/TLS contract.
    _validate_postgresql_url(os.getenv("SHUDDHO_COWORKER_DATABASE_URL", ""))
    _validate_postgresql_url(settings.database_url)
    rollout, digest = _read_rollout_manifest(rollout_path)
    if (not isinstance(rollout, dict) or validate_rollout(rollout, max_cohort_users=10)
            or not 5 <= rollout["cohort"]["max_users"] <= 10
            or set(rollout["capabilities"]) != RUNTIME_CAPABILITY_KEYS):
        raise StagingReleaseEvidenceError("Database qualification requires the reviewed exact pilot rollout.")
    return {
        "release_id": rollout["release_id"],
        "source_revision": require_revision(settings.source_revision),
        "rollout_manifest_sha256": digest,
        "exercise_started_at": datetime.now(timezone.utc).isoformat(),
    }


def qualify_database(settings: DatabaseProbeSettings, context: dict) -> dict:
    """Collect fresh SQL evidence only; API/worker deployment linkage is separate."""
    result = probe_database(settings, require_staging_role=True)
    if result.get("status") != "passed":
        # Retain actual failed attempts, never supply a successful receipt.
        return {**result, **context, "verified_at": datetime.now(timezone.utc).isoformat()}
    return {
        **result, **release_passed(result["evidence"], context),
        "staging_runtime_role_verified": True,
    }


def anonymous_s3_client(settings: Settings):
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.storage_endpoint,
        region_name=settings.storage_region,
        config=Config(
            connect_timeout=5,
            read_timeout=20,
            retries={"max_attempts": 1},
            signature_version=UNSIGNED,
        ),
    )


def probe_storage_privacy(settings: Settings, key: str) -> dict:
    from botocore.exceptions import ClientError

    client = anonymous_s3_client(settings)
    checks = (
        (
            "object read",
            lambda: client.get_object(
                Bucket=settings.storage_bucket,
                Key=key,
            ),
        ),
        (
            "bucket listing",
            lambda: client.list_objects_v2(
                Bucket=settings.storage_bucket,
                Prefix=PROBE_PREFIX,
                MaxKeys=1,
            ),
        ),
    )
    for label, operation in checks:
        try:
            response = operation()
        except ClientError as error:
            status = int(
                error.response.get("ResponseMetadata", {}).get(
                    "HTTPStatusCode",
                    0,
                )
                or 0
            )
            if status not in {400, 401, 403, 404}:
                return failed(
                    "anonymous private-storage verification failed with provider "
                    f"HTTP {status or 'unknown'} during {label}"
                )
            continue
        except Exception as error:
            return failed(
                "anonymous private-storage verification failed during "
                f"{label}: {type(error).__name__}"
            )
        body = response.get("Body") if isinstance(response, dict) else None
        close = getattr(body, "close", None)
        if callable(close):
            close()
        return failed(
            "private object storage is publicly accessible because anonymous "
            f"{label} succeeded"
        )
    return passed("anonymous object read and bucket listing were denied")


def probe_storage(settings: Settings) -> dict:
    key = f"{PROBE_PREFIX}/{uuid.uuid4().hex}.txt"
    payload = b"shuddho-staging-probe"
    store = S3ObjectStore(settings)
    result: dict | None = None

    try:
        store.put(key, payload, "text/plain")
        downloaded = store.get(key, 1024)
        if downloaded != payload:
            result = failed(
                "private object storage round trip returned unexpected bytes"
            )
        else:
            privacy = probe_storage_privacy(settings, key)
            result = privacy if privacy["status"] != "passed" else partial(
                "private object storage write/read/delete round trip succeeded and "
                "anonymous object read/bucket listing were denied; owner-scoped signed "
                "download authorization still requires an API staging exercise"
            )
    except Exception as error:
        result = failed(
            f"private object storage probe failed: {type(error).__name__}"
        )

    try:
        store.delete(key)
    except Exception as error:
        return failed(
            f"private object storage cleanup failed: {type(error).__name__}"
        )

    return result or failed("private object storage probe returned no result")


async def temporal_poller_count(client, settings: Settings, queue_type) -> int:
    response = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=settings.temporal_namespace,
            task_queue=TaskQueue(name=settings.task_queue),
            task_queue_type=queue_type,
        ),
        timeout=timedelta(seconds=5),
    )
    return len(response.pollers)


async def probe_temporal(settings: Settings) -> dict:
    try:
        client = await Client.connect(
            settings.temporal_address,
            namespace=settings.temporal_namespace,
            api_key=settings.temporal_api_key or None,
            tls=settings.temporal_tls,
        )
        workflow_pollers = await temporal_poller_count(
            client,
            settings,
            TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
        activity_pollers = await temporal_poller_count(
            client,
            settings,
            TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY,
        )
        missing = [
            label
            for label, count in (
                ("workflow", workflow_pollers),
                ("activity", activity_pollers),
            )
            if count < 1
        ]
        if missing:
            return failed(
                "Temporal task queue is reachable but expected worker polling is absent "
                f"for {', '.join(missing)} tasks on queue={settings.task_queue}; "
                f"workflow_pollers={workflow_pollers}; activity_pollers={activity_pollers}"
            )
        return partial(
            "Temporal namespace reachable over TLS and worker polling observed on "
            f"queue={settings.task_queue}; workflow_pollers={workflow_pollers}; "
            f"activity_pollers={activity_pollers}; worker restart/replay still requires "
            "a staging workflow exercise"
        )
    except Exception as error:
        return failed(f"Temporal probe failed: {type(error).__name__}")


async def probe_model(settings: Settings, cases: Path) -> dict:
    if not settings.deepseek_api_key:
        return failed("live DeepSeek planner evaluation skipped because DEEPSEEK_API_KEY is missing")
    try:
        result = await evaluate_live(load_cases(cases))
        if result["pass_rate"] != 1.0:
            return failed(f"live DeepSeek planner evaluation pass_rate={result['pass_rate']}")
        return passed(f"live DeepSeek planner evaluation passed {result['passed']}/{result['cases']} cases")
    except Exception as error:
        return failed(f"live DeepSeek planner evaluation failed: {type(error).__name__}")


async def collect(settings: Settings, *, live_model: bool, cases: Path) -> dict:
    evidence = {
        "identity": await probe_identity(settings),
        "database": probe_database(settings),
        "storage": probe_storage(settings),
        "temporal": await probe_temporal(settings),
    }
    if live_model:
        evidence["model"] = await probe_model(settings, cases)
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser(description="Run non-destructive Shuddho Coworker staging probes.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live-model", action="store_true")
    parser.add_argument("--database-only", action="store_true",
                        help="Collect only read-only exact-release database evidence.")
    parser.add_argument("--rollout", type=Path,
                        help="Reviewed Day 10 rollout, required for --database-only.")
    parser.add_argument("--cases", type=Path, default=Path("tests/fixtures/agent_eval_cases.jsonl"))
    parser.add_argument("--base-evidence", type=Path, help="Optional existing staging evidence JSON to merge without deleting manual checks.")
    args = parser.parse_args()

    if args.database_only != (args.rollout is not None) or (args.database_only and args.live_model):
        parser.error("--database-only and --rollout must be supplied together, without --live-model.")

    if args.database_only:
        try:
            settings = database_only_settings()
            context = database_release_inputs(settings, args.rollout)
            if args.output.exists() or args.output.is_symlink():
                raise StagingReleaseEvidenceError("Refusing to overwrite existing release evidence.")
            base = {}
            if args.base_evidence is not None:
                base, _ = _read_rollout_manifest(args.base_evidence)
                if not isinstance(base, dict):
                    raise StagingReleaseEvidenceError("Base staging evidence must be a JSON object.")
            receipt = qualify_database(settings, context)
            write_private_json(args.output, {**base, "database": receipt})
        except (StagingReleaseEvidenceError, PreflightFailure) as error:
            print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
            raise SystemExit(1) from None
        print(json.dumps({"written": str(args.output), "checks": {"database": receipt["status"]}}, indent=2))
        if receipt["status"] != "passed":
            raise SystemExit("Release-bound database probe failed.")
        return

    settings = Settings.from_env()
    evidence = {}
    if args.base_evidence:
        value = json.loads(args.base_evidence.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise SystemExit("Base staging evidence must be a JSON object.")
        evidence.update(value)
    live = asyncio.run(collect(settings, live_model=args.live_model, cases=args.cases))
    evidence.update(live)
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"written": str(args.output), "checks": {key: value["status"] for key, value in live.items()}}, indent=2))
    if any(value["status"] == "failed" for value in live.values()):
        raise SystemExit("One or more live staging probes failed.")


if __name__ == "__main__":
    main()
