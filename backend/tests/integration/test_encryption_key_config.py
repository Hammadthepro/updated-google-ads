"""TOKEN_ENCRYPTION_KEY set to something that is not a Fernet key (a hex string, a session secret) made every credential save a bare
500 "ValueError: Fernet key must be 32 url-safe base64-encoded bytes". It is now a named configuration error, /readyz reports it,
the app never silently falls back to another key, and scripts/ensure_env.py repairs .env without losing readable credentials."""
from __future__ import annotations

import base64
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from app.adapters import ads_oauth
from app.core.config import reset_settings_cache
from app.services import integrations_service as svc
from tests.conftest import SUPER, Api

REPO = Path(__file__).resolve().parents[3]
HEX_KEY = "ab" * 32  # `openssl rand -hex 32`: 64 characters, not base64 of 32 bytes


@pytest.fixture
def bad_key(monkeypatch):
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", HEX_KEY)
    reset_settings_cache()
    svc.invalidate()
    yield
    monkeypatch.undo()
    reset_settings_cache()
    svc.invalidate()


def test_an_invalid_key_is_a_named_problem_and_never_replaced_by_another_key(bad_key):
    problem = ads_oauth.encryption_key_problem()
    assert problem and "not a valid Fernet key" in problem and HEX_KEY not in problem
    with pytest.raises(ads_oauth.EncryptionKeyError):
        ads_oauth.encrypt_token("x")


def test_saving_credentials_with_an_invalid_key_is_a_clear_422_not_a_500(bad_key):
    r = Api(SUPER).put("/integrations/serpapi", {"settings": {}, "secrets": {"api_key": "a-real-looking-key-000000000000"}})
    assert r.status_code == 422, r.text
    msg = r.json()["error"]["message"]
    assert "TOKEN_ENCRYPTION_KEY" in msg and "Fernet" in msg and HEX_KEY not in r.text
    r = Api(SUPER).put("/ai/roles/challenger", {"provider": "groq", "model": "llama-3.3-70b-versatile", "api_key": "gsk_test_00000000000000000"})
    assert r.status_code == 422 and "TOKEN_ENCRYPTION_KEY" in r.json()["error"]["message"]


def test_readyz_reports_the_key_without_blocking_readiness(bad_key):
    r = Api(SUPER).c.get("/readyz")
    assert r.json()["checks"]["encryption_key"].startswith("invalid") and HEX_KEY not in r.text


def test_readyz_reports_a_valid_key():
    assert Api(SUPER).c.get("/readyz").json()["checks"]["encryption_key"] in ("ok", "derived from APP_SECRET_KEY")


# ------------------------------------------------------------------ scripts/ensure_env.py
def _run(root: Path) -> str:
    out = subprocess.run([sys.executable, "-I", str(REPO / "scripts" / "ensure_env.py"), "--root", str(root)],
                         capture_output=True, text=True, check=True)
    return out.stdout


def _env(root: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in (root / ".env").read_text().splitlines() if line and not line.startswith("#") and "=" in line)


def _fernet_ok(v: str) -> bool:
    return len(base64.urlsafe_b64decode(v.encode())) == 32


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".env.example").write_text((REPO / ".env.example").read_text())
    return tmp_path


def test_a_comments_only_env_is_completed_with_valid_secrets(root):
    (root / ".env").write_text("".join(f"# {line}\n" for line in (REPO / ".env.example").read_text().splitlines()))
    out = _run(root)
    env = _env(root)
    assert _fernet_ok(env["TOKEN_ENCRYPTION_KEY"]) and len(env["APP_SECRET_KEY"]) >= 32
    assert env["GOOGLE_ADS_WRITES_ENABLED"] == "false" and env["COMPOSE_DATABASE_URL"] == ""
    assert env["TOKEN_ENCRYPTION_KEY"] not in out and env["APP_SECRET_KEY"] not in out
    assert list(root.glob(".env.backup-*")), "the previous file is kept"
    assert "no changes" in _run(root)  # idempotent


def test_an_invalid_key_is_replaced_by_the_key_the_app_was_deriving(root):
    secret = "s" * 48
    (root / ".env").write_text(f"APP_SECRET_KEY={secret}\nTOKEN_ENCRYPTION_KEY={HEX_KEY}\nCOMPOSE_DATABASE_URL=postgresql+psycopg://u:p@db:5432/x\n")
    _run(root)
    env = _env(root)
    derived = base64.urlsafe_b64encode(hashlib.sha256(("token-key|" + secret).encode()).digest()).decode()
    assert env["TOKEN_ENCRYPTION_KEY"] == derived and env["APP_SECRET_KEY"] == secret
    assert env["COMPOSE_DATABASE_URL"] == "postgresql+psycopg://u:p@db:5432/x", "an existing database URL is never replaced"


def test_valid_values_are_never_changed(root):
    tek = base64.urlsafe_b64encode(b"k" * 32).decode()
    (root / ".env").write_text(f"APP_SECRET_KEY={'z' * 40}\nTOKEN_ENCRYPTION_KEY=\"{tek}\"\n")
    _run(root)
    env = _env(root)
    assert env["TOKEN_ENCRYPTION_KEY"] == f'"{tek}"' and env["APP_SECRET_KEY"] == "z" * 40
