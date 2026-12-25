import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("temporalio")

from scripts import staging_live_probe as probe


def test_status_helpers_do_not_expose_secret_values():
    assert probe.passed("ok") == {"status": "passed", "evidence": "ok"}
    assert probe.partial("needs manual check")["status"] == "partial"
    assert probe.failed("boom")["status"] == "failed"


def test_storage_probe_requires_cleanup(monkeypatch):
    calls = []

    class Store:
        def __init__(self, _settings):
            pass

        def put(self, key, data, content_type):
            calls.append(("put", content_type))

        def get(self, key, max_bytes):
            calls.append(("get", max_bytes))
            return b"shuddho-staging-probe"

        def delete(self, key):
            calls.append(("delete", None))
            raise RuntimeError("provider body must not leak")

    monkeypatch.setattr(probe, "S3ObjectStore", Store)
    result = probe.probe_storage(SimpleNamespace())
    assert result["status"] == "failed"
    assert result["evidence"] == "private object storage cleanup failed: RuntimeError"
    assert [item[0] for item in calls] == ["put", "get", "delete"]


def test_collect_marks_connectivity_only_checks_partial(monkeypatch):
    async def identity(_settings):
        return probe.partial("identity connectivity")

    def database(_settings):
        return probe.passed("database tls and migrations")

    def storage(_settings):
        return probe.partial("storage connectivity")

    async def temporal(_settings):
        return probe.partial("temporal connectivity")

    monkeypatch.setattr(probe, "probe_identity", identity)
    monkeypatch.setattr(probe, "probe_database", database)
    monkeypatch.setattr(probe, "probe_storage", storage)
    monkeypatch.setattr(probe, "probe_temporal", temporal)

    result = asyncio.run(probe.collect(SimpleNamespace(), live_model=False, cases=Path("unused")))
    assert result["identity"]["status"] == "partial"
    assert result["database"]["status"] == "passed"
    assert result["storage"]["status"] == "partial"
    assert result["temporal"]["status"] == "partial"
    assert "model" not in result


def test_live_model_probe_requires_full_eval_pass(monkeypatch):
    settings = SimpleNamespace(deepseek_api_key="secret")

    def cases(_path):
        return [{"id": "x"}]

    async def eval_live(_cases):
        return {"pass_rate": 0.5, "passed": 1, "cases": 2}

    monkeypatch.setattr(probe, "load_cases", cases)
    monkeypatch.setattr(probe, "evaluate_live", eval_live)
    result = asyncio.run(probe.probe_model(settings, Path("cases.jsonl")))
    assert result["status"] == "failed"
    assert "pass_rate=0.5" in result["evidence"]


def test_temporal_probe_requires_workflow_and_activity_pollers(monkeypatch):
    settings = SimpleNamespace(
        temporal_address="example:7233",
        temporal_namespace="staging",
        temporal_api_key="secret",
        temporal_tls=True,
        task_queue="shuddho-documents-v1",
    )

    class WorkflowService:
        def __init__(self, counts):
            self.counts = iter(counts)

        async def describe_task_queue(self, _request, timeout=None):
            assert timeout is not None
            return SimpleNamespace(pollers=[object()] * next(self.counts))

    class FakeClient:
        def __init__(self, counts):
            self.workflow_service = WorkflowService(counts)

    async def connect(*_args, **_kwargs):
        return FakeClient([1, 0])

    monkeypatch.setattr(probe.Client, "connect", connect)
    result = asyncio.run(probe.probe_temporal(settings))
    assert result["status"] == "failed"
    assert "activity" in result["evidence"]
    assert "workflow_pollers=1" in result["evidence"]
    assert "activity_pollers=0" in result["evidence"]


def test_temporal_probe_records_live_worker_pollers_as_partial(monkeypatch):
    settings = SimpleNamespace(
        temporal_address="example:7233",
        temporal_namespace="staging",
        temporal_api_key="secret",
        temporal_tls=True,
        task_queue="shuddho-documents-v1",
    )

    class WorkflowService:
        def __init__(self):
            self.counts = iter([2, 3])

        async def describe_task_queue(self, request, timeout=None):
            assert request.namespace == "staging"
            assert request.task_queue.name == "shuddho-documents-v1"
            assert timeout is not None
            return SimpleNamespace(pollers=[object()] * next(self.counts))

    class FakeClient:
        workflow_service = WorkflowService()

    async def connect(*_args, **_kwargs):
        return FakeClient()

    monkeypatch.setattr(probe.Client, "connect", connect)
    result = asyncio.run(probe.probe_temporal(settings))
    assert result["status"] == "partial"
    assert "workflow_pollers=2" in result["evidence"]
    assert "activity_pollers=3" in result["evidence"]
    assert "restart/replay" in result["evidence"]


def test_storage_privacy_requires_anonymous_read_and_list_denial(monkeypatch):
    from botocore.exceptions import ClientError

    settings = SimpleNamespace(
        storage_bucket="shuddho-coworker-staging",
        storage_endpoint="https://storage.example.test/storage/v1/s3",
        storage_region="us-west-1",
    )

    class Client:
        def get_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "GetObject",
            )

        def list_objects_v2(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "ListObjectsV2",
            )

    monkeypatch.setattr(probe, "anonymous_s3_client", lambda _settings: Client())

    result = probe.probe_storage_privacy(settings, "staging-probes/probe.txt")
    assert result["status"] == "passed"
    assert "anonymous object read" in result["evidence"]
    assert "bucket listing" in result["evidence"]


def test_storage_privacy_fails_if_anonymous_object_read_succeeds(monkeypatch):
    settings = SimpleNamespace(
        storage_bucket="shuddho-coworker-staging",
        storage_endpoint="https://storage.example.test/storage/v1/s3",
        storage_region="us-west-1",
    )

    class Body:
        def close(self):
            pass

    class Client:
        def get_object(self, **_kwargs):
            return {"Body": Body()}

        def list_objects_v2(self, **_kwargs):
            raise AssertionError("listing should not be reached after public object read")

    monkeypatch.setattr(probe, "anonymous_s3_client", lambda _settings: Client())

    result = probe.probe_storage_privacy(settings, "staging-probes/probe.txt")
    assert result["status"] == "failed"
    assert "publicly accessible" in result["evidence"]
    assert "object read" in result["evidence"]


def test_storage_privacy_fails_if_anonymous_bucket_listing_succeeds(monkeypatch):
    from botocore.exceptions import ClientError

    settings = SimpleNamespace(
        storage_bucket="shuddho-coworker-staging",
        storage_endpoint="https://storage.example.test/storage/v1/s3",
        storage_region="us-west-1",
    )

    class Client:
        def get_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "GetObject",
            )

        def list_objects_v2(self, **_kwargs):
            return {"Contents": []}

    monkeypatch.setattr(probe, "anonymous_s3_client", lambda _settings: Client())

    result = probe.probe_storage_privacy(settings, "staging-probes/probe.txt")
    assert result["status"] == "failed"
    assert "publicly accessible" in result["evidence"]
    assert "bucket listing" in result["evidence"]


def test_storage_cleanup_failure_overrides_privacy_probe_failure(monkeypatch):
    calls = []

    class Store:
        def __init__(self, _settings):
            pass

        def put(self, key, data, content_type):
            calls.append(("put", key, content_type))

        def get(self, key, max_bytes):
            calls.append(("get", key, max_bytes))
            return b"shuddho-staging-probe"

        def delete(self, key):
            calls.append(("delete", key))
            raise RuntimeError("cleanup failed")

    monkeypatch.setattr(probe, "S3ObjectStore", Store)
    monkeypatch.setattr(
        probe,
        "probe_storage_privacy",
        lambda _settings, _key: probe.failed("privacy probe failed first"),
    )

    result = probe.probe_storage(SimpleNamespace())
    assert result == {
        "status": "failed",
        "evidence": "private object storage cleanup failed: RuntimeError",
    }
    assert [item[0] for item in calls] == ["put", "get", "delete"]


@pytest.mark.parametrize("revision,tls,read_only,role,bound,expected", [
    ("0070_pin_worker_guard_search_path", True, "on", "shuddho_staging_runtime", False, "failed"),
    ("unrecognized", True, "on", "shuddho_staging_runtime", False, "failed"),
    (["0073_worker_runtime_identity", probe.EXPECTED_SCHEMA_REVISION], True, "on", "shuddho_staging_runtime", True, "failed"),
    ("0073_worker_runtime_identity", True, "on", "shuddho_staging_runtime", True, "failed"),
    (probe.EXPECTED_SCHEMA_REVISION, 1, "on", "shuddho_staging_runtime", False, "failed"),
    (probe.EXPECTED_SCHEMA_REVISION, False, "on", "shuddho_staging_runtime", False, "failed"),
    (probe.EXPECTED_SCHEMA_REVISION, True, "off", "shuddho_staging_runtime", True, "failed"),
    (probe.EXPECTED_SCHEMA_REVISION, True, "on", "wrong_role", True, "failed"),
    (probe.EXPECTED_SCHEMA_REVISION, True, "on", "shuddho_staging_runtime", True, "passed"),
])
def test_database_probe_requires_exact_source_head_and_typed_tls(monkeypatch, revision, tls, read_only, role, bound, expected):
    calls = []
    class Result:
        def __init__(self, value):
            self.value = value
        def scalar_one(self):
            return self.value
        def scalars(self):
            return self
        def all(self):
            return self.value if isinstance(self.value, list) else [self.value]
    class Engine:
        def connect(self):
            return self
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return None
        def execute(self, statement):
            sql = str(statement).lower()
            calls.append(sql)
            if sql.startswith("set transaction"):
                return Result(None)
            if "transaction_read_only" in sql:
                return Result(read_only)
            if "current_schema()" in sql:
                return Result("shuddho_coworker")
            if "pg_stat_ssl" in sql:
                return Result(tls)
            if "cw_alembic_version" in sql:
                return Result(revision)
            if "current_user" in sql:
                return Result(role)
            if "current_database" in sql:
                return Result("postgres")
            return Result(1)
        def dispose(self):
            calls.append("disposed")
    engine = Engine()
    monkeypatch.setattr(probe, "session_factory", lambda _: SimpleNamespace(kw={"bind": engine}))
    result = probe.probe_database(SimpleNamespace(database_url="synthetic"), require_staging_role=bound)
    assert result["status"] == expected
    if expected == "passed":
        assert calls[0] == "set transaction isolation level repeatable read, read only"
        assert any("shuddho_coworker.cw_alembic_version" in sql for sql in calls)
    assert calls[-1] == "disposed"


def _reviewed_database_rollout(tmp_path):
    import json
    from test_cohort_release_gate import rollout
    from scripts.staging_release_freeze import RUNTIME_CAPABILITY_KEYS
    candidate = rollout(users=5)
    for key in RUNTIME_CAPABILITY_KEYS:
        candidate["capabilities"].setdefault(key, False)
    path = tmp_path / "rollout.json"
    path.write_text(json.dumps(candidate, indent=4))
    return path


@pytest.mark.parametrize("bad", [None, "guard", "environment", "raw", "effective", "revision"])
def test_database_release_requires_reviewed_target_before_sql(monkeypatch, tmp_path, bad):
    import hashlib
    from scripts.staging_prerequisite_preflight import STAGING_DB_HOST, STAGING_DB_USER
    url = (f"postgresql://{STAGING_DB_USER}:synthetic@{STAGING_DB_HOST}:5432/postgres"
           "?sslmode=verify-full&sslrootcert=infra/supabase-root-2021.pem")
    monkeypatch.setenv("SHUDDHO_STAGING_ALLOW_DATABASE_PROBE", "false" if bad == "guard" else "true")
    monkeypatch.setenv("SHUDDHO_COWORKER_DATABASE_URL", "invalid" if bad == "raw" else url)
    config = SimpleNamespace(environment="production" if bad == "environment" else "staging",
                             database_url="invalid" if bad == "effective" else url,
                             source_revision="short" if bad == "revision" else "a" * 40)
    monkeypatch.setattr(probe, "session_factory", lambda *_: pytest.fail("input checks cannot connect"))
    path = _reviewed_database_rollout(tmp_path)
    if bad is not None:
        with pytest.raises((probe.StagingReleaseEvidenceError, probe.PreflightFailure)):
            probe.database_release_inputs(config, path)
    else:
        context = probe.database_release_inputs(config, path)
        assert context["rollout_manifest_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert context["source_revision"] == "a" * 40


@pytest.mark.parametrize("status", ["passed", "failed"])
def test_database_only_cli_preserves_base_and_never_calls_other_probes(monkeypatch, tmp_path, status):
    import stat
    import json
    import sys
    from datetime import datetime, timezone
    base, out = tmp_path / "previous.json", tmp_path / "new.json"
    base.write_text('{"identity":{"status":"partial"}}')
    config = SimpleNamespace()
    context = {"release_id": "rukh-pilot", "source_revision": "a" * 40,
               "rollout_manifest_sha256": "b" * 64,
               "exercise_started_at": datetime.now(timezone.utc).isoformat()}
    monkeypatch.setattr(probe.Settings, "from_env", lambda: pytest.fail("unrelated provider configuration must not be read"))
    monkeypatch.setattr(probe, "database_only_settings", lambda: config)
    monkeypatch.setattr(probe, "database_release_inputs", lambda *_: context)
    monkeypatch.setattr(probe, "collect", lambda *a, **k: pytest.fail("non-database probes must not run"))
    def read_only(_config, *, require_staging_role):
        assert require_staging_role is True
        return {"status": status, "evidence": "synthetic fixture"}
    monkeypatch.setattr(probe, "probe_database", read_only)
    monkeypatch.setattr(sys, "argv", ["probe", "--database-only", "--rollout", str(tmp_path / "reviewed.json"),
        "--base-evidence", str(base), "--output", str(out)])
    if status == "failed":
        with pytest.raises(SystemExit):
            probe.main()
    else:
        probe.main()
    value = json.loads(out.read_text())
    assert value["database"]["status"] == status
    assert value["database"]["source_revision"] == context["source_revision"]
    assert value["database"]["rollout_manifest_sha256"] == context["rollout_manifest_sha256"]
    assert value["identity"]["status"] == "partial"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert base.read_text() == '{"identity":{"status":"partial"}}'
    assert bool(value["database"].get("staging_runtime_role_verified")) == (status == "passed")
    monkeypatch.setattr(probe, "probe_database", lambda *_a, **_k: pytest.fail("must not query over old receipt"))
    original = out.read_bytes()
    with pytest.raises(SystemExit):
        probe.main()
    assert out.read_bytes() == original


def test_database_only_settings_do_not_require_or_expose_unrelated_secrets(monkeypatch):
    from scripts.staging_prerequisite_preflight import STAGING_DB_HOST, STAGING_DB_USER
    monkeypatch.setenv("SHUDDHO_COWORKER_ENV", "staging")
    monkeypatch.setenv("SHUDDHO_SOURCE_REVISION", "a" * 40)
    monkeypatch.setenv("SHUDDHO_COWORKER_DATABASE_URL",
        f"postgresql://{STAGING_DB_USER}:synthetic-password@{STAGING_DB_HOST}:5432/postgres"
        "?sslmode=verify-full&sslrootcert=infra/supabase-root-2021.pem")
    for key in ("SHUDDHO_AUTH_ISSUER", "DEEPSEEK_API_KEY", "SHUDDHO_COWORKER_BUCKET", "SHUDDHO_TEMPORAL_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    actual = probe.database_only_settings()
    assert actual.environment == "staging" and actual.source_revision == "a" * 40
    assert actual.database_url.startswith("postgresql+psycopg://")
    assert "synthetic-password" not in repr(actual)
