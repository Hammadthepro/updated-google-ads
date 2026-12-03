"""One-step Google: the internal client endpoint, the lazy import of the sign-in grant, and the "connect all" flow.

Google and the auth service are faked: the grant fetch is monkeypatched, Google's token endpoint is a mock transport, and the
connection test / option lists are stand-ins (their real behaviour is covered in test_integrations_platform / test_mcc_accounts).
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import tenancy
from app.core.config import reset_settings_cache
from app.db.session import session_scope
from app.models import IntegrationConfig, OAuthState, User, Workspace
from app.services import integrations_service as svc
from app.services.saas import google_connect as gc
from app.services.saas import google_signin_import as gsi
from app.services.saas.internal_token import HEADER, internal_token
from tests.conftest import SUPER, Api
from tests.integration.test_saas import _customer

CLIENT_ID = "609437209123-3c3h2iv1ha6mfllumb73gl3vbi4pc78r.apps.googleusercontent.com"
ADS, GA4, SC = (svc.GOOGLE_SCOPES[p][0] for p in ("google_ads", "ga4", "search_console"))
ONE = {"google_ads": "5556667778", "ga4": "properties/42", "search_console": "https://example.com/"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_SECRET", "GOCSPX-test-secret-0123456789")
    reset_settings_cache()
    svc.invalidate()
    monkeypatch.setattr(gsi, "fetch_grant", lambda user_id: None)  # no grant unless a test supplies one
    yield
    monkeypatch.undo()
    with session_scope() as db, tenancy.unscoped():  # the migration downgrade of the next run needs one integration row per provider
        db.query(IntegrationConfig).filter(IntegrationConfig.workspace_id != tenancy.platform_workspace_id(db)).delete()
        db.query(OAuthState).delete()
    reset_settings_cache()
    svc.invalidate()


@pytest.fixture
def fakes(monkeypatch):
    """Connection tests pass, every product offers `items`, selections are recorded instead of calling Google."""
    calls = {"selected": [], "items": {p: [{"value": v, "label": v, "kind": "", "selectable": True}] for p, v in ONE.items()}}

    def fake_test(db, provider, *, http=None, user_id=None, **kw):
        row = svc._row(db, provider)
        row.last_test_ok, row.status = True, "CONNECTED"
        return {"ok": True}

    def fake_options(db, user, provider, http=None):
        return {"provider": provider, "items": calls["items"][provider]}

    real_apply = gc.apply_selection

    def fake_apply(db, user, provider, value, http=None):
        calls["selected"].append((provider, value))
        if provider != "google_ads":  # the Ads choice walks the account hierarchy; the others are plain settings
            real_apply(db, user, provider, value, http=http)

    monkeypatch.setattr(svc, "test_connection", fake_test)
    monkeypatch.setattr(gc, "options", fake_options)
    monkeypatch.setattr(gc, "apply_selection", fake_apply)
    return calls


def _grant(monkeypatch, scopes=(ADS, GA4, SC), refresh="1//0refresh", updated="2026-12-04T10:00:00Z"):
    seen = []

    def fetch(user_id):
        seen.append(user_id)
        return {"found": True, "google_account_id": "g1", "scope": " ".join(["openid", "email", *scopes]), "refresh_token": refresh,
                "access_token": None, "access_token_expires_at": None, "updated_at": updated}
    monkeypatch.setattr(gsi, "fetch_grant", fetch)
    return seen


def _status(email):
    r = Api(email).get("/connect/google")
    assert r.status_code == 200, r.text
    return r.json()


def _by(body):
    return {p["provider"]: p for p in body["products"]}


# --------------------------------------------------------------------------- internal endpoint
def test_internal_google_client_needs_the_token_and_is_not_public_api():
    from app.main import app
    c = TestClient(app)
    assert c.get("/internal/google-client").status_code == 401
    assert c.get("/internal/google-client", headers={HEADER: "0" * 64}).status_code == 401
    r = c.get("/internal/google-client", headers={HEADER: internal_token()})
    assert r.status_code == 200 and r.json() == {"client_id": CLIENT_ID, "client_secret": "GOCSPX-test-secret-0123456789"}
    assert not any(p.startswith("/internal") for p in app.openapi()["paths"])


def test_internal_google_client_is_empty_when_no_client_is_configured(monkeypatch):
    monkeypatch.delenv("GOOGLE_ADS_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_ADS_CLIENT_SECRET")
    reset_settings_cache()
    svc.invalidate()
    from app.main import app
    r = TestClient(app).get("/internal/google-client", headers={HEADER: internal_token()})
    assert r.status_code == 200 and r.json() == {}


def test_sign_in_page_and_admin_follow_the_one_shared_client(monkeypatch):
    """The "Continue with Google" button and the admin overview use the same client as the auth service, not only GOOGLE_CLIENT_ID."""
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    reset_settings_cache()
    assert Api(SUPER).get("/auth/config").json()["google"] is True  # the platform client from the autouse fixture
    assert Api(SUPER).get("/admin/config").json()["google_sign_in"] is True
    monkeypatch.delenv("GOOGLE_ADS_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_ADS_CLIENT_SECRET")
    reset_settings_cache()
    svc.invalidate()
    assert Api(SUPER).get("/auth/config").json()["google"] is False
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)  # only the sign-in fallback pair: still one client for everything
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "GOCSPX-signin-fallback")
    reset_settings_cache()
    svc.invalidate()
    assert Api(SUPER).get("/auth/config").json()["google"] is True
    assert gc.platform_client() == {"client_id": CLIENT_ID, "client_secret": "GOCSPX-signin-fallback"}


# --------------------------------------------------------------------------- sign-in import
def test_sign_in_grant_connects_all_three_products_and_auto_selects_single_items(monkeypatch, fakes):
    email, wid = _customer()
    _grant(monkeypatch)
    body = _status(email)
    assert body["sign_in_import"] == {"imported": ["google_ads", "ga4", "search_console"], "auto_selected": ["google_ads", "ga4", "search_console"]}
    assert {p for p, _ in fakes["selected"]} == set(ONE)
    products = _by(_status(email))
    assert all(p["connected"] for p in products.values())
    with session_scope() as db, tenancy.scope(wid):
        for p in ("google_ads", "ga4", "search_console"):
            row = svc._row(db, p)
            assert row.enabled and svc._secrets(row)["refresh_token"] == "1//0refresh" and "1//0refresh" not in row.secrets_ciphertext
        assert svc._row(db, "ga4").settings["property_id"] == "properties/42"
        assert db.get(Workspace, wid).onboarding["google_signin_grant"] == "2026-12-04T10:00:00Z"


def test_picker_is_left_when_there_are_several_choices(monkeypatch, fakes):
    email, _ = _customer()
    fakes["items"]["ga4"] = [{"value": f"properties/{n}", "label": "p", "kind": "", "selectable": True} for n in (1, 2)]
    fakes["items"]["search_console"] = [{"value": "https://a/", "label": "a", "kind": "", "selectable": True},
                                         {"value": "https://b/", "label": "b", "kind": "", "selectable": False}]  # one selectable only
    _grant(monkeypatch)
    out = _status(email)["sign_in_import"]
    assert out["imported"] == ["google_ads", "ga4", "search_console"] and out["auto_selected"] == ["google_ads", "search_console"]
    assert _by(_status(email))["ga4"]["state"] == "needs_selection"


def test_partial_grant_imports_only_what_was_granted(monkeypatch, fakes):
    email, _ = _customer()
    _grant(monkeypatch, scopes=(ADS,))
    out = _status(email)["sign_in_import"]
    assert out["imported"] == ["google_ads"]
    products = _by(_status(email))
    assert products["google_ads"]["connected"] and not products["ga4"]["connected"] and products["search_console"]["state"] == "not_connected"


def test_grant_without_a_refresh_token_imports_nothing(monkeypatch, fakes):
    email, _ = _customer()
    _grant(monkeypatch, refresh=None)
    assert _status(email)["sign_in_import"] == {"imported": [], "auto_selected": []}
    assert not any(p["connected"] for p in _by(_status(email)).values())


def test_import_is_idempotent_until_the_grant_changes(monkeypatch, fakes):
    email, _ = _customer()
    seen = _grant(monkeypatch)
    assert _status(email)["sign_in_import"]["imported"]
    fakes["selected"].clear()
    again = _status(email)["sign_in_import"]
    assert again == {"imported": [], "auto_selected": []} and fakes["selected"] == []
    Api(email).post("/connect/google/ga4/disconnect")  # disconnected on purpose: the unchanged grant is not re-imported
    assert not _by(_status(email))["ga4"]["connected"]
    _grant(monkeypatch, updated="2026-12-05T10:00:00Z")  # a fresh sign-in changes the grant: ga4 comes back
    assert _status(email)["sign_in_import"]["imported"] == ["ga4"]
    assert seen


def test_platform_workspace_and_users_without_google_connect_are_skipped(monkeypatch, fakes):
    seen = _grant(monkeypatch)
    assert Api(SUPER).get("/connect/google").json()["sign_in_import"] == {"imported": [], "auto_selected": []}
    assert seen == []  # the platform workspace never even asks the auth service
    email, wid = _customer()
    with session_scope() as db, tenancy.scope(wid):
        user = db.query(User).filter(User.email == email).one()
        user.role = "ANALYST"  # no google.connect
        assert gsi.import_grant(db, user) == {"imported": [], "auto_selected": []}
        db.rollback()
    assert seen == []


def test_unreachable_auth_service_never_breaks_status(monkeypatch, fakes):
    email, _ = _customer()
    monkeypatch.undo()  # real fetch_grant against an address nothing listens on
    monkeypatch.setenv("AUTH_INTERNAL_URL", "http://127.0.0.1:9")
    reset_settings_cache()
    body = _status(email)
    assert body["sign_in_import"] == {"imported": [], "auto_selected": []}


# --------------------------------------------------------------------------- connect all
def test_connect_all_start_requests_every_product_scope(fakes):
    email, wid = _customer()
    r = Api(email).post("/connect/google/all/start")
    assert r.status_code == 200, r.text
    url = r.json()["authorization_url"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    q = parse_qs(urlsplit(url).query)
    assert set(q["scope"][0].split()) == {"openid", "email", ADS, GA4, SC}
    with session_scope() as db, tenancy.unscoped():
        assert db.query(OAuthState).filter(OAuthState.state_hash.isnot(None), OAuthState.provider == "ws:all").count() >= 1


def test_connect_all_callback_stores_every_granted_product(monkeypatch, fakes):
    email, wid = _customer()
    api = Api(email)
    state = parse_qs(urlsplit(api.post("/connect/google/all/start").json()["authorization_url"]).query)["state"][0]
    real_client = httpx.Client

    def token(req: httpx.Request) -> httpx.Response:
        assert "oauth2.googleapis.com/token" in str(req.url)
        return httpx.Response(200, json={"access_token": "ya29.x", "refresh_token": "1//0all", "scope": f"openid email {ADS} {GA4}"})
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: real_client(transport=httpx.MockTransport(token)))
    r = api.c.get("/api/v1/integrations/google/callback", params={"state": state, "code": "c"}, follow_redirects=False)
    assert r.status_code in (302, 307) and "oauth=connected" in r.headers["location"] and "provider=all" in r.headers["location"]
    monkeypatch.undo()
    with session_scope() as db, tenancy.scope(wid):
        assert svc._secrets(svc._row(db, "google_ads"))["refresh_token"] == "1//0all"
        assert svc._row(db, "ga4").enabled and svc._row(db, "google_ads").enabled
        assert not svc._secrets(svc._row(db, "search_console"))  # not granted (granular consent)


def test_connect_all_callback_fails_when_nothing_was_granted(monkeypatch, fakes):
    email, _ = _customer()
    api = Api(email)
    state = parse_qs(urlsplit(api.post("/connect/google/all/start").json()["authorization_url"]).query)["state"][0]
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: real_client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"refresh_token": "1//0x", "scope": "openid email"}))))
    r = api.c.get("/api/v1/integrations/google/callback", params={"state": state, "code": "c"}, follow_redirects=False)
    assert "oauth=failed" in r.headers["location"]
