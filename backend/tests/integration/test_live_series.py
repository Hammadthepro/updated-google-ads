"""Daily performance series for the Overview and Monitoring charts: totals per day, spend kept per currency, never summed across."""
from __future__ import annotations

import uuid
from datetime import timedelta

from app.core import clock
from app.db.session import session_scope
from app.models import Campaign, GoogleAdsAccount, PerformanceSnapshot
from tests.conftest import ADMIN, Api
from tests.integration.test_budget_currency import _client, _link_account, fx  # noqa: F401 - fx: the fake exchange-rate adapter


def _camp_with_days(cid: str, bid: str, aid: str, name: str, days: dict[int, tuple[int, float, float]]) -> str:
    """days: {days_ago: (clicks, cost, conversions)}"""
    with session_scope() as db:
        ext = uuid.uuid4().hex[:10]
        c = Campaign(google_ads_account_id=aid, business_id=bid, client_id=cid, external_id=ext, name=name)
        db.add(c)
        acct = db.get(GoogleAdsAccount, aid)
        for ago, (clicks, cost, conv) in days.items():
            db.add(PerformanceSnapshot(workspace_id=acct.workspace_id, google_ads_account_id=aid, client_id=cid, level="CAMPAIGN",
                                       entity_external_id=ext, date=clock.today() - timedelta(days=ago), impressions=clicks * 10,
                                       clicks=clicks, cost_micros=int(cost * 1e6), conversions=conv, source_type="MOCK"))
        db.flush()
        return c.id


def test_client_series_totals_per_day_and_per_campaign():
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Series {uuid.uuid4().hex[:6]}", budget=0)
    aid = _link_account(admin, cid, "USD")
    _camp_with_days(cid, bid, aid, "A", {1: (10, 20.0, 1.0), 2: (5, 10.0, 0.0)})
    _camp_with_days(cid, bid, aid, "B", {1: (4, 8.0, 2.0)})
    r = admin.get(f"/monitor/{cid}/series?days=7")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["currency"] == "USD" and d["days"] == 7 and d["last_synced"]
    by_date = {x["date"]: x for x in d["totals"]}
    assert len(d["totals"]) == 7  # every day of the window, including days with no activity
    y = by_date[(clock.today() - timedelta(days=1)).isoformat()]
    assert (y["clicks"], y["cost"], y["conversions"], y["impressions"]) == (14, 28.0, 3.0, 140)
    assert by_date[(clock.today() - timedelta(days=3)).isoformat()]["clicks"] == 0
    names = [c["name"] for c in d["campaigns"]]
    assert names == ["A", "B"]  # largest spend first
    assert sum(x["cost"] for x in d["campaigns"][0]["points"]) == 30.0


def test_overview_series_keeps_spend_per_currency():
    admin = Api(ADMIN)
    c1, b1 = _client(admin, f"Ser USD {uuid.uuid4().hex[:6]}", budget=0)
    c2, b2 = _client(admin, f"Ser PKR {uuid.uuid4().hex[:6]}", budget=0)
    a1, a2 = _link_account(admin, c1, "USD"), _link_account(admin, c2, "PKR")
    _camp_with_days(c1, b1, a1, "U", {1: (10, 20.0, 1.0)})
    _camp_with_days(c2, b2, a2, "P", {1: (6, 5600.0, 2.0)})
    d = admin.get("/dashboard/series?days=7").json()
    day = (clock.today() - timedelta(days=1)).isoformat()
    spend = {s["currency"]: {p["date"]: p["cost"] for p in s["points"]} for s in d["spend"]}
    assert spend["USD"][day] >= 20.0 and spend["PKR"][day] >= 5600.0
    tot = {p["date"]: p for p in d["totals"]}[day]
    assert tot["clicks"] >= 16 and tot["conversions"] >= 3.0 and "cost" not in tot  # spend is never summed across currencies


def test_dashboard_rows_carry_the_client_currency():
    admin = Api(ADMIN)
    cid, _ = _client(admin, f"Dash cur {uuid.uuid4().hex[:6]}", budget=0)
    _link_account(admin, cid, "PKR")
    row = next(c for c in admin.get("/dashboard").json()["clients"] if c["client_id"] == cid)
    assert row["currency"] == "PKR"
