"""Monitoring sync persistence against PostgreSQL (live regressions of 2026-11-24).

FMD Cabinets: `UniqueViolation performance_snapshots_level_entity_external_id_date_source_type` — keyword criterion ids repeat across ad
groups and advertisers, and the unique key had no account. Napollo: one failing read made the whole sync fail with a bare message, then
the page said "This account has no campaigns". These tests use a scripted adapter on top of the installed fake, so the rows (duplicates,
shared keyword ids, failures) are exactly the ones that broke."""
from __future__ import annotations

import threading
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, func, select

from app.adapters import registry
from app.adapters.base import InvalidInput
from app.core import clock
from app.db.session import session_scope
from app.models import Campaign, GoogleAdsAccount, JobRun, PerformanceSnapshot
from app.services import account_monitoring, monitoring
from tests.conftest import SUPER, Api

A1, A2 = "8800000001", "8800000002"


@pytest.fixture
def accounts():
    with session_scope() as db:
        for cid in (A1, A2):
            db.add(GoogleAdsAccount(customer_id=cid, descriptive_name=f"Sync test {cid}", status="ENABLED", currency_code="USD",
                                    time_zone="America/Los_Angeles", discovery_state="ACTIVE", integration_mode="MOCK"))
    yield
    with session_scope() as db:
        ids = [a.id for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id.in_([A1, A2])))]
        db.execute(delete(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id.in_(ids)))
        db.execute(delete(Campaign).where(Campaign.google_ads_account_id.in_(ids)))
        db.execute(delete(GoogleAdsAccount).where(GoogleAdsAccount.id.in_(ids)))


class Script:
    """What the advertiser returns: two campaigns, an ad group pair sharing keyword criterion 555 (as Google does), daily metrics."""

    def __init__(self, cost: int = 1_000_000, fail: dict | None = None, dupes: bool = True):
        self.cost, self.fail, self.dupes = cost, fail or {}, dupes

    def _maybe(self, op: str):
        if op in self.fail:
            raise InvalidInput("Google Ads rejected the request: query_error.UNRECOGNIZED_FIELD — Unrecognized field", adapter="script",
                               details={"code": "UNRECOGNIZED_FIELD", "operation": self.fail[op],
                                        "google_ads": {"errors": [{"code": "query_error.UNRECOGNIZED_FIELD", "message": "Unrecognized field",
                                                                   "field_path": "", "trigger": "campaign.foo"}],
                                                       "request_id": "REQ-123", "grpc_status": "INVALID_ARGUMENT"},
                                        "request": {"customer_id": "x", "login_customer_id": "7000000000", "resource": "campaign",
                                                    "query": "SELECT campaign.foo FROM campaign"}})

    def install(self, monkeypatch):
        ads = registry.get("google_ads")
        monkeypatch.setattr(ads, "get_customer", lambda cid: {"customer_id": cid, "auto_tagging_enabled": True})

        def list_resources(cid, rtype, parent=None, label=None):
            self._maybe(rtype)
            if rtype == "campaign":
                return [{"id": i, "resource_name": f"customers/{cid}/campaigns/{i}", "name": f"Campaign {i}", "status": "ENABLED",
                         "advertising_channel_type": "SEARCH", "campaign_budget": f"customers/{cid}/campaignBudgets/{i}"} for i in ("11", "12")]
            if rtype == "campaign_budget":
                return [{"resource_name": f"customers/{cid}/campaignBudgets/{i}", "amount_micros": "50000000"} for i in ("11", "12")]
            return []
        monkeypatch.setattr(ads, "list_resources", list_resources)
        monkeypatch.setattr(ads, "list_campaigns", lambda cid: list_resources(cid, "campaign"))
        monkeypatch.setattr(ads, "list_ads", lambda cid, p=None: list_resources(cid, "ad_group_ad"))
        monkeypatch.setattr(ads, "list_ad_groups", lambda cid, p=None: list_resources(cid, "ad_group"))
        monkeypatch.setattr(ads, "list_campaign_criteria", lambda cid, p=None: list_resources(cid, "campaign_criterion"))
        monkeypatch.setattr(ads, "list_conversion_actions", lambda cid: list_resources(cid, "conversion_action"))

        def get_metrics(cid, start, end, level="CAMPAIGN"):
            self._maybe(f"metrics:{level}")
            out, d = [], start
            while d <= end:
                ents = {"CAMPAIGN": [("11", "11"), ("12", "12")], "AD_GROUP": [("21", "11"), ("22", "12")],
                        "KEYWORD": [("21~555", "11"), ("22~555", "12")], "AD": [("21~9", "11")]}[level]
                for e, c in ents:
                    out.append({"date": d.isoformat(), "entity_id": e, "campaign_id": c, "impressions": 100, "clicks": 10,
                                "cost_micros": self.cost, "conversions": 1.0, "conversion_value": 50.0})
                if self.dupes and level == "CAMPAIGN":  # Google returning the same key twice in one response
                    out.append({**out[-1], "clicks": 11})
                d += timedelta(days=1)
            return out
        monkeypatch.setattr(ads, "get_metrics", get_metrics)
        for m in ("get_search_terms", "get_call_records"):
            monkeypatch.setattr(ads, m, lambda cid, s, e: [])
        monkeypatch.setattr(ads, "get_change_events", lambda cid, since: [])
        return ads


def _acct(db, cid):
    return db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid))


def _count(db, cid, level=None):
    a = _acct(db, cid)
    q = select(func.count()).select_from(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id == a.id)
    if level:
        q = q.where(PerformanceSnapshot.level == level)
    return db.scalar(q)


def test_consecutive_and_overlapping_syncs_upsert_without_duplicates(accounts, monkeypatch):
    Script().install(monkeypatch)
    with session_scope() as db:
        r1 = monitoring.daily_sync(db, _acct(db, A1))
    assert r1["status"] == "SUCCEEDED", r1
    assert r1["duplicates_merged"] == 90 and r1["stored"] == r1["snapshots"]  # 90 days × 1 duplicate campaign row, merged
    with session_scope() as db:
        n1 = _count(db, A1)
        assert _count(db, A1, "KEYWORD") == 180  # criterion 555 in two ad groups: two rows a day, no collision
    Script(cost=2_000_000).install(monkeypatch)  # the second run re-reads the last 30 days with changed values
    with session_scope() as db:
        r2 = monitoring.daily_sync(db, _acct(db, A1))
    assert r2["status"] == "SUCCEEDED" and r2["stored"] == r2["snapshots"]
    with session_scope() as db:
        assert _count(db, A1) == n1  # updated in place
        a = _acct(db, A1)
        latest = db.scalar(select(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id == a.id,
                                                            PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.entity_external_id == "11")
                           .order_by(PerformanceSnapshot.date.desc()).limit(1))
        oldest = db.scalar(select(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id == a.id,
                                                            PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.entity_external_id == "11")
                           .order_by(PerformanceSnapshot.date).limit(1))
        assert latest.cost_micros == 2_000_000 and oldest.cost_micros == 1_000_000  # refreshed window vs untouched history
    # an overlapping window one day later: still no duplicate, one new day per entity
    real_now = clock.now
    monkeypatch.setattr(clock, "now", lambda: real_now() + timedelta(days=1))
    with session_scope() as db:
        r3 = monitoring.daily_sync(db, _acct(db, A1))
    assert r3["status"] == "SUCCEEDED"
    with session_scope() as db:
        assert _count(db, A1) == n1 + 7  # 2 campaigns + 2 ad groups + 2 keywords + 1 ad for the new day


def test_same_keyword_ids_in_two_accounts_are_isolated(accounts, monkeypatch):
    Script().install(monkeypatch)
    for cid in (A1, A2):
        with session_scope() as db:
            assert monitoring.daily_sync(db, _acct(db, cid))["status"] == "SUCCEEDED"
    with session_scope() as db:
        assert _count(db, A1, "KEYWORD") == _count(db, A2, "KEYWORD") == 180


def test_concurrent_syncs_of_one_account_both_succeed(accounts, monkeypatch):
    Script().install(monkeypatch)
    results, errors = [], []

    def run():
        try:
            with session_scope() as db:
                results.append(monitoring.daily_sync(db, _acct(db, A1))["status"])
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))
    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors and results == ["SUCCEEDED", "SUCCEEDED"], (results, errors)
    with session_scope() as db:
        a = _acct(db, A1)
        dup = db.execute(select(PerformanceSnapshot.level, PerformanceSnapshot.entity_external_id, PerformanceSnapshot.date, func.count())
                         .where(PerformanceSnapshot.google_ads_account_id == a.id)
                         .group_by(PerformanceSnapshot.level, PerformanceSnapshot.entity_external_id, PerformanceSnapshot.date)
                         .having(func.count() > 1)).all()
        assert dup == []


def test_supplementary_failure_is_partial_and_keeps_campaigns_and_metrics(accounts, monkeypatch):
    Script(fail={"ad_group_ad": "ads (ad_group_ad)", "metrics:KEYWORD": "keyword metrics (get_metrics KEYWORD)"}).install(monkeypatch)
    with session_scope() as db:
        res = account_monitoring.sync_account(db, _acct(db, A1))
    assert res["status"] == "PARTIAL", res
    with session_scope() as db:
        a = _acct(db, A1)
        assert db.scalar(select(func.count()).select_from(Campaign).where(Campaign.google_ads_account_id == a.id)) == 2
        assert _count(db, A1, "CAMPAIGN") > 0 and _count(db, A1, "KEYWORD") == 0
        assert "ads (ad_group_ad)" in a.sync_error and "keyword metrics" in a.sync_error
        camp = db.scalar(select(Campaign).where(Campaign.google_ads_account_id == a.id, Campaign.external_id == "11"))
        assert camp.daily_budget_micros == 50_000_000  # budgets are read now (campaign_budget GAQL)


def test_failed_sync_names_the_operation_keeps_previous_data_and_never_says_no_campaigns(accounts, monkeypatch):
    sup = Api(SUPER)
    # never synced + campaign discovery fails: "sync failed", not "no campaigns"
    Script(fail={"campaign": "campaigns (list_campaigns)"}).install(monkeypatch)
    with session_scope() as db:
        res = account_monitoring.sync_account(db, _acct(db, A2))
    assert res["status"] == "FAILED" and res["error"].startswith("campaigns (list_campaigns): Google Ads rejected the request: query_error")
    d = sup.get(f"/monitor/accounts/{A2}").json()
    assert d["empty_state"] == "sync_failed" and d["empty_state"] != "no_campaigns"
    f = d["sync_trace"]["failed_operation"]
    assert f["operation"] == "campaigns (list_campaigns)" and f["code"] == "UNRECOGNIZED_FIELD" and f["request_id"] == "REQ-123"
    assert f["query"] == "SELECT campaign.foo FROM campaign" and f["login_customer_id"] == "7000000000"
    # a good sync, then a failing one: earlier data stays, marked stale
    Script().install(monkeypatch)
    with session_scope() as db:
        assert account_monitoring.sync_account(db, _acct(db, A1))["status"] == "OK"
        before = _count(db, A1)
    Script(fail={"metrics:CAMPAIGN": "campaign metrics (get_metrics CAMPAIGN)"}).install(monkeypatch)
    with session_scope() as db:
        res = account_monitoring.sync_account(db, _acct(db, A1))
        assert res["status"] == "FAILED" and _count(db, A1) == before
    d = sup.get(f"/monitor/accounts/{A1}").json()
    assert d["stale"] is True and d["data_as_of"] and d["empty_state"] != "no_campaigns" and d["campaign_counts"]["total"] == 2
    assert d["kpis"]["clicks"] > 0  # the last stored data is still shown
    with session_scope() as db:
        j = db.scalar(select(JobRun).where(JobRun.job == "monitoring.daily_sync").order_by(JobRun.started_at.desc()).limit(1))
        assert j.status == "FAILED" and j.details["failed_operation"]["operation"].startswith("campaign metrics")


def test_upsert_merges_duplicate_keys_within_one_batch(accounts):
    with session_scope() as db:
        a = _acct(db, A1)
        d = date(2026, 11, 1)
        rows = [{"date": d.isoformat(), "entity_id": "21~555", "campaign_id": "11", "clicks": 1, "impressions": 1, "cost_micros": 1, "conversions": 0},
                {"date": d.isoformat(), "entity_id": "21~555", "campaign_id": "11", "clicks": 7, "impressions": 1, "cost_micros": 1, "conversions": 0}]
        res = monitoring.upsert_snapshots(db, a, "KEYWORD", rows, {}, "MOCK")
        assert res["duplicates"] == 1 and res["unique"] == 1
        res = monitoring.upsert_snapshots(db, a, "KEYWORD", rows[:1], {}, "MOCK")  # existing row: updated, not inserted
        snap = db.scalar(select(PerformanceSnapshot).where(PerformanceSnapshot.google_ads_account_id == a.id, PerformanceSnapshot.level == "KEYWORD"))
        assert snap.clicks == 1 and _count(db, A1, "KEYWORD") == 1
