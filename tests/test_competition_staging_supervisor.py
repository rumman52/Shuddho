"""Process-level tests for the opt-in competition launcher; no providers."""
import importlib.util
import signal
import sys
import tempfile
import threading
import unittest
import pytest
from pathlib import Path


def launcher():
    if importlib.util.find_spec("scripts.competition_staging_supervisor") is None:
        raise AssertionError("Competition staging supervisor is missing")
    from scripts import competition_staging_supervisor
    return competition_staging_supervisor


def env():
    return {
        "SHUDDHO_COMPETITION_COLOCATED_WORKER": "true",
        "RENDER_SERVICE_NAME": "shuddho-api-staging",
        "RENDER_GIT_COMMIT": "a" * 40,
        "PORT": "10000",
        "SHUDDHO_COWORKER_ENV": "staging",
        "SHUDDHO_COWORKER_ENABLED": "true",
        "SHUDDHO_COWORKER_ACTIVE_TASKS": "1",
        "SHUDDHO_COWORKER_ACTIVE_AGENT_RUNS": "1",
        "SHUDDHO_PROVIDER_MAX_CONCURRENT_CALLS": "1",
        "SHUDDHO_PROVIDER_MAX_CONCURRENT_PER_WORKSPACE": "1",
        "SHUDDHO_COWORKER_COHORT_ENFORCED": "true",
        "SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS": "b" * 64,
        "SHUDDHO_LLM_PROVIDER": "deepseek",
        "DEEPSEEK_API_KEY": "fixture-only",
        "DEEPSEEK_MODEL": "deepseek-flash",
        "SHUDDHO_COWORKER_DATABASE_URL": (
            "postgresql://shuddho_staging_runtime.bsmbvjenpvcyfjzwtuax:fixture-only"
            "@aws-0-us-west-1.pooler.supabase.com:5432/postgres?sslmode=verify-full&sslrootcert=infra/supabase-root-2021.pem"
        ),
        "SHUDDHO_AUTH_ISSUER": "https://bsmbvjenpvcyfjzwtuax.supabase.co/auth/v1",
        "SHUDDHO_AUTH_AUDIENCE": "authenticated",
        "SHUDDHO_TEMPORAL_ADDRESS": "fixture.example.com:7233",
        "SHUDDHO_TEMPORAL_NAMESPACE": "fixture-staging",
        "SHUDDHO_TEMPORAL_API_KEY": "fixture-only",
        "SHUDDHO_TEMPORAL_TLS": "true",
        "SHUDDHO_TEMPORAL_TASK_QUEUE": "shuddho-documents-v1",
        "SHUDDHO_COWORKER_STORAGE": "s3",
        "SHUDDHO_COWORKER_BUCKET": "shuddho-coworker-staging",
        "SHUDDHO_COWORKER_S3_ENDPOINT": "https://bsmbvjenpvcyfjzwtuax.storage.supabase.co/storage/v1/s3",
        "AWS_DEFAULT_REGION": "us-west-1",
        "AWS_ACCESS_KEY_ID": "fixture-only",
        "AWS_SECRET_ACCESS_KEY": "fixture-only",
    }


def command(code, *args):
    return [sys.executable, "-c", code, *map(str, args)]


@unittest.skipUnless(sys.platform.startswith("linux"), "Render launcher is Linux-only")
class CompetitionLauncherTests(unittest.TestCase):
    def test_requires_pinned_staging_and_explicit_demo_opt_in(self):
        module = launcher()
        self.assertEqual(module.validate(env()), 10000)
        for name, value in (
            ("SHUDDHO_COMPETITION_COLOCATED_WORKER", ""),
            ("SHUDDHO_COWORKER_ENV", "production"),
            ("RENDER_SERVICE_NAME", "shuddho-api"),
            ("SHUDDHO_AUTH_ISSUER", "https://different.supabase.co/auth/v1"),
            ("SHUDDHO_COWORKER_COHORT_ENFORCED", "false"),
            ("SHUDDHO_COWORKER_ACTIVE_TASKS", "2"),
            ("SHUDDHO_PROVIDER_MAX_CONCURRENT_CALLS", "8"),
            ("DEEPSEEK_API_KEY", ""),
            ("SHUDDHO_TEMPORAL_API_KEY", ""),
            ("AWS_SECRET_ACCESS_KEY", ""),
            ("SHUDDHO_ACTIONS_ENABLED", "true"),
            ("SHUDDHO_FLY_REPOSITORY_EXECUTION_ENABLED", "true"),
            ("RENDER_GIT_COMMIT", "unknown"),
            ("PORT", "0"),
        ):
            with self.subTest(name=name):
                candidate = env()
                candidate[name] = value
                with self.assertRaises(module.LauncherError):
                    module.validate(candidate)

    def test_failed_migration_never_starts_either_process(self):
        module = launcher()
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "started"
            child = command("from pathlib import Path; import sys; Path(sys.argv[1]).touch()", marker)
            result = module.supervise(command("raise SystemExit(4)"), child, child, threading.Event(), grace_seconds=1)
            self.assertNotEqual(result, 0)
            self.assertFalse(marker.exists())

    def test_worker_exit_drains_api_and_fails_service(self):
        module = launcher()
        with tempfile.TemporaryDirectory() as tmp:
            started = Path(tmp) / "api-started"
            stopped = Path(tmp) / "api-stopped"
            api = command(
                "import signal,time,sys; from pathlib import Path;"
                "signal.signal(signal.SIGTERM, lambda *_: (Path(sys.argv[2]).touch(), sys.exit(0)));"
                "Path(sys.argv[1]).touch(); time.sleep(30)",
                started, stopped,
            )
            worker = command(
                "import time,sys; from pathlib import Path;"
                "\nfor _ in range(100):\n if Path(sys.argv[1]).exists(): break\n time.sleep(0.02)\n"
                "raise SystemExit(7)", started
            )
            result = module.supervise(command("pass"), api, worker, threading.Event(), grace_seconds=2)
            self.assertNotEqual(result, 0)
            self.assertTrue(started.exists())
            self.assertTrue(stopped.exists())

    def test_requested_shutdown_drains_both_processes(self):
        module = launcher()
        stop = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            markers = [Path(tmp) / name for name in ("api-ready", "worker-ready", "api-stop", "worker-stop")]
            code = (
                "import signal,time,sys; from pathlib import Path;"
                "signal.signal(signal.SIGTERM, lambda *_: (Path(sys.argv[2]).touch(), sys.exit(0)));"
                "Path(sys.argv[1]).touch(); time.sleep(30)"
            )
            def request_stop():
                import time
                for _ in range(200):
                    if all(p.exists() for p in markers[:2]):
                        break
                    time.sleep(.02)
                stop.set()
            waiter = threading.Thread(target=request_stop, daemon=True)
            waiter.start()
            result = module.supervise(command("pass"), command(code, markers[0], markers[2]),
                                      command(code, markers[1], markers[3]), stop, grace_seconds=2)
            waiter.join(5)
            self.assertEqual(result, 0)
            self.assertTrue(all(p.exists() for p in markers))

if __name__ == "__main__":
    unittest.main()


def dedicated_env():
    return env() | {
        "SHUDDHO_STAGING_DEDICATED_WORKER": "true",
        "SHUDDHO_COMPETITION_COLOCATED_WORKER": "false",
        "SHUDDHO_ACCESS_POLICY_ENABLED": "true",
        "SHUDDHO_CHAT_TIER_ROUTING_ENABLED": "true",
        "SHUDDHO_ENTITLEMENT_SOURCE": "staging-free",
        "SHUDDHO_ENTITLEMENT_SOURCE_VERSION": "v1",
        "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED": "true",
        "SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED": "true",
        "GEMINI_FREE_API_KEY": "fixture-only",
    }


def test_dedicated_api_execs_only_uvicorn_after_hosted_preflight(monkeypatch):
    from unittest.mock import Mock
    for key, value in dedicated_env().items():
        monkeypatch.setenv(key, value)
    module = launcher()
    execute = Mock(side_effect=SystemExit(0))
    monkeypatch.setattr(module.os, "execv", execute)
    monkeypatch.setattr(module, "supervise", Mock(side_effect=AssertionError("embedded consumer")))
    with pytest.raises(SystemExit):
        module.main()
    execute.assert_called_once_with(sys.executable, [
        sys.executable, "-m", "uvicorn", "services.api.shuddho_api.app:app",
        "--host", "0.0.0.0", "--port", "10000", "--workers", "1",
    ])


def test_dedicated_worker_has_no_listener_or_free_provider_key_requirement():
    module = launcher()
    settings = dedicated_env() | {"RENDER_SERVICE_NAME": "shuddho-worker-staging"}
    for key in ("PORT", "GEMINI_FREE_API_KEY", "SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED", "SHUDDHO_FREE_CHAT_ADMISSION_ENABLED"):
        del settings[key]
    module.validate_worker(settings)
    for key, value in (
        ("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true"),
        ("SHUDDHO_STAGING_DEDICATED_WORKER", "false"),
        ("RENDER_SERVICE_NAME", "shuddho-api-staging"),
        ("SHUDDHO_ACCESS_POLICY_ENABLED", "false"),
        ("SHUDDHO_COWORKER_ENV", "production"),
        ("SHUDDHO_COWORKER_S3_ENDPOINT", ""),
        ("SHUDDHO_TEMPORAL_API_KEY", ""),
        ("SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS", ""),
        ("SHUDDHO_ACTIONS_ENABLED", "true"),
        ("SHUDDHO_ENTITLEMENT_SOURCE", "other"),
    ):
        with pytest.raises(module.LauncherError):
            module.validate_worker(settings | {key: value})


def test_dedicated_api_rejects_mixed_topology_and_unverified_free_routes():
    module = launcher()
    for key, value in (
        ("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true"),
        ("SHUDDHO_STAGING_DEDICATED_WORKER", "yes"),
        ("SHUDDHO_CHAT_TIER_ROUTING_ENABLED", "false"),
        ("GEMINI_FREE_API_KEY", ""),
        ("SHUDDHO_COWORKER_ENV", "production"),
    ):
        with pytest.raises(module.LauncherError):
            module.validate(dedicated_env() | {key: value})


@pytest.mark.parametrize("status", [200, 401, 403, 429, 503, 302, None])
def test_groq_staging_auth_check_is_private_and_only_excludes_rejected_route(monkeypatch, capsys, status):
    import httpx

    module = launcher()
    for name, value in (dedicated_env() | {
        "SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED": "true",
        "GROQ_API_KEY": '"Bearer fixture-test-only"',
    }).items():
        monkeypatch.setenv(name, value)
    seen = []

    def respond(request):
        seen.append(request)
        if status is None:
            raise httpx.ReadTimeout("private timeout details")
        return httpx.Response(status, headers={"Location": "https://wrong.invalid"}, text="private details")

    module.check_groq_auth(transport=httpx.MockTransport(respond))
    assert len(seen) == 1 and seen[0].method == "GET" and not seen[0].content
    assert str(seen[0].url) == "https://api.groq.com/openai/v1/models"
    assert seen[0].headers["authorization"] == "Bearer fixture-test-only"
    assert module.os.environ["SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED"] == ("false" if status in {401, 403} else "true")
    assert module.os.environ["SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED"] == "true"
    captured = capsys.readouterr()
    assert "private" not in str(captured) and "fixture" not in str(captured)


@pytest.mark.parametrize("name,value", [
    ("SHUDDHO_ENTITLEMENT_SOURCE", "other"), ("SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED", "false"),
    ("SHUDDHO_COWORKER_ENV", "production"), ("SHUDDHO_FREE_CHAT_ADMISSION_ENABLED", "false"),
    ("RENDER_SERVICE_NAME", "shuddho-worker-staging"), ("GROQ_API_KEY", "invalid\nkey"),
])
def test_no_groq_probe_when_disabled_or_outside_staging_api(monkeypatch, name, value):
    import httpx

    for key, val in (dedicated_env() | {"SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED": "true",
                                       "GROQ_API_KEY": "fixture", name: value}).items():
        monkeypatch.setenv(key, val)
    launcher().check_groq_auth(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request")))
