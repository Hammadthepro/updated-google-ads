"""Keyword Planner research runs under the client's advertiser account automatically (manager as login customer), per request:
single link -> automatic; several -> the team chooses (saved); none -> missing with options (or the workspace fallback); a manual ID never
silently overrides the client's context; the choice is request-scoped and never changes the deployment link or another user's research."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.session import session_scope
from app.models import Business, Client, GoogleAdsAccount
from app.services import integrations_service as isvc
from app.services import research_customer as rcs
from tests.conftest import ADMIN, ANALYST, Api


@pytest.fixture
def world():
    with session_scope() as db:
        c = Client(name="Research Co", owner_contact="o@x.example")
        db.add(c)
        db.flush()
        b = Business(client_id=c.id, name="Research Co", website_url="https://research.example/")
        db.add(b)
        made = []
        for i, (cid, st) in enumerate((("8800000001", "ENABLED"), ("8800000002", "ENABLED"), ("8800000003", "CANCELED"))):
            a = GoogleAdsAccount(customer_id=cid, descriptive_name=f"Research acct {i}", status=st, login_customer_id="1000000000",
                                 discovery_state="ACTIVE")
            db.add(a)
            made.append(cid)
        db.flush()
        ids = (c.id, b.id)
    row_before = None
    with session_scope() as db:
        r = isvc._row(db, "keyword_planner")
        row_before = dict(r.settings or {}) if r else {}
        if r:
            r.settings = {}
    isvc.invalidate()
    yield ids
    with session_scope() as db:
        for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id.in_(made))):
            db.delete(a)
        r = isvc._row(db, "keyword_planner")
        if r:
            r.settings = row_before
    isvc.invalidate()


def _link(cid, client_id):
    with session_scope() as db:
        db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid)).client_id = client_id


def test_no_link_is_missing_with_options_and_never_a_guessed_account(world):
    _client, bid = world
    with session_scope() as db:
        r = rcs.resolve(db, db.get(Business, bid))
    assert r["status"] == "missing" and r["customer_id"] is None and "link one" in r["message"]


def test_a_single_linked_account_is_used_automatically_with_its_manager_as_login(world):
    client_id, bid = world
    _link("8800000001", client_id)
    _link("8800000003", client_id)  # canceled: never a research account
    with session_scope() as db:
        r = rcs.resolve(db, db.get(Business, bid))
    assert r["status"] == "resolved" and r["customer_id"] == "8800000001" and r["login_customer_id"] == "1000000000" and r["source"] == "client_link"


def test_several_accounts_need_a_team_choice_which_is_saved_and_reused(world):
    client_id, bid = world
    _link("8800000001", client_id)
    _link("8800000002", client_id)
    api = Api(ADMIN)
    r = api.get(f"/businesses/{bid}/research-customer").json()
    assert r["status"] == "ambiguous" and {c["customer_id"] for c in r["candidates"]} == {"8800000001", "8800000002"}
    saved = api.put(f"/businesses/{bid}/research-customer", {"customer_id": "880-000-0002"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["customer_id"] == "8800000002" and saved.json()["source"] == "saved_association"
    with session_scope() as db:
        assert db.get(Business, bid).research_customer_id == "8800000002"
        assert db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == "8800000002")).client_id == client_id  # link unchanged


def test_a_manual_id_never_silently_overrides_the_client_context(world):
    client_id, bid = world
    _link("8800000001", client_id)
    with session_scope() as db:
        b = db.get(Business, bid)
        conflict = rcs.resolve(db, b, requested="8800000002")
        assert conflict["status"] == "conflict" and "not linked to this client" in conflict["message"]
        ok = rcs.resolve(db, b, requested="8800000002", confirm_override=True)
        assert ok["status"] == "resolved" and ok["customer_id"] == "8800000002" and ok["source"] == "selected_for_this_request"
        assert rcs.resolve(db, b)["customer_id"] == "8800000001"  # the next request is back to the client's account (request-scoped)
        assert rcs.resolve(db, b, requested="1000000000")["status"] == "invalid"  # a manager is not an advertiser
    r = Api(ADMIN).put(f"/businesses/{bid}/research-customer", {"customer_id": "8800000002"})
    assert r.status_code == 409 and "Confirm" in r.text
    assert Api(ANALYST).put(f"/businesses/{bid}/research-customer", {"customer_id": "8800000001"}).status_code == 403


def test_the_workspace_fallback_applies_only_without_a_linked_account(world):
    client_id, bid = world
    with session_scope() as db:
        isvc.save(db, "keyword_planner", settings={"research_customer_id": "8800000002"}, secrets={}, user_id=None)
    isvc.invalidate()
    with session_scope() as db:
        assert rcs.resolve(db, db.get(Business, bid))["source"] == "workspace_research_customer"
    _link("8800000001", client_id)
    with session_scope() as db:
        assert rcs.resolve(db, db.get(Business, bid))["customer_id"] == "8800000001"


def test_research_calls_keyword_planner_with_the_resolved_advertiser(world, monkeypatch):
    from app.adapters import registry
    from app.services import audits
    client_id, bid = world
    _link("8800000001", client_id)
    seen = []

    class Spy:
        name, source = "Spy", "LIVE"

        def generate_ideas(self, customer_id, seeds, **kw):
            seen.append(customer_id)
            return []
    registry.override("keyword_research", Spy())
    try:
        with session_scope() as db:
            ctx = audits.build_context(db, db.get(Business, bid))
            ctx["services"] = [{"name": "Drain Cleaning", "landing_page_url": ""}]
            out = audits.keyword_research(db, ctx, {}, {}, None)
        assert seen and set(seen) == {"8800000001"}
        assert out["keyword_planner"]["customer"]["source"] == "client_link"
    finally:
        registry.clear_overrides()
        from tests.conftest import install_fakes
        install_fakes()


# ------------------------------------------------------------------ Keyword Planner as a capability of the existing Google Ads connection
def test_keyword_planner_is_tested_for_the_clients_actual_advertiser_with_the_existing_credentials(world, monkeypatch):
    import httpx

    from app.services import integrations_service as svc
    from tests.conftest import SUPER
    from tests.integration.test_integrations_platform import _save_ads
    client_id, bid = world
    _link("8800000002", client_id)
    urls, mode = [], {"deny": False}
    real = httpx.Client

    def handler(req):
        if "oauth2.googleapis.com" in str(req.url):
            return httpx.Response(200, json={"access_token": "t", "scope": "adwords"})
        urls.append((str(req.url), req.headers.get("login-customer-id")))
        if mode["deny"] and str(req.url).endswith("/googleAds:search"):
            return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "no",
                                                       "details": [{"errors": [{"errorCode": {"authorizationError": "USER_PERMISSION_DENIED"}}]}]}})
        return httpx.Response(200, json={"results": [{"text": "plumber"}]})
    monkeypatch.setattr(svc.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    with session_scope() as db:
        _save_ads(db)
    sup = Api(SUPER)
    before = sup.get(f"/google-ads/keyword-planner?business_id={bid}").json()
    assert before["advertiser"]["customer_id"] == "8800000002" and before["status"] in ("not_tested", "available", "restricted", "failed")
    r = sup.post("/google-ads/keyword-planner/test", {"business_id": bid}).json()
    assert r["status"] == "available" and r["tested"]["customer_id"] == "8800000002" and r["tested_other_account"] is False
    assert any(u.endswith("/customers/8800000002:generateKeywordIdeas") and login == "1000000000" for u, login in urls)
    with session_scope() as db:  # the test never saved the advertiser as a setting
        assert not (svc._row(db, "keyword_planner").settings or {}).get("test_customer_id")
    mode["deny"] = True
    r = sup.post("/google-ads/keyword-planner/test", {"business_id": bid}).json()
    assert r["status"] == "restricted" and r["reason"].startswith("Account access") and "8800000002" in r["reason"]
    assert Api(ANALYST).post("/google-ads/keyword-planner/test", {"business_id": bid}).status_code == 403
