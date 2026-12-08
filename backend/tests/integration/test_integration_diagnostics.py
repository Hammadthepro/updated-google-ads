"""Integration diagnostics: every root cause found while reproducing the "internal errors" on the Integrations page.

1. API errors from adapters kept only a generic sentence ("The external service returned an error. Please retry"); the real cause
   (e.g. Google's "The OAuth client was not found") was lost.
2. Google's invalid_client was classified as invalid input, not as invalid credentials.
3. A failed test showed only "Connection failed" whatever the cause; now the cause is a category with the provider's detail.
4. Brave answers a bad key with HTTP 422 SUBSCRIPTION_TOKEN_INVALID: it was "request rejected", now "API key rejected".
5. SMTP showed a raw "gaierror: [Errno -2]".
6. Credentials saved under another TOKEN_ENCRYPTION_KEY were reported as "Not configured — missing: api_key" / "Enter the API key first".
7. A partly working integration (required part OK, optional part failed) was both "Connected" and CONNECTION_FAILED, and disabled.
8. A database that is unreachable or behind the code gave a bare 500 "Internal error" (and dropped the keep-alive connection).
9. The OAuth callback (a browser redirect) answered a network failure with a JSON / 500 page instead of the Integrations page.

Provider responses are fixtures in each provider's real shape, served through httpx.MockTransport: no network."""
from __future__ import annotations

import smtplib
import socket

import httpx
import pytest

from app.adapters.base import AuthError, InvalidInput
from app.core.config import reset_settings_cache
from app.db.session import session_scope
from app.services import integration_errors as ie
from app.services import integrations_service as svc
from tests.conftest import SUPER, Api

OTHER_KEY = "Zm9yLXRlc3RpbmctYS1kaWZmZXJlbnQta2V5LTAwMDAwMDA="


# ------------------------------------------------------------------ the shared classifier, on messages providers really sent
@pytest.mark.parametrize("detail,code", [
    ("HTTP 401: invalid_client The OAuth client was not found.", "invalid_credentials"),
    ("HTTP 400: API key not valid. Please pass a valid API key.", "invalid_credentials"),
    ("auth_failure: Brave Search: the API key was rejected (HTTP 422: SUBSCRIPTION_TOKEN_INVALID The provided subscription token is invalid.)",
     "invalid_credentials"),
    ("auth_failure: DataForSEO rejected the API login or password (HTTP 401)", "invalid_credentials"),
    ("HTTP 400: invalid_grant Token has been expired or revoked.", "authentication_failed"),
    ("HTTP 429: Quota exceeded for quota metric 'Queries' and limit 'Queries per day'", "rate_limited"),
    ("HTTP 403: Google Analytics Admin API has not been used in project 123 before or it is disabled (SERVICE_DISABLED)", "api_not_enabled"),
    ("Google refused this method for the Cloud project's Explorer API access level (DEVELOPER_TOKEN_NOT_APPROVED)", "api_not_enabled"),
    ("HTTP 403: USER_PERMISSION_DENIED the user does not have access", "permission_denied"),
    ("outage: OpenStreetMap Overpass: network error (ConnectError)", "provider_unavailable"),
    ("mail server host 'smtp.x' not found (DNS lookup failed) — network error (gaierror: [Errno -2] Name or service not known)",
     "provider_unavailable"),
    ("Saved credentials cannot be decrypted with the current TOKEN_ENCRYPTION_KEY.", "credentials_unreadable"),
    ("Unexpected answer shape from the provider", "connection_test_failed"),
])
def test_failures_are_classified_from_what_the_provider_said(detail, code):
    assert ie.classify(detail) == code
    d = ie.describe(code, detail)
    assert d["label"] and d["action"] and d["label"] != "Connected"


def test_messages_are_scrubbed_of_credentials():
    raw = ("Bearer sk-ant-api03-abcdefghijklmnop key=AIzaSyA1234567890abcdefgh password: hunter2hunter2hunter2 "
           "postgresql+psycopg://postgres.ref:S3cretPass@db.example:5432/x ya29.a0AfH6SMBxyz1234567890")
    out = ie.scrub(raw)
    for secret in ("sk-ant-api03-abcdefghijklmnop", "AIzaSyA1234567890abcdefgh", "hunter2hunter2hunter2", "S3cretPass", "ya29.a0AfH6SMBxyz1234567890"):
        assert secret not in out


# ------------------------------------------------------------------ provider error bodies (shared HTTP classifier)
def _resp(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://api.example/x"))


def test_a_bad_key_answered_with_422_is_an_auth_error_with_the_providers_own_words():
    from app.adapters.research.http import classify
    with pytest.raises(AuthError) as ei:
        classify(_resp(422, {"error": {"code": "SUBSCRIPTION_TOKEN_INVALID", "detail": "The provided subscription token is invalid.",
                                       "meta": {"component": "authentication"}, "status": 422}, "type": "ErrorResponse"}), "Brave Search")
    assert "SUBSCRIPTION_TOKEN_INVALID" in ei.value.message and "rejected" in ei.value.message
    with pytest.raises(InvalidInput) as ei:  # any other rejection still says what the provider said
        classify(_resp(400, {"error": {"message": "q must not be empty"}}), "Some API")
    assert "q must not be empty" in ei.value.message


def test_google_invalid_client_is_invalid_credentials_not_invalid_input():
    from app.adapters.google_ads.real import RealGoogleAdsAdapter
    a = RealGoogleAdsAdapter.__new__(RealGoogleAdsAdapter)
    err = a._map_error_inner(Exception("('invalid_client: The OAuth client was not found.', {'error': 'invalid_client'})"))
    assert isinstance(err, AuthError) and "Client ID or Client Secret" in err.message


def test_google_daily_operations_quota_is_not_reported_as_an_access_level_refusal():
    """The 429 for Explorer access's daily quota names "explorer access" too; it was shown as a permission refusal (apply for access)."""
    from app.adapters.base import QuotaExceeded
    from app.adapters.google_ads.real import RealGoogleAdsAdapter

    class ResourceExhausted(Exception):
        pass

    a = RealGoogleAdsAdapter.__new__(RealGoogleAdsAdapter)
    err = a._map_error_inner(ResourceExhausted('429 Resource has been exhausted (e.g. check quota). Too many requests. Retry in 50138 seconds. '
                                               'Number of operations for explorer access'))
    assert isinstance(err, QuotaExceeded) and not err.retryable
    assert "about 14 hour(s)" in err.message and err.details["retry_after_seconds"] == 50138
    refused = a._map_error_inner(Exception("DEVELOPER_TOKEN_NOT_APPROVED: method not allowed for explorer access"))
    assert refused.details["reason"] == "DEVELOPER_TOKEN_NOT_APPROVED"


# ------------------------------------------------------------------ API error responses keep the real cause
def test_adapter_errors_reach_the_api_with_their_specific_message_and_category(monkeypatch):
    from app.services import mcc_service

    def boom(db):
        raise AuthError("Google rejected the OAuth client (invalid_client): the Client ID or Client Secret on the Google Ads card is wrong.",
                        adapter="RealGoogleAdsAdapter", details={"safe_message": True})
    monkeypatch.setattr(mcc_service, "manager_candidates", boom)
    r = Api(SUPER).get("/google-ads/managers")
    body = r.json()["error"]
    assert r.status_code == 424 and "invalid_client" in body["message"] and "Please retry" not in body["message"]
    assert body["details"]["category"] == "invalid_credentials" and body["details"]["category_label"] == "Invalid credentials"


def test_an_adapter_message_not_marked_safe_is_never_echoed_but_its_category_is_given():
    from fastapi.testclient import TestClient

    from app.main import create_app
    app = create_app()

    @app.get("/boom-raw")
    def boom_raw():
        raise AuthError("vendor said: token=abc123 secret-thing for user x", adapter="X")
    r = TestClient(app, raise_server_exceptions=False).get("/boom-raw")
    assert r.status_code == 424 and "secret-thing" not in r.text and "abc123" not in r.text
    assert r.json()["error"]["details"]["category_label"] == "Invalid credentials"


def test_the_real_google_mapping_marks_curated_messages_safe_and_raw_fallbacks_not():
    from app.adapters.google_ads.real import RealGoogleAdsAdapter
    a = RealGoogleAdsAdapter.__new__(RealGoogleAdsAdapter)
    assert a._map_error(Exception("invalid_client: The OAuth client was not found.")).details.get("safe_message") is True
    assert not a._map_error(Exception("something odd happened with raw vendor text")).details.get("safe_message")


def test_an_unreachable_database_is_named_not_a_bare_internal_error():
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError

    from app.db.session import get_db
    from app.main import app

    def broken():
        raise OperationalError("SELECT 1", {}, Exception('connection to server at "db" failed: password authentication failed for user "app"'))
        yield  # pragma: no cover
    app.dependency_overrides[get_db] = broken
    try:
        r = TestClient(app).get("/api/v1/public/plans")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
    assert "password" not in r.text.split("message")[0] and "authentication failed" not in r.text  # the driver text stays in the log


def test_a_schema_behind_the_code_is_named():
    from fastapi.testclient import TestClient
    from psycopg.errors import UndefinedColumn
    from sqlalchemy.exc import ProgrammingError

    from app.db.session import get_db
    from app.main import app

    def behind():
        raise ProgrammingError("SELECT x", {}, UndefinedColumn("column google_ads_accounts.sync_status does not exist"))
        yield  # pragma: no cover
    app.dependency_overrides[get_db] = behind
    try:
        r = TestClient(app).get("/api/v1/public/plans")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_schema_outdated" and "alembic upgrade head" in r.text


# ------------------------------------------------------------------ dashboard states
def _serpapi_401(req: httpx.Request) -> httpx.Response:
    return httpx.Response(401, json={"error": "Invalid API key. Your API key should be here: https://serpapi.com/manage-api-key"})


def test_a_rejected_key_is_shown_as_invalid_credentials_never_connected():
    with session_scope() as db:
        svc.save(db, "serpapi", settings={}, secrets={"api_key": "wrong-key-for-test-000000000000"}, user_id=None)
        res = svc.test_connection(db, "serpapi", http=httpx.Client(transport=httpx.MockTransport(_serpapi_401)))
        card = svc.serialize(db, "serpapi")
    assert res["connected"] is False and res["failure"]["code"] == "invalid_credentials"
    assert card["display"]["label"] == "Invalid credentials" and card["status"] != "CONNECTED" and card["display"]["failure"]["action"]
    assert "wrong-key-for-test" not in str(card)


def test_credentials_saved_under_another_key_are_reported_as_unreadable_not_missing(monkeypatch):
    with session_scope() as db:
        svc.save(db, "serpapi", settings={}, secrets={"api_key": "some-saved-key-000000000000"}, user_id=None)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", OTHER_KEY)
    reset_settings_cache()
    svc.invalidate()
    try:
        with session_scope() as db:
            res = svc.test_connection(db, "serpapi", http=httpx.Client(transport=httpx.MockTransport(_serpapi_401)))
            card = svc.serialize(db, "serpapi")
        assert res["connected"] is False and res["failure"]["code"] == "credentials_unreadable" and res["attempted"] is False
        assert "cannot be decrypted" in res["steps"][0]["detail"] and "missing" not in res["steps"][0]["detail"]
        assert card["display"]["label"] == "Credentials unreadable" and card["credentials_unreadable"] is True
    finally:
        monkeypatch.undo()
        reset_settings_cache()
        svc.invalidate()


def test_an_ai_role_key_saved_under_another_key_says_so(monkeypatch):
    sup = Api(SUPER)
    assert sup.put("/ai/roles/main", {"provider": "openrouter", "model": "openai/gpt-4o-mini",
                                       "api_key": "sk-or-test-key-for-role-00000000000"}).status_code == 200
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", OTHER_KEY)
    reset_settings_cache()
    try:
        r = sup.post("/ai/roles/main/test", {})
        assert r.status_code == 422 and "cannot be decrypted" in r.json()["error"]["message"]
        role = sup.get("/ai/roles").json()["roles"]["main"]
        assert role["failure"]["code"] == "credentials_unreadable"
    finally:
        monkeypatch.undo()
        reset_settings_cache()


def test_a_partly_working_integration_is_partly_connected_and_stays_enabled():
    def osm(req: httpx.Request) -> httpx.Response:
        if "nominatim" in req.url.host:
            return httpx.Response(200, json=[{"lat": "30.27", "lon": "-97.74", "display_name": "Austin, Texas, United States"}])
        raise httpx.ConnectError("overpass unreachable", request=req)
    with session_scope() as db:
        row = svc._row(db, "openstreetmap", create=True)
        row.enabled = True
        db.flush()
        res = svc.test_connection(db, "openstreetmap", http=httpx.Client(transport=httpx.MockTransport(osm)))
        card = svc.serialize(db, "openstreetmap")
        row = svc._row(db, "openstreetmap")
        assert res["connected"] is True and row.status == "CONNECTED" and row.enabled is True
        assert card["display"]["label"] == "Partly connected" and card["display"]["failure"]["code"] == "provider_unavailable"
        assert "Overpass" in card["display"]["failure"]["detail"]


def test_smtp_names_a_host_that_does_not_resolve():
    def fail(_vals):
        raise socket.gaierror(-2, "Name or service not known")
    detail = svc._smtp_reason(socket.gaierror(-2, "Name or service not known"), {"host": "smtp.nowhere.example", "port": 587})
    assert "not found (DNS lookup failed)" in detail and ie.classify(detail) == "provider_unavailable"
    assert "SMTPAuthenticationError" not in detail and isinstance(smtplib.SMTPException(), Exception)


# ------------------------------------------------------------------ OAuth callback: always back to the page with a reason
def test_oauth_callback_network_failure_redirects_with_a_reason(monkeypatch):
    def unreachable(*a, **k):
        raise svc.ValidationFailed("Could not reach Google's token endpoint (ConnectError) — check the server's network access and start again")
    monkeypatch.setattr(svc, "oauth_callback", unreachable)
    from fastapi.testclient import TestClient

    from app.main import app
    sup = Api(SUPER)
    r = TestClient(app, cookies=sup.c.cookies).get("/api/v1/integrations/google/callback?state=s&code=c", follow_redirects=False)
    assert r.status_code in (302, 307) and "oauth=failed" in r.headers["location"] and "token%20endpoint" in r.headers["location"]


def test_oauth_token_exchange_network_error_becomes_a_validation_failure():
    import hashlib
    from datetime import datetime, timedelta, timezone

    from app.adapters.ads_oauth import encrypt_token
    from app.models import OAuthState, User

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=req)
    with session_scope() as db:
        uid = db.query(User).filter(User.email == SUPER).one().id
        db.add(OAuthState(state_hash=hashlib.sha256(b"st-net").hexdigest(), provider="google_ads", verifier_ciphertext=encrypt_token("v" * 43),
                          user_id=uid, redirect_uri="http://localhost/api/v1/integrations/google/callback",
                          expires_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
        db.flush()
        with pytest.raises(svc.ValidationFailed) as ei:
            svc.oauth_callback(db, "st-net", "code", uid, http=httpx.Client(transport=httpx.MockTransport(down)))
    assert "token endpoint" in ei.value.message
