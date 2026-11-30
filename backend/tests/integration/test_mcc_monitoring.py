"""MCC monitoring: a manager with 23 advertiser accounts (one under a nested manager, one canceled), none linked to an internal client,
all monitorable; per-account sync status; partial failures isolated; no-data accounts; no GA4 / write permission needed; idempotent
sync; per-currency totals."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.adapters import registry
from app.db.session import session_scope
from app.models import GoogleAdsAccount, MockCustomer, MockFailureInjection, PerformanceSnapshot
from app.services import account_monitoring, mcc_service
from tests.conftest import ANALYST, SUPER, Api, inject

ROOT, SUB = "7000000000", "7100000000"
CHILDREN = [f"70000000{i:02d}" for i in range(1, 22)]           # 21 advertisers directly under the root
NESTED = ["7100000001", "7100000002"]                            # 2 advertisers under the nested manager -> 23 in total
CANCELED, DENIED, AUTHFAIL = CHILDREN[0], CHILDREN[1], CHILDREN[2]
ALL = [ROOT, SUB, *CHILDREN, *NESTED]


@pytest.fixture
def big_mcc():
    with session_scope() as db:
        ws = mcc_service.default_workspace(db)
        before = (ws.google_ads_manager_customer_id, ws.google_ads_manager_name, ws.discovery_status, ws.discovery_message, ws.accounts_discovered_at)
        db.add(MockCustomer(customer_id=ROOT, descriptive_name="Agency MCC", is_manager=True))
        db.add(MockCustomer(customer_id=SUB, descriptive_name="Regional MCC", is_manager=True, manager_customer_id=ROOT))
        for i, c in enumerate(CHILDREN):
            db.add(MockCustomer(customer_id=c, descriptive_name=f"Advertiser {i + 1:02d}", manager_customer_id=ROOT,
                                currency_code="EUR" if i == 20 else "USD", time_zone="Europe/Berlin" if i == 20 else "America/New_York"))
        for i, c in enumerate(NESTED):
            db.add(MockCustomer(customer_id=c, descriptive_name=f"Nested advertiser {i + 1}", manager_customer_id=SUB))
        ws.google_ads_manager_customer_id, ws.google_ads_manager_name = ROOT, "Agency MCC"
    ads = registry.get("google_ads")
    ads._knobs()
    ads.status_overrides[CANCELED] = "CANCELED"
    with session_scope() as db:
        out = mcc_service.discover(db, None)
    yield out
    ads.status_overrides.pop(CANCELED, None)
    with session_scope() as db:
        ids = [a.id for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id.in_(ALL)))]
        db.execute(delete(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id.in_(ids or ["x"])))
        from app.models import Campaign
        db.execute(delete(Campaign).where(Campaign.google_ads_account_id.in_(ids or ["x"])))
        db.execute(delete(GoogleAdsAccount).where(GoogleAdsAccount.customer_id.in_(ALL)))
        db.execute(delete(MockCustomer).where(MockCustomer.customer_id.in_(ALL)))
        db.execute(delete(MockFailureInjection).where(MockFailureInjection.entity.in_(ALL)))
        ws = mcc_service.default_workspace(db)
        (ws.google_ads_manager_customer_id, ws.google_ads_manager_name, ws.discovery_status, ws.discovery_message, ws.accounts_discovered_at) = before
    with session_scope() as db:
        mcc_service.discover(db, None)  # the seeded manager's accounts back to ACTIVE


def _row(ov, cid):
    return next(r for r in ov["accounts"] if r["customer_id"] == cid)


def test_23_unlinked_advertisers_are_monitoring_entities_and_sync_with_isolated_failures(big_mcc):
    inject("google_ads", "permission_denied", method="get_customer", entity=DENIED, times=-1)
    inject("google_ads", "auth_failure", method="get_customer", entity=AUTHFAIL, times=-1)
    sup = Api(SUPER)
    ov = sup.get("/monitor/accounts?per_page=200").json()
    ours = [r for r in ov["accounts"] if r["customer_id"] in CHILDREN + NESTED]
    assert len(ours) == 23 and all(r["client_id"] is None for r in ours)  # no internal client needed
    assert not any(r["customer_id"] in (ROOT, SUB) for r in ov["accounts"])  # managers are not advertiser rows
    assert {r["customer_id"] for r in ours if r["level"] == 2} == set(NESTED)  # nested manager's advertisers discovered
    canceled = _row(ov, CANCELED)
    assert canceled["eligible"] is False and "CANCELED" in canceled["not_eligible_reason"] and canceled["state"] == "not_eligible"
    assert all(r["state"] == "not_synced" for r in ours if r["customer_id"] != CANCELED)
    r = sup.post("/monitor/accounts/sync?sync=true", {"customer_ids": CHILDREN + NESTED})
    assert r.status_code == 200, r.text
    ov = sup.get("/monitor/accounts?per_page=200").json()
    assert _row(ov, DENIED)["sync_status"] == "ACCESS_DENIED" and _row(ov, DENIED)["state"] == "access_denied"
    assert _row(ov, AUTHFAIL)["sync_status"] == "AUTH_FAILED" and _row(ov, AUTHFAIL)["sync_error"]
    assert _row(ov, CANCELED)["sync_status"] == "SKIPPED"
    healthy = [r for r in ov["accounts"] if r["customer_id"] in CHILDREN[3:] + NESTED]
    assert len(healthy) == 20 and all(r["sync_status"] == "NO_DATA" and r["state"] == "no_metrics" and r["last_synced_at"] for r in healthy)
    assert ov["counts"]["failed"] >= 2 and ov["counts"]["synced"] >= 20  # one account's failure did not hide the others


def test_sync_is_idempotent_and_needs_neither_ga4_nor_write_permission(big_mcc):
    a = CHILDREN[5]
    with session_scope() as db:
        acct = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == a))
        assert acct.writes_allowed is False and not acct.ga4_property_id
        first = account_monitoring.sync_account(db, acct)
        n1 = db.query(GoogleAdsAccount).count()
        second = account_monitoring.sync_account(db, acct)
        assert first["status"] == second["status"] == "NO_DATA" and db.query(GoogleAdsAccount).count() == n1
    with session_scope() as db:  # a refresh never duplicates accounts and keeps a link and the sync outcome
        acct = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == a))
        acct.monitoring_enabled = True
        mcc_service.discover(db, None)
        assert db.query(GoogleAdsAccount).filter(GoogleAdsAccount.customer_id == a).count() == 1
        assert db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == a)).sync_status == "NO_DATA"


def test_overview_states_filters_currencies_and_access(big_mcc):
    sup = Api(SUPER)
    ov = sup.get("/monitor/accounts?per_page=200").json()
    assert ov["manager"]["customer_id"] == ROOT and ov["counts"]["discovered"] >= 23 and ov["state"] in ("not_synced", "partial_failure", "ok", "no_metrics")
    assert sup.get("/monitor/accounts?q=nested").json()["total"] == 2
    assert sup.get(f"/monitor/accounts?q={CHILDREN[20]}").json()["accounts"][0]["currency"] == "EUR"
    assert all(r["client_id"] is None for r in sup.get("/monitor/accounts?state=unlinked&per_page=200").json()["accounts"])
    page = sup.get("/monitor/accounts?per_page=5&page=2").json()
    assert len(page["accounts"]) == 5 and page["page"] == 2
    # spend in different currencies is never summed into one number
    with session_scope() as db:
        usd = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == CHILDREN[10]))
        eur = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == CHILDREN[20]))
        from app.core import clock
        d = clock.today() - __import__("datetime").timedelta(days=2)
        for acct, cost in ((usd, 10_000_000), (eur, 20_000_000)):
            db.add(PerformanceSnapshot(google_ads_account_id=acct.id, level="CAMPAIGN", entity_external_id=f"c{acct.customer_id}", date=d,
                                       impressions=100, clicks=10, cost_micros=cost, conversions=1, source_type="MOCK"))
            acct.sync_status = "OK"
    ov = sup.get("/monitor/accounts?per_page=200").json()
    cur = {t["currency"]: t for t in ov["totals_by_currency"]}
    assert ov["mixed_currencies"] and cur["EUR"]["cost"] == 20.0 and cur["USD"]["cost"] >= 10.0
    assert _row(ov, CHILDREN[20])["state"] == "ok" and "attribution" in ov["attribution_note"]
    detail = sup.get(f"/monitor/accounts/{CHILDREN[20]}").json()
    assert detail["currency"] == "EUR" and detail["time_zone"] == "Europe/Berlin"
    with_data = [d for d in detail["series"] if d["has_data"]]
    assert [d["cost"] for d in with_data] == [20.0] and len(detail["series"]) == 30  # every day present; no-data days are None, not 0
    assert all(d["cost"] is None for d in detail["series"] if not d["has_data"])
    assert detail["kpis"]["cost"] == 20.0 and detail["kpis"]["cpa"] == 20.0 and detail["kpis"]["avg_cpc"] == 2.0
    # non-admin users only see accounts linked to their clients
    assert not any(r["customer_id"] in CHILDREN for r in Api(ANALYST).get("/monitor/accounts?per_page=200").json()["accounts"])
    assert Api(ANALYST).get(f"/monitor/accounts/{CHILDREN[3]}").status_code == 404


def test_the_daily_job_syncs_unlinked_eligible_accounts(big_mcc):
    from app.services import monitoring
    with session_scope() as db:
        out = monitoring.run_daily_all(db)
    assert out[CHILDREN[7]]["status"] == "NO_DATA" and out[CANCELED]["status"] == "SKIPPED" and out[NESTED[0]]["status"] == "NO_DATA"


def test_one_account_management_list_with_link_monitoring_ga4_and_write_columns(big_mcc):
    from app.models import Client
    with session_scope() as db:
        c = Client(name="Linked Dental Co", owner_contact="o@x.example")
        db.add(c)
        db.flush()
        a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == CHILDREN[4]))
        a.client_id, a.ga4_property_id, a.ga4_property_name, a.ga4_association = c.id, "123", "Dental site", "CONFIRMED"
        cid = c.id
    try:
        sup = Api(SUPER)
        out = sup.get("/google-ads/accounts?limit=500").json()
        assert out["oauth"]["status"] and out["manager_customer_id"] == ROOT
        mine = [r for r in out["items"] if r["customer_id"] in CHILDREN + NESTED]
        assert len(mine) == 23 and not any(r["customer_id"] in (ROOT, SUB) for r in out["items"])
        row = next(r for r in mine if r["customer_id"] == CHILDREN[4])
        assert row["client_name"] == "Linked Dental Co" and row["ga4"] == {"property_id": "123", "property_name": "Dental site", "association": "CONFIRMED"}
        assert row["writes_allowed"] is False and row["monitoring"]["state"] == "not_synced"
        canceled = next(r for r in mine if r["customer_id"] == CANCELED)
        assert canceled["monitoring"]["state"] == "not_eligible" and "CANCELED" in canceled["monitoring"]["reason"]
        assert [r["customer_id"] for r in sup.get("/google-ads/accounts?q=dental co").json()["items"]] == [CHILDREN[4]]  # by client name
        assert sup.get(f"/google-ads/accounts?q={CHILDREN[4][:3]}-{CHILDREN[4][3:6]}-{CHILDREN[4][6:]}").json()["items"][0]["customer_id"] == CHILDREN[4]
        assert all(r["client_id"] for r in sup.get("/google-ads/accounts?linked=linked&limit=500").json()["items"])
        assert CANCELED in [r["customer_id"] for r in sup.get("/google-ads/accounts?monitoring=not_eligible&limit=500").json()["items"]]
        desc = sup.get("/google-ads/accounts?sort=customer_id&direction=desc&limit=500").json()["items"]
        assert [r["customer_id"] for r in desc] == sorted((r["customer_id"] for r in desc), reverse=True)
        page = sup.get("/google-ads/accounts?limit=5&offset=5").json()
        assert len(page["items"]) == 5 and page["total"] >= 23
    finally:
        with session_scope() as db:
            db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == CHILDREN[4])).client_id = None
            db.delete(db.get(Client, cid))


def test_mcc_report_covers_every_eligible_account_including_unlinked_and_confirms_writes_disabled(big_mcc, monkeypatch):
    from app.core.config import get_settings
    from app.services import mcc_verification, settings_service
    monkeypatch.setattr(get_settings(), "GOOGLE_ADS_WRITES_ENABLED", False)
    with session_scope() as db:  # a known write state (other tests may leave it changed); restored below
        saved = {k: settings_service.get_value(k, None, db) for k in ("operating_mode", "real_writes_authorized")}
        settings_service.set_value(db, "operating_mode", "read_only", None)
        settings_service.set_value(db, "real_writes_authorized", False, None)
    try:
        _report_checks(mcc_verification, settings_service)
    finally:
        with session_scope() as db:
            for k, v in saved.items():  # back to the previous value, or the safe default when there was none
                settings_service.set_value(db, k, v if v is not None else {"operating_mode": "read_only", "real_writes_authorized": False}[k], None)


def _report_checks(mcc_verification, settings_service):
    with session_scope() as db:
        before = mcc_verification.report(db)
    ours = {r["customer_id"]: r for r in before["accounts"] if r["customer_id"] in CHILDREN + NESTED}
    assert len(ours) == 23 and not any(r["linked_client"] for r in ours.values()) and ours[CANCELED]["eligible"] is False
    with session_scope() as db:
        rep = mcc_verification.report(db, sync=True)
    checks = {c["check"]: c for c in rep["checks"]}
    assert checks["every eligible account has been synced at least once"]["ok"]
    assert checks["unlinked eligible accounts are monitored too"]["ok"] and checks["Google Ads writes stay disabled"]["ok"]
    assert all(r["sync_status"] in ("OK", "NO_DATA") for r in rep["accounts"] if r["customer_id"] in CHILDREN[3:] + NESTED)
    with session_scope() as db:  # the check reports the real state: authorizing writes makes it fail
        settings_service.set_value(db, "real_writes_authorized", True, None)
    with session_scope() as db:
        assert not {c["check"]: c for c in mcc_verification.report(db)["checks"]}["Google Ads writes stay disabled"]["ok"]


def test_a_supplementary_read_failure_is_partial_and_a_request_error_is_not_called_an_access_problem(big_mcc):
    inject("google_ads", "invalid_input", method="get_change_events", entity=CHILDREN[4], times=-1)
    inject("google_ads", "invalid_input", method="get_customer", entity=CHILDREN[5], times=-1)
    sup = Api(SUPER)
    assert sup.post("/monitor/accounts/sync?sync=true", {"customer_ids": CHILDREN[3:8]}).status_code == 200
    ov = sup.get("/monitor/accounts?per_page=200").json()
    partial, failed = _row(ov, CHILDREN[4]), _row(ov, CHILDREN[5])
    assert partial["sync_status"] == "PARTIAL" and "change history" in partial["sync_error"] and partial["last_synced_at"]
    assert failed["sync_status"] == "FAILED" and failed["state"] == "sync_failed"  # a rejected request, not "no API access"
    assert failed["sync_error"]  # the adapter's own message (the real adapter adds Google's code and the request context)
    assert all(_row(ov, c)["sync_status"] in ("OK", "NO_DATA") for c in (CHILDREN[3], CHILDREN[6], CHILDREN[7]))  # isolated


def test_agency_kpis_compare_periods_per_currency_and_the_client_view_has_an_empty_state(big_mcc):
    from datetime import timedelta

    from app.core import clock
    usd_id, eur_id = CHILDREN[10], CHILDREN[20]
    with session_scope() as db:
        usd = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == usd_id))
        eur = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == eur_id))
        y = clock.today() - timedelta(days=2)
        rows = [(usd, y, 100, 10, 50_000_000, 2, 500.0), (usd, y - timedelta(days=7), 100, 10, 25_000_000, 1, None),  # this week / last week
                (eur, y, 50, 5, 30_000_000, 0, None)]
        for acct, d, imp, clk, cost, conv, val in rows:
            db.add(PerformanceSnapshot(google_ads_account_id=acct.id, level="CAMPAIGN", entity_external_id=f"k{acct.customer_id}", date=d,
                                       impressions=imp, clicks=clk, cost_micros=cost, conversions=conv, conversion_value=val, source_type="MOCK"))
        for acct in (usd, eur):
            acct.sync_status = "OK"
    sup = Api(SUPER)
    ov = sup.get("/monitor/accounts?per_page=200&days=7").json()
    k = {x["currency"]: x for x in ov["kpis_by_currency"]}
    assert set(k) >= {"USD", "EUR"} and k["EUR"]["cost"] == 30.0  # never summed across currencies
    assert k["USD"]["ctr"] and k["USD"]["avg_cpc"] and k["USD"]["previous"] and "cost" in k["USD"]["change"]  # USD includes seeded accounts
    assert k["EUR"]["cpa"] is None  # no conversions: no CPA, not zero
    assert len(ov["series_by_currency"]["USD"]) == 7 and ov["period"]["previous"]["end"] < ov["period"]["start"]
    assert any(a["customer_id"] == eur_id and "without conversions" in a["reason"] for a in ov["attention"])
    assert sup.get("/monitor/accounts?days=90").json()["period"]["days"] == 90
    d = sup.get(f"/monitor/accounts/{usd_id}?days=7").json()
    assert d["empty_state"] == "no_campaigns" and d["kpis"]["cost"] == 50.0 and d["change"]["cost"] == 1.0  # vs the previous 7 days
    assert d["kpis"]["ctr"] == 0.1 and d["kpis"]["avg_cpc"] == 5.0 and d["kpis"]["cpa"] == 25.0 and d["kpis"]["conversion_value"] == 500.0
    assert d["tracking"]["status"] in ("none", "not_read", "no_primary") and any("conversion" in x["text"] for x in d["alerts"])
