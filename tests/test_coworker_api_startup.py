"""Direct API launch must enforce the same schema contract as the deployment."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

pytest.importorskip("alembic", reason="Install the coworker extra for API startup tests")
pytest.importorskip("temporalio", reason="Install the coworker extra for API startup tests")

from services.coworker.migrate import upgrade


def launch(tmp_path: Path, *, enabled: bool = True, code: str = "", account_only=False, after=""):
    # Do not inherit hosted credentials or feature flags in this synthetic process.
    env = {key: value for key, value in os.environ.items()
           if key in {"PATH", "LANG", "TMPDIR", "SYSTEMROOT", "LD_LIBRARY_PATH"}
           or key.startswith("LC_")}
    env.update({
        "HOME": str(tmp_path),
        "SHUDDHO_COWORKER_ENABLED": str(enabled).lower(),
        "SHUDDHO_ACCOUNT_ONLY": str(account_only).lower(),
        "SHUDDHO_ACCESS_POLICY_ENABLED": str(account_only).lower(),
        "SHUDDHO_COWORKER_ENV": "development",
        "SHUDDHO_COWORKER_DATABASE_URL": f"sqlite:///{tmp_path / 'coworker.db'}",
        "SHUDDHO_AUTH_ISSUER": "https://synthetic.example/auth/v1",
        "SHUDDHO_COWORKER_STORAGE": "local",
        "SHUDDHO_COWORKER_LOCAL_STORAGE": str(tmp_path / "objects"),
        "SHUDDHO_DETECTOR_ENABLED": "false",
        "SHUDDHO_CORRECTOR_ENABLED": "false",
        "SHUDDHO_ENABLE_LLM": "false",
    })
    # The app also reads a checkout-local .env at import. Suppress only that
    # optional file so developer or CI credentials cannot change the fixture.
    isolate_dotenv = """
from pathlib import Path
original_is_file = Path.is_file
dotenv = Path.cwd() / '.env'
Path.is_file = lambda self: self != dotenv and original_is_file(self)
"""
    return subprocess.run(
        [sys.executable, "-c", isolate_dotenv + code + "\nfrom services.api.shuddho_api.app import app\n"
         "assert any(r.path == '/health' for r in app.routes)\n"
         f"assert any(r.path == '/api/v1/me' for r in app.routes) is {enabled or account_only!r}\n" + after],
        cwd=Path(__file__).resolve().parents[1], env=env,
        capture_output=True, text=True, timeout=60,
    )


def test_direct_api_rejects_stale_schema_before_mount_or_storage(tmp_path):
    database = tmp_path / "coworker.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE cw_alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO cw_alembic_version VALUES ('0072_merge_0071_heads')")
    before = database.read_bytes()
    result = launch(tmp_path)
    assert result.returncode != 0
    assert "Coworker database is not at the required migration revision." in result.stderr
    assert database.read_bytes() == before
    assert not (tmp_path / "objects").exists()


def test_direct_api_accepts_current_schema(tmp_path):
    upgrade(f"sqlite:///{tmp_path / 'coworker.db'}")
    result = launch(tmp_path)
    assert result.returncode == 0, result.stderr


def test_disabled_coworker_preserves_free_writing_without_database(tmp_path):
    result = launch(tmp_path, enabled=False)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "coworker.db").exists()
    assert not (tmp_path / "objects").exists()


def test_direct_api_redacts_unexpected_readiness_failure(tmp_path):
    result = launch(tmp_path, code="""
from services.coworker import migrate
def failed(_):
    raise RuntimeError('synthetic confidential database detail')
migrate.check = failed
""")
    assert result.returncode != 0
    assert "Coworker database readiness failed (RuntimeError)." in result.stderr
    assert "synthetic confidential database detail" not in result.stderr
    assert not (tmp_path / "objects").exists()


def test_account_only_requires_schema_and_never_starts_work(tmp_path):
    result = launch(tmp_path, enabled=False, account_only=True)
    assert result.returncode != 0
    assert "required migration revision" in result.stderr
    upgrade(f"sqlite:///{tmp_path / 'coworker.db'}")
    result = launch(tmp_path, enabled=False, account_only=True, after="""
import sys, time
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from services.coworker.auth import JwtVerifier
private = ec.generate_private_key(ec.SECP256R1())
async def local_keys(self):
    self._keys = {"unit": jwt.PyJWK.from_dict(dict(
        jwt.algorithms.ECAlgorithm.to_jwk(private.public_key(), as_dict=True),
        kid="unit", alg="ES256", use="sig"))}
    self._fetched_at = time.monotonic()
JwtVerifier._refresh = local_keys
def signed(owner, issuer="https://synthetic.example/auth/v1"):
    now = int(time.time())
    token = jwt.encode(dict(sub=owner, iss=issuer, iat=now, exp=now+60, aud="authenticated",
                            role="authenticated"), private, algorithm="ES256", headers={"kid":"unit"})
    return {"Authorization": "Bearer "+token}
assert not hasattr(app.state, "coworker")
assert "services.coworker.worker" not in sys.modules
assert "services.coworker.container" not in sys.modules
assert [r.path for r in app.routes if r.path.startswith("/api/v1/")] == ["/api/v1/me"]
with TestClient(app) as client:
    path = "/api/v1/me"
    for headers in [{}, {"Authorization":"Bearer invalid"}, signed("a", "https://other.example")]:
        denied = client.get(path, headers=headers)
        assert denied.status_code == 401 and denied.headers["cache-control"] == "no-store"
    response = client.get(path, headers=signed("a"))
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    profile = response.json()
    assert profile["account_only"] is True
    assert profile["access"]["enabled"] and not profile["access"]["allowed_reply_modes"]
    assert not profile["access"]["can_start_work"]
    assert client.get(path, headers=signed("a")).json() == profile
    assert client.get(path, headers=signed("b")).json()["account_id"] != profile["account_id"]
    for route in ["tasks", "conversations", "automations", "documents"]:
        assert client.post("/api/v1/"+route, headers=signed("a")).status_code == 404
    assert client.get("/health/worker").status_code == 404
    from services.coworker.repository import Repository
    from sqlalchemy.exc import OperationalError
    def unavailable(*args):
        raise OperationalError("private database detail", {}, Exception())
    Repository.ensure_account = unavailable
    failed = client.get(path, headers=signed("a"))
    assert failed.status_code == 503 and failed.headers["cache-control"] == "no-store"
    assert "private database detail" not in failed.text
""")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "objects").exists()


@pytest.mark.parametrize("flag,value", [
    ("SHUDDHO_COWORKER_ENABLED", "true"), ("SHUDDHO_ENABLE_LLM", "true"),
    ("SHUDDHO_ACCESS_POLICY_ENABLED", "false"), ("SHUDDHO_COMPETITION_COLOCATED_WORKER", "true"),
])
def test_account_only_rejects_unsafe_combination_before_database(tmp_path, flag, value):
    result = launch(tmp_path, enabled=False, account_only=True,
                    code=f"import os\nos.environ[{flag!r}] = {value!r}\n")
    assert result.returncode != 0 and "Account-only" in result.stderr
    assert not (tmp_path / "coworker.db").exists()
