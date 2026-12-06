"""Fail-closed contract for the lightweight CI runtime import qualification."""
from pathlib import Path
import os
import subprocess
import textwrap
import tomllib

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_lightweight_ci_installs_and_preserves_runtime_import_group():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = project["dependency-groups"]["ci-runtime-imports"]
    coworker = project["project"]["optional-dependencies"]["coworker"]
    # Reuse production constraints without installing the broad coworker extra.
    for prefix in ("sqlalchemy", "alembic", "PyJWT[crypto]", "cryptography", "boto3"):
        assert next(item for item in coworker if item.startswith(prefix)) in requirements

    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = workflow.split("  test-and-build:\n", 1)[1].split("\n  frontend:", 1)[0]
    assert "uv sync --frozen --group dev --group ci-runtime-imports" in job
    assert "--extra coworker" not in job
    for line in job.splitlines():
        if "uv run " in line:
            assert "uv run --frozen --group ci-runtime-imports " in line
    assert "tests/test_staging_release_build_identity.py" in job
    assert "--required-module tests.test_staging_release_build_identity" in job


@pytest.mark.parametrize("client,key,missing", [
    ("", "sentinel-private-key", ("V01_RULESET_APP_CLIENT_ID",)),
    ("sentinel-client", "", ("V01_RULESET_APP_PRIVATE_KEY",)),
    ("", "", ("V01_RULESET_APP_CLIENT_ID", "V01_RULESET_APP_PRIVATE_KEY")),
    ("  ", " \t ", ("V01_RULESET_APP_CLIENT_ID", "V01_RULESET_APP_PRIVATE_KEY")),
    ("sentinel-client", "sentinel-private-key", ()),
])
def test_ruleset_app_preflight_is_fail_closed_and_does_not_echo_inputs(client, key, missing):
    action = (ROOT / ".github/actions/audit-main-ruleset/action.yml").read_text(encoding="utf-8")
    preflight = action.split("    - name: Validate governance App inputs\n", 1)[1]
    preflight = preflight.split("    - name: Mint installation token", 1)[0]
    assert "RULESET_APP_CLIENT_ID: ${{ inputs.client-id }}" in preflight
    assert "RULESET_APP_PRIVATE_KEY: ${{ inputs.private-key }}" in preflight
    body = textwrap.dedent(preflight.split("      run: |\n", 1)[1])
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", body],
        env={**os.environ, "RULESET_APP_CLIENT_ID": client, "RULESET_APP_PRIVATE_KEY": key},
        capture_output=True, text=True, timeout=5,
    )
    output = result.stdout + result.stderr
    assert result.returncode == (1 if missing else 0)
    assert ("BLOCKED_OPERATOR" in output) == bool(missing)
    for name in ("V01_RULESET_APP_CLIENT_ID", "V01_RULESET_APP_PRIVATE_KEY"):
        assert (name in output) == (name in missing)
    assert "sentinel-private-key" not in output
    assert "sentinel-client" not in output


def test_coworker_broad_suite_reports_opt_in_skip_reasons():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    step = workflow.split(
        "      - name: Test accounts, real exports, PostgreSQL races, and Temporal recovery\n", 1
    )[1].split("\n      - name:", 1)[0]
    command = step.strip().removeprefix("run: ").split()
    assert "tests/test_runtime_v3_live_qualification.py" in command
    assert "-rs" in command
