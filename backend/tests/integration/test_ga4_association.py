"""GA4 property per Google Ads account: discovered via the Admin API with GA4's own consent, associated automatically only from a verified Ads-GA4 link,
several links -> the team chooses, none -> 'No matching property', missing consent/scope reported; never guessed from a domain or a
G- measurement ID; Ads monitoring never needs GA4."""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.db.session import session_scope
from app.models import GoogleAdsAccount
from app.services import ga4_association as ga4
from tests.conftest import ADMIN, ANALYST, Api

A1, A2, A3 = "8900000001", "8900000002", "8900000003"
REAL_CLIENT = httpx.Client


def _handler(links: dict[str, list[str]], *, scope=ga4.SCOPE, admin_status=200):
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok", "scope": scope, "expires_in": 3600})
        if req.url.path.endswith("/accountSummaries"):
            if admin_status != 200:
                return httpx.Response(admin_status, json={"error": {"code": admin_status, "message": "Request had insufficient authentication scopes.",
                                                                    "status": "PERMISSION_DENIED"}})
            return httpx.Response(200, json={"accountSummaries": [{"displayName": "Agency GA", "propertySummaries": [
                {"property": f"properties/{pid}", "displayName": f"Site {pid}"} for pid in links]}]})
        if req.url.path.endswith("/googleAdsLinks"):
            pid = req.url.path.split("/")[-2]
            return httpx.Response(200, json={"googleAdsLinks": [{"customerId": c} for c in links.get(pid, [])]})
        return httpx.Response(404)
    return handle


@pytest.fixture
def ga(monkeypatch):
    with session_scope() as db:
        for cid in (A1, A2, A3):
            db.add(GoogleAdsAccount(customer_id=cid, descriptive_name=f"GA test {cid}", status="ENABLED", discovery_state="ACTIVE"))
    state = {"handler": _handler({}), "creds": {"client_id": "c", "client_secret": "s", "refresh_token": "r"}}
    monkeypatch.setattr(ga4, "_credentials", lambda db: dict(state["creds"]))
    monkeypatch.setattr(ga4.httpx, "Client", lambda **kw: REAL_CLIENT(transport=httpx.MockTransport(lambda r: state["handler"](r))))
    yield state
    with session_scope() as db:
        for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id.in_((A1, A2, A3)))):
            db.delete(a)


def _acct(cid):
    with session_scope() as db:
        a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid))
        return a.ga4_property_id, a.ga4_association


def test_a_single_verified_link_is_associated_automatically_and_can_be_confirmed(ga):
    ga["handler"] = _handler({"111": [A1], "222": [], "333": ["8900000999"]})
    api = Api(ADMIN)
    r = api.get(f"/google-ads/accounts/{A1}/ga4").json()
    assert r["status"] == "linked" and [p["property"] for p in r["suggested"]] == ["111"]
    assert _acct(A1) == ("111", "VERIFIED_LINK")  # no manual step for a verified link
    c = api.put(f"/google-ads/accounts/{A1}/ga4", {"property_id": "111"})
    assert c.status_code == 200, c.text
    assert c.json()["linked_in_ga4"] is True and _acct(A1) == ("111", "CONFIRMED")
    assert api.get(f"/google-ads/accounts/{A1}/ga4").json()["status"] == "confirmed"


def test_several_linked_properties_need_a_choice_and_none_is_no_matching_property(ga):
    ga["handler"] = _handler({"111": [A2], "222": [A2], "333": []})
    api = Api(ADMIN)
    r = api.get(f"/google-ads/accounts/{A2}/ga4").json()
    assert r["status"] == "ambiguous" and {p["property"] for p in r["suggested"]} == {"111", "222"} and _acct(A2) == ("", "")
    r = api.get(f"/google-ads/accounts/{A3}/ga4").json()
    assert r["status"] == "no_match" and "No matching property" in r["message"] and r["current"] is None
    assert len(r["properties"]) == 3  # still listed for a manual choice, never auto-selected


def test_never_a_guess_from_a_measurement_id_or_an_invisible_property(ga):
    ga["handler"] = _handler({"111": []})
    api = Api(ADMIN)
    r = api.put(f"/google-ads/accounts/{A3}/ga4", {"property_id": "G-ABC123XYZ"})
    assert r.status_code == 422 and "measurement ID" in r.text
    r = api.put(f"/google-ads/accounts/{A3}/ga4", {"property_id": "999"})
    assert r.status_code == 422 and "not visible" in r.text
    ok = api.put(f"/google-ads/accounts/{A3}/ga4", {"property_id": "properties/111"})
    assert ok.status_code == 200 and ok.json()["linked_in_ga4"] is False and _acct(A3) == ("111", "CONFIRMED")
    assert api.delete(f"/google-ads/accounts/{A3}/ga4").status_code == 200 and _acct(A3) == ("", "")
    assert Api(ANALYST).put(f"/google-ads/accounts/{A3}/ga4", {"property_id": "111"}).status_code == 403


def test_missing_consent_and_missing_scope_are_reported(ga):
    ga["creds"] = {"client_id": "c", "client_secret": "s"}
    r = Api(ADMIN).get(f"/google-ads/accounts/{A1}/ga4").json()
    assert r["status"] == "not_connected" and "GA4 not connected" in r["message"]
    ga["creds"]["refresh_token"] = "r"
    ga["handler"] = _handler({"111": [A1]}, scope="https://www.googleapis.com/auth/adwords")
    assert Api(ADMIN).get(f"/google-ads/accounts/{A1}/ga4").json()["status"] == "scope_missing"
    ga["handler"] = _handler({"111": [A1]}, admin_status=403)
    assert Api(ADMIN).get(f"/google-ads/accounts/{A1}/ga4").json()["status"] == "scope_missing"
    assert _acct(A1) == ("", "")  # nothing guessed while GA4 is unavailable


def test_one_discovery_associates_every_account_and_lists_what_needs_a_choice_or_permission(ga):
    with session_scope() as db:  # a team choice is never replaced by discovery
        db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == A3)).ga4_property_id = "999"
        a3 = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == A3))
        a3.ga4_property_name, a3.ga4_association = "Chosen", "CONFIRMED"
    ga["handler"] = _handler({"111": [A1], "222": [A2], "333": [A2, A3]})
    out = Api(ADMIN).post("/google-ads/ga4/discover", {}).json()
    rows = {r["customer_id"]: r for r in out["accounts"]}
    assert rows[A1]["state"] == "linked" and rows[A1]["property"]["property"] == "111" and _acct(A1) == ("111", "VERIFIED_LINK")
    assert rows[A2]["state"] == "ambiguous" and {c["property"] for c in rows[A2]["candidates"]} == {"222", "333"} and _acct(A2) == ("", "")
    assert rows[A3]["state"] == "confirmed" and _acct(A3) == ("999", "CONFIRMED")
    assert out["properties"] == 3 and out["counts"]["ambiguous"] >= 1
    # the choice for an ambiguous account is made once and kept
    assert Api(ADMIN).put(f"/google-ads/accounts/{A2}/ga4", {"property_id": "333"}).status_code == 200
    again = Api(ADMIN).post("/google-ads/ga4/discover", {}).json()
    assert {r["customer_id"]: r for r in again["accounts"]}[A2]["state"] == "confirmed" and _acct(A2) == ("333", "CONFIRMED")
    cov = Api(ANALYST).get("/google-ads/ga4/coverage").json()
    assert {r["customer_id"]: r["state"] for r in cov["accounts"]}[A1] == "linked"
    # without GA4 consent: listed as not connected, nothing guessed
    ga["creds"] = {"client_id": "c", "client_secret": "s"}
    out = Api(ADMIN).post("/google-ads/ga4/discover", {}).json()
    assert out["discovery_status"] == "not_connected"


def test_switching_clients_selects_each_clients_account_and_ga4_property(ga):
    from app.models import Business, Client
    ga["handler"] = _handler({"111": [A1], "222": [A2]})
    ids = []
    with session_scope() as db:
        for cid_ in (A1, A2):
            c = Client(name=f"GA client {cid_}", owner_contact="o@x.example")
            db.add(c)
            db.flush()
            b = Business(client_id=c.id, name=f"GA client {cid_}", website_url="https://x.example/")
            db.add(b)
            db.flush()
            db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid_)).client_id = c.id
            ids.append(b.id)
    Api(ADMIN).post("/google-ads/ga4/discover", {})
    api = Api(ADMIN)
    one, two = (api.get(f"/businesses/{i}/accounts-context").json() for i in ids)
    assert one["google_ads"]["customer_id"] == A1 and one["ga4"]["property"]["property"] == "111"
    assert two["google_ads"]["customer_id"] == A2 and two["ga4"]["property"]["property"] == "222"
    assert api.get(f"/businesses/{ids[0]}/accounts-context").json()["google_ads"]["customer_id"] == A1  # nothing global changed
    with session_scope() as db:
        for cid_ in (A1, A2):
            db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid_)).client_id = None


def test_a_disabled_admin_api_is_its_own_ga4_blocker_and_never_blocks_ads_work(ga):
    def disabled(req):
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok", "scope": ga4.SCOPE})
        return httpx.Response(403, json={"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "Google Analytics Admin API has not been "
                                                   "used in project 123 before or it is disabled.", "details": [{"reason": "SERVICE_DISABLED"}]}})
    ga["handler"] = disabled
    out = Api(ADMIN).post("/google-ads/ga4/discover", {}).json()
    assert out["discovery_status"] == "api_disabled" and "analyticsadmin.googleapis.com" in out["discovery_message"]
    assert "do not need GA4" in out["discovery_message"] and _acct(A1) == ("", "")
