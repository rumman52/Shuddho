"""Opt-in, bounded Render staging, with one embedded or dedicated worker.

Embedded children share the locked Python installation and runtime environment.
The staging API can check Groq credentials without sending prompts or generating text.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence

from scripts import staging_prerequisite_preflight

# Free Render instances may be terminated after a short drain window.
DRAIN_SECONDS = 23
POLL_SECONDS = 0.1
CHECK_TIMEOUT_SECONDS = 45


class LauncherError(RuntimeError):
    pass


def _validate_host(env: dict[str, str], *, worker: bool) -> None:
    """Fail closed using the existing exact hosted-staging credential contract."""
    mode = env.get("SHUDDHO_STAGING_DEDICATED_WORKER", "false")
    if mode not in {"true", "false"} or (worker and mode != "true"):
        raise LauncherError("Invalid staging worker topology.")
    dedicated = mode == "true"
    for name, expected in (
        ("SHUDDHO_COMPETITION_COLOCATED_WORKER", "false" if dedicated else "true"),
        ("RENDER_SERVICE_NAME", "shuddho-worker-staging" if worker else "shuddho-api-staging"),
        ("SHUDDHO_COWORKER_ENV", "staging"),
        ("SHUDDHO_COWORKER_ENABLED", "true"),
        ("SHUDDHO_COWORKER_COHORT_ENFORCED", "true"),
        ("SHUDDHO_COWORKER_ACTIVE_TASKS", "1"),
        ("SHUDDHO_COWORKER_ACTIVE_AGENT_RUNS", "1"),
        ("SHUDDHO_PROVIDER_MAX_CONCURRENT_CALLS", "1"),
        ("SHUDDHO_PROVIDER_MAX_CONCURRENT_PER_WORKSPACE", "1"),
        ("SHUDDHO_LLM_PROVIDER", "deepseek"),
    ):
        if env.get(name) != expected:
            raise LauncherError(f"{name} must equal {expected} for the staging demo.")
    if not re.fullmatch(r"[0-9a-f]{40}", env.get("RENDER_GIT_COMMIT", "")):
        raise LauncherError("RENDER_GIT_COMMIT must identify the deployed staging source.")
    cohort = env.get("SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS", "").split(",")
    if not cohort or len(cohort) > 2 or any(not re.fullmatch(r"[0-9a-f]{64}", item) for item in cohort):
        raise LauncherError("The demo requires one or two explicit synthetic owner account IDs.")
    # Keep both staging topologies within the same execution boundary.
    for name in (
        "SHUDDHO_ACTIONS_ENABLED",
        "SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED",
        "SHUDDHO_CODE_EXECUTION_ENABLED",
        "SHUDDHO_AGENT_SANDBOX_TOOL_ENABLED",
        "SHUDDHO_FLY_REPOSITORY_EXECUTION_ENABLED",
        "SHUDDHO_FLY_AUTOMATED_REPAIR_ENABLED",
    ):
        if env.get(name, "false").lower() != "false":
            raise LauncherError(f"{name} must remain false in the staging demo.")
    free_policy = (
        env.get("SHUDDHO_ENTITLEMENT_SOURCE") == "staging-free"
        and env.get("SHUDDHO_ENTITLEMENT_SOURCE_VERSION") == "v1"
        and env.get("SHUDDHO_ACCESS_POLICY_ENABLED") == "true"
        and env.get("SHUDDHO_CHAT_TIER_ROUTING_ENABLED") == "true"
    )
    # Only the API owns Free Chat credentials. A worker on this pilot must
    # enforce the identical entitlement policy without being able to grant Work.
    free_only = free_policy and (worker or (
        env.get("SHUDDHO_FREE_CHAT_ADMISSION_ENABLED") == "true"
        and any(
            env.get(f"SHUDDHO_{provider}_FREE_ACCOUNT_VERIFIED") == "true"
            and env.get(key, "").strip()
            and (provider != "GROQ" or env.get("SHUDDHO_GROQ_MODEL", "openai/gpt-oss-20b") == "openai/gpt-oss-20b")
            for provider, key in (
                ("GROQ", "GROQ_API_KEY"), ("GEMINI", "GEMINI_FREE_API_KEY"), ("OPENROUTER", "OPENROUTER_API_KEY"),
            )
        )
    ))
    if dedicated and not free_only:
        # A two-account test must still pass Settings.staging_plan_deadline
        # and the per-operation authority check. Never infer paid rights here.
        if not (env.get("SHUDDHO_ENTITLEMENT_SOURCE") == "staging-cohort"
                and env.get("SHUDDHO_ENTITLEMENT_SOURCE_VERSION") == "v1"
                and env.get("SHUDDHO_ACCESS_POLICY_ENABLED") == "true"
                and env.get("SHUDDHO_CHAT_TIER_ROUTING_ENABLED") == "true"):
            raise LauncherError("Dedicated staging requires an isolated staging access policy.")
    if not free_only:
        for name in ("DEEPSEEK_API_KEY", "DEEPSEEK_MODEL"):
            if not env.get(name, "").strip():
                raise LauncherError(f"{name} is required.")
    try:
        staging_prerequisite_preflight.validate(env, credential_scope="hosted")
    except staging_prerequisite_preflight.PreflightFailure as error:
        raise LauncherError(str(error)) from None


def validate_worker(env: dict[str, str]) -> None:
    _validate_host(env, worker=True)


def validate(env: dict[str, str]) -> int:
    _validate_host(env, worker=False)
    port = env.get("PORT", "")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise LauncherError("PORT must identify the Render HTTP listener.")
    return int(port)


def _start(command: Sequence[str]) -> subprocess.Popen:
    return subprocess.Popen(list(command), stdin=subprocess.DEVNULL, start_new_session=True)


def _drain(children: list[subprocess.Popen], grace_seconds: float) -> bool:
    """Give both leaders their normal SIGTERM path; then bound cleanup."""
    for child in children:
        if child.poll() is None:
            try:
                child.terminate()
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + grace_seconds
    while any(child.poll() is None for child in children) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    drained = True
    for child in children:
        if child.poll() is None:
            drained = False
            try:
                # Kill the owned process group, including a stuck child of the worker.
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.wait()
    return drained


def supervise(
    check: Sequence[str], api: Sequence[str], worker: Sequence[str], stop: threading.Event,
    *, grace_seconds: float = DRAIN_SECONDS,
) -> int:
    """Enforce schema readiness; stop the other process if either service exits."""
    children: list[subprocess.Popen] = []
    result = 1
    try:
        if stop.is_set():
            return 0
        readiness = _start(check)
        children.append(readiness)
        deadline = time.monotonic() + CHECK_TIMEOUT_SECONDS
        while readiness.poll() is None and not stop.wait(POLL_SECONDS):
            if time.monotonic() >= deadline:
                break
        if stop.is_set():
            result = 0
        elif readiness.poll() != 0:
            print("Competition staging schema check failed or timed out.", file=sys.stderr)
        else:
            children.append(_start(api))
            if not stop.is_set():
                children.append(_start(worker))
                while not stop.wait(POLL_SECONDS):
                    if any(child.poll() is not None for child in children[1:]):
                        print("Competition staging API or worker exited; stopping the pair.", file=sys.stderr)
                        break
            if stop.is_set():
                result = 0
    except OSError:
        print("Competition staging process launch failed.", file=sys.stderr)
    finally:
        if not _drain(children, grace_seconds):
            print("Competition staging drain deadline exceeded.", file=sys.stderr)
            result = 1
    return result


def check_groq_auth(*, transport=None) -> None:
    """Keep rejected credentials out of rotation until the next process start."""
    if not all(os.getenv(key) == expected for key, expected in (
        ("RENDER_SERVICE_NAME", "shuddho-api-staging"),
        ("SHUDDHO_COWORKER_ENV", "staging"),
        ("SHUDDHO_ENTITLEMENT_SOURCE", "staging-free"),
        ("SHUDDHO_FREE_CHAT_ADMISSION_ENABLED", "true"),
        ("SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED", "true"),
    )) or os.getenv("SHUDDHO_GROQ_MODEL", "openai/gpt-oss-20b") != "openai/gpt-oss-20b":
        return
    import httpx
    from services.coworker.config import _chat_key

    key = _chat_key("GROQ_API_KEY")
    if not key:
        return
    # No redirect, response body, user data, inference request, or persistent
    # setting change. A transient failure is not evidence of invalid credentials.
    try:
        with httpx.Client(timeout=3, follow_redirects=False, trust_env=False, transport=transport) as client:
            with client.stream("GET", "https://api.groq.com/openai/v1/models",
                               headers={"Authorization": f"Bearer {key}"}) as response:
                status = response.status_code
    except httpx.HTTPError:
        print("Staging Groq auth check inconclusive.", file=sys.stderr)
        return
    if status in {401, 403}:
        os.environ["SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED"] = "false"
        print(f"Staging Groq auth rejected (http_{status}). Route excluded for this boot.", file=sys.stderr)
    elif status == 200:
        print("Staging Groq auth check accepted.", file=sys.stderr)
    else:
        print("Staging Groq auth check inconclusive.", file=sys.stderr)


def main() -> int:
    try:
        port = validate(dict(os.environ))
    except LauncherError as error:
        print(f"Competition staging blocked: {error}", file=sys.stderr)
        return 1
    check_groq_auth()
    api = [sys.executable, "-m", "uvicorn", "services.api.shuddho_api.app:app",
           "--host", "0.0.0.0", "--port", str(port), "--workers", "1"]
    if os.getenv("SHUDDHO_STAGING_DEDICATED_WORKER") == "true":
        # The API's own startup checks the database revision before mounting
        # routes. Replace the supervisor so Render signals reach uvicorn.
        os.execv(sys.executable, api)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    return supervise(
        [sys.executable, "-m", "services.coworker.migrate", "--check"],
        api,
        [sys.executable, "-m", "services.coworker.worker"],
        stop,
    )


if __name__ == "__main__":
    raise SystemExit(main())
