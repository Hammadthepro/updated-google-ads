"""Security tests: SSRF guard, secret exposure, layering contract, production guards, headers, rate limits, write guard."""
from __future__ import annotations

import ast
import pathlib
import socket

import httpx
import pytest

from app.adapters.crawler import LiveCrawlerAdapter, SSRFBlocked, check_url_safe
from tests.conftest import ADMIN, SUPER, Api

APP = pathlib.Path(__file__).resolve().parents[2] / "app"


def _resolver(mapping):
    def r(host, port):
        ip = mapping.get(host, "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    return r


@pytest.mark.parametrize("url", ["http://localhost/", "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data",
                                 "http://10.0.0.5/", "http://192.168.1.1/", "file:///etc/passwd", "ftp://example.com/",
                                 "http://user:pass@example.com/", "http://example.com:6379/", "http://metadata.google.internal/",
                                 "http://[::1]/"])
def test_ssrf_blocked(url):
    with pytest.raises(SSRFBlocked):
        check_url_safe(url, _resolver({"localhost": "127.0.0.1", "[::1]": "::1"}))


def test_ssrf_dns_rebinding_to_private_blocked():
    with pytest.raises(SSRFBlocked):
        check_url_safe("https://evil.example/", _resolver({"evil.example": "10.1.2.3"}))
    check_url_safe("https://good.example/", _resolver({"good.example": "93.184.216.34"}))


def test_live_crawler_blocks_redirect_to_private_address():
    def handler(request: httpx.Request):
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"location": "http://internal.example/admin"})
        return httpx.Response(200, text="secret internal page")
    crawler = LiveCrawlerAdapter(transport=httpx.MockTransport(handler),
                                 resolver=_resolver({"public.example": "93.184.216.34", "internal.example": "10.0.0.9"}))
    res = crawler.fetch("https://public.example/")
    assert not res.ok and "Blocked" in res.error and res.redirects == ["http://internal.example/admin"]


def test_layering_contract_business_logic_never_imports_vendor_sdks_concrete_adapters_or_test_fakes():
    forbidden = ("google.ads", "google.oauth2", "app.adapters.google_ads.real", "tests", "app.mock_world")
    bad = []
    for path in list((APP / "services").glob("*.py")) + list((APP / "api").rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            bad += [(path.name, n) for n in names if n.startswith(forbidden)]
    assert bad == [], bad


def test_secrets_never_returned_by_api(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly_TESTSECRET1234567890")
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_SECRET", "adssecret-SECRET-abc")
    from app.core.config import reset_settings_cache
    reset_settings_cache()
    try:
        sup = Api(SUPER)
        for path in ("/integrations", "/ai/roles", "/settings", "/auth/me", "/auth/config", "/dashboard"):
            body = sup.get(path).text
            assert "tvly_TESTSECRET" not in body and "adssecret-SECRET" not in body, path
        roles = sup.get("/ai/roles")
        assert "tvly_TESTSECRET" not in roles.text  # no key is ever shown
    finally:
        reset_settings_cache()


def test_production_config_guards():
    from cryptography.fernet import Fernet
    from app.core.config import Settings
    good = dict(APP_ENV="production", CELERY_TASK_ALWAYS_EAGER=False, APP_SECRET_KEY="x" * 40, SESSION_COOKIE_SECURE=True, APP_URL="https://app.example.com",
                TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(), CORS_ORIGINS="https://app.example.com",
                DATABASE_URL="postgresql+psycopg://postgres.ref:pw@db.example.com:5432/postgres?sslmode=require")
    assert Settings(**good).APP_ENV == "production"
    for bad in ({"APP_SECRET_KEY": "dev-short"}, {"SESSION_COOKIE_SECURE": False}, {"BETTER_AUTH_SECRET": "short"},
                {"APP_URL": "http://app.example.com"}, {"APP_URL": "https://localhost"}, {"TOKEN_ENCRYPTION_KEY": ""},
                {"TOKEN_ENCRYPTION_KEY": "not-a-key"}, {"CORS_ORIGINS": "http://localhost:5173"},
                {"DATABASE_URL": "postgresql+psycopg://app:app@postgres:5432/google_ads_agent"}, {"CELERY_TASK_ALWAYS_EAGER": True}):
        with pytest.raises(ValueError):
            Settings(**{**good, **bad})
    assert Settings(**{**good, "APP_ENV": "development", "APP_URL": "http://localhost:5173"}).APP_ENV == "development"  # dev is unaffected


def test_security_headers_and_no_store():
    r = Api(ADMIN).get("/auth/me")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    assert "X-Request-ID" in r.headers


def test_cross_origin_state_changes_are_refused():
    api = Api(ADMIN)
    r = api.c.post("/api/v1/clients", json={"name": "Forged"}, headers={"Origin": "https://attacker.example"})
    assert r.status_code == 403
    r = api.c.post("/api/v1/clients", json={"name": "Forged"}, headers={"Referer": "https://attacker.example/page"})
    assert r.status_code == 403


def test_auth_rate_limit():
    from app.main import app
    limiter = app.state.limiter
    key = "auth:testclient"
    for _ in range(31):
        limiter.hit(key, 30)
    assert limiter.hit(key, 30) is False


def test_the_api_never_issues_session_cookies():
    """Sessions are issued only by the auth service (Better Auth, HttpOnly + SameSite=Lax); the API only verifies them."""
    r = Api(ADMIN).get("/auth/me")
    assert r.status_code == 200 and not r.headers.get_list("set-cookie")
    from app.services import auth_bridge
    assert auth_bridge.COOKIE_NAMES == ("__Secure-gaa.session_token", "gaa.session_token")


def test_sql_injection_like_input_is_inert():
    api = Api(ADMIN)
    r = api.get("/activity?action=' OR 1=1 --")
    assert r.status_code == 200 and r.json() == []
