"""Weekly monitoring and reports: client reporting preferences, the completed reporting week in the client's timezone, goal vs actual from
the stored Google Ads data, pacing, keyword / ad-group tables, confirmed findings vs hypotheses, one scheduled report per client and week,
proposals that are approved / rejected / deferred without bypassing write safety, and email only with SMTP."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.adapters import registry
from app.db.session import session_scope
from app.models import Client, Operation, Recommendation, WeeklyReport
from app.services import weekly_intelligence as wi
from tests.conftest import ADMIN, ANALYST, SUPER, Api

SECTIONS = ("executive_summary", "goal", "spend_and_pacing", "top_keywords", "underperforming_keywords", "ad_groups",
            "conversion_performance", "problems", "proposal_ids", "approval_status_and_history")


def _client(name="Northside Home Services") -> str:
    with session_scope() as db:
        return db.scalar(select(Client.id).where(Client.name == name))


# ------------------------------------------------------------------------------------------------ the reporting week
@pytest.mark.parametrize("now,weekday,tz,expected", [
    (datetime(2026, 11, 25, 15, tzinfo=timezone.utc), 0, "America/New_York", ("2026-11-16", "2026-11-22", "2026-11-23")),  # Wed: last Mon
    (datetime(2026, 11, 25, 15, tzinfo=timezone.utc), 2, "America/New_York", ("2026-11-18", "2026-11-24", "2026-11-25")),  # report day is today
    (datetime(2026, 11, 23, 3, tzinfo=timezone.utc), 0, "America/New_York", ("2026-11-09", "2026-11-15", "2026-11-16")),   # still Sunday in NY
    (datetime(2026, 11, 23, 3, tzinfo=timezone.utc), 0, "Asia/Tokyo", ("2026-11-16", "2026-11-22", "2026-11-23")),         # already Monday in Tokyo
])
def test_the_completed_week_follows_the_client_day_and_timezone(now, weekday, tz, expected):
    s, e, r = wi.reporting_week({"report_timezone": tz, "report_weekday": weekday}, now)
    assert (s.isoformat(), e.isoformat(), r.isoformat()) == expected and (e - s).days == 6


# ------------------------------------------------------------------------------------------------ goal analysis
def _q(complete=True):
    return {"complete": complete, "issues": [] if complete else ["Google Ads data covers 5 of the 7 days"], "days_covered": 7 if complete else 5}


def _wk(clicks, conv, cost):
    return {"clicks": clicks, "conversions": conv, "cost": cost, "cpc": round(cost / clicks, 2) if clicks else None,
            "cvr": round(conv / clicks, 4) if clicks else None, "cost_per_conversion": round(cost / conv, 2) if conv else None}


def test_example_a_under_goal_explains_with_confirmed_findings_and_separate_hypotheses():
    goal = {"weekly_goal": 5, "actual_conversions": 2, "status": "under_goal", "achievement_rate": 0.4}
    week = _wk(30, 2, 360.0)  # CPC $12.00, CVR 6.7%
    pacing = {"status": "under", "pacing_ratio": 0.6, "month_to_date_spend": 700.0, "days_elapsed": 22, "monthly_budget_cap": 1500,
              "projected_month_spend": 900.0}
    waste = {"total": 120.0, "window_days": 30, "terms": [{"term": "plumbing jobs"}]}
    with session_scope() as db:
        p = wi.diagnose(goal, week, base_cvr=0.10, base_cpc=6.0, target_cpa=70.0, budget_lost=0.35, rank_lost=0.1, tracking=[],
                        waste=waste, pacing=pacing, quality=_q(), db=db)
    keys = {x["key"]: x for x in p}
    assert keys["TRAFFIC"]["type"] == "confirmed" and "50 needed" in keys["TRAFFIC"]["finding"]  # 5 ÷ 10% = 50 clicks
    assert keys["CVR"]["type"] == "confirmed" and keys["CVR_CAUSE"]["type"] == "hypothesis"
    assert keys["CPC"]["type"] == "confirmed" and keys["CPC_CAUSE"]["type"] == "hypothesis"
    assert keys["CPA"]["type"] == "confirmed" and "$180.00" in keys["CPA"]["finding"] and keys["BUDGET"]["type"] == "confirmed"
    assert keys["UNDERSPEND"]["type"] == "confirmed" and all(x["evidence"] for x in p)
    s = wi.executive_summary(None, goal, week, {**pacing, "monthly_budget_cap": 1500}, {}, _q(), p)
    assert s["headline"].startswith("Below goal: 2 conversions against a goal of 5 (40%)")


def test_example_b_goal_achieved_is_stated_without_an_automatic_budget_increase():
    goal = {"weekly_goal": 5, "actual_conversions": 6, "status": "achieved", "achievement_rate": 1.2}
    week = _wk(80, 6, 300.0)
    pacing = {"status": "on_track", "pacing_ratio": 1.0, "month_to_date_spend": 1000.0, "days_elapsed": 22, "monthly_budget_cap": 1500,
              "projected_month_spend": 1400.0}
    with session_scope() as db:
        p = wi.diagnose(goal, week, base_cvr=0.07, base_cpc=3.8, target_cpa=70.0, budget_lost=0.05, rank_lost=0.1, tracking=[],
                        waste={"total": 0, "window_days": 30, "terms": []}, pacing=pacing, quality=_q(), db=db)
    assert not any(x["key"] in ("TRAFFIC", "CVR", "BUDGET", "UNDERSPEND") for x in p)  # nothing pushes a budget increase
    s = wi.executive_summary(None, goal, week, pacing, {}, _q(), p)
    assert s["headline"] == "Goal achieved: 6 conversions against a goal of 5, at $50.00 per conversion."


def test_incomplete_or_tracking_problems_are_flagged_first():
    goal = {"weekly_goal": 5, "actual_conversions": 1, "status": "under_goal", "achievement_rate": 0.2}
    with session_scope() as db:
        p = wi.diagnose(goal, _wk(12, 1, 90.0), None, None, None, None, None, ["Thank-you page: not reachable"],
                        {"total": 0, "window_days": 30, "terms": []}, {"status": "no_cap"}, _q(False), db)
    assert [x["key"] for x in p][:3] == ["DATA", "TRACKING", "LOW_DATA"]


# ------------------------------------------------------------------------------------------------ preferences
def test_preferences_are_configurable_and_validated_and_email_needs_smtp():
    api, cid = Api(ADMIN), _client("Brightsmile Dental Group")
    p = api.get(f"/clients/{cid}/reporting-preferences").json()
    assert p["report_weekday"] == 0 and p["report_timezone"] and p["email_available"] is False and "current_week" in p
    r = api.put(f"/clients/{cid}/reporting-preferences", {"report_weekday": 2, "report_timezone": "America/Chicago", "weekly_conversion_goal": 5,
                                                         "monthly_budget_cap": 1500, "target_cost_per_conversion": 70, "email_weekly_report": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["report_weekday_label"] == "Wednesday" and out["report_timezone"] == "America/Chicago" and out["timezone_source"] == "client setting"
    assert out["monthly_budget_cap"] == 1500 and out["target_cost_per_conversion"] == 70 and "SMTP is not configured" in out["email_note"]
    bad = api.put(f"/clients/{cid}/reporting-preferences", {"report_weekday": 9, "report_timezone": "Mars/Base"})
    assert bad.status_code == 422 and set(bad.json()["error"]["details"]["fields"]) == {"report_weekday", "report_timezone"}
    assert Api(ANALYST).put(f"/clients/{cid}/reporting-preferences", {"report_weekday": 1}).status_code == 403
    api.put(f"/clients/{cid}/reporting-preferences", {"report_weekday": 0, "report_timezone": "", "target_cost_per_conversion": "",
                                                     "email_weekly_report": False})


# ------------------------------------------------------------------------------------------------ the report and its data
def test_the_report_has_the_ten_sections_from_stored_google_ads_data():
    sup, cid = Api(SUPER), _client()
    sup.put(f"/clients/{cid}/reporting-preferences", {"weekly_conversion_goal": 13, "monthly_budget_cap": 6000})
    rep = sup.post(f"/reports/generate/{cid}").json()
    w = rep["sections"]["weekly_intelligence"]
    assert "error" not in w, w
    assert all(k in w for k in SECTIONS)
    assert w["goal"]["weekly_goal"] == 13 and w["goal"]["status"] in ("achieved", "under_goal")
    assert w["goal"]["actual_conversions"] == w["week"]["conversions"]
    sp = w["spend_and_pacing"]
    assert sp["projected_month_spend"] == round(sp["month_to_date_spend"] / sp["days_elapsed"] * sp["days_in_month"], 2)
    assert sp["status"] in ("over", "under", "on_track") and sp["monthly_budget_cap"] == 6000
    assert w["ad_groups"] and all("cost" in g and "conversions" in g for g in w["ad_groups"])
    assert all(k["conversions"] > 0 for k in w["top_keywords"])
    assert {p["type"] for p in w["problems"]} <= {"confirmed", "hypothesis"} and all(p["evidence"] for p in w["problems"])
    assert "GA4 events are not added" in w["conversion_performance"]["note"]
    assert w["data_quality"]["retrieved_at"] and w["campaign_status"]["ENABLED"] >= 1
    assert w["executive_summary"]["lines"]


# ------------------------------------------------------------------------------------------------ scheduling: once per client and week
def test_the_scheduled_job_creates_one_report_per_client_and_week_and_keeps_existing_reports():
    cid = _client()
    now = datetime(2026, 11, 23, 18, 30, tzinfo=timezone.utc)  # Monday afternoon in New York: the week 16-22 Nov is due
    with session_scope() as db:  # other tests run the daily cycle (which includes this job): start from no scheduled report for this week
        db.query(WeeklyReport).filter(WeeklyReport.schedule_key == f"{cid}:2026-11-22").delete()
    with session_scope() as db:
        manual_before = db.query(WeeklyReport).filter(WeeklyReport.client_id == cid, WeeklyReport.schedule_key.is_(None)).count()
        first = wi.run_scheduled(db, now)
    with session_scope() as db:
        second = wi.run_scheduled(db, now)  # a restart, a retry or a second worker
        third = wi.run_scheduled(db, datetime(2026, 11, 24, 9, tzinfo=timezone.utc))  # later in the same reporting week
    assert first["Northside Home Services"] not in ("exists", "waiting for data")
    assert second["Northside Home Services"] == "exists" and third["Northside Home Services"] == "exists"
    with session_scope() as db:
        # one scheduled report for this client and THIS week (the daily cycle other tests run with the real clock may have created the
        # report of a later week, with its own key: that is correct, not a duplicate)
        rows = db.query(WeeklyReport).filter(WeeklyReport.client_id == cid, WeeklyReport.schedule_key.isnot(None),
                                             WeeklyReport.week_end == date(2026, 11, 22)).all()
        assert len(rows) == 1 and rows[0].week_start == date(2026, 11, 16) and rows[0].week_end == date(2026, 11, 22)
        assert rows[0].schedule_key == f"{cid}:2026-11-22"
        assert db.query(WeeklyReport).filter(WeeklyReport.client_id == cid, WeeklyReport.schedule_key.is_(None)).count() == manual_before
        dup = WeeklyReport(client_id=cid, week_start=rows[0].week_start, week_end=rows[0].week_end, schedule_key=rows[0].schedule_key)
        db.add(dup)
        with pytest.raises(Exception):
            db.flush()  # the unique schedule key makes a duplicate impossible, even outside the job
        db.rollback()


def test_a_week_without_full_data_waits_until_the_day_after_the_report_day_then_is_flagged(monkeypatch):
    cid = _client("Summit Legal Partners")
    real = wi.data_quality

    def partial(db, client, ids, start, end):  # the stored data covers only part of the week (other tests may sync more days)
        q = real(db, client, ids, start, end)
        if client.id != cid:
            return q
        return {**q, "days_covered": 4, "complete": False,
                "issues": ["Google Ads data covers 4 of the 7 days of this week: the figures are incomplete."]}
    monkeypatch.setattr(wi, "data_quality", partial)
    with session_scope() as db:
        c = db.get(Client, cid)
        c.report_weekday = 3  # Thursday: on Thu 26 Nov the week 19-25 Nov is due, but the stored data ends before 25 Nov
        db.query(WeeklyReport).filter(WeeklyReport.schedule_key == f"{cid}:2026-11-25").delete()
    try:
        with session_scope() as db:
            out = wi.run_scheduled(db, datetime(2026, 11, 26, 18, tzinfo=timezone.utc))
        assert out["Summit Legal Partners"] == "waiting for data"
        with session_scope() as db:
            out = wi.run_scheduled(db, datetime(2026, 11, 27, 18, tzinfo=timezone.utc))  # the day after: generated, flagged incomplete
            rid = out["Summit Legal Partners"]
            rep = db.get(WeeklyReport, rid)
            q = rep.sections["weekly_intelligence"]["data_quality"]
            assert q["complete"] is False and any("of the 7 days of this week" in i for i in q["issues"])
    finally:
        with session_scope() as db:
            db.get(Client, cid).report_weekday = 0


def test_email_is_sent_only_when_enabled_and_smtp_is_configured(monkeypatch):
    sent = []

    class FakeEmail:
        name = "EmailNotifier"

        def send(self, **kw):
            sent.append(kw)
            return "a1"
    cid = _client("Brightsmile Dental Group")
    with session_scope() as db:
        c = db.get(Client, cid)
        c.email_weekly_report, c.owner_contact = False, "owner@brightsmile.example"
    now = datetime(2026, 11, 23, 18, 30, tzinfo=timezone.utc)
    registry.override("notifier", FakeEmail())
    try:
        with session_scope() as db:
            wi.run_scheduled(db, now)  # email off -> nothing sent
        assert sent == []
        with session_scope() as db:
            db.query(WeeklyReport).filter(WeeklyReport.client_id == cid, WeeklyReport.schedule_key.isnot(None)).delete()
            db.get(Client, cid).email_weekly_report = True
        with session_scope() as db:
            wi.run_scheduled(db, now)
            wi.run_scheduled(db, now)  # the duplicate run sends nothing more
        assert len(sent) == 1 and "owner@brightsmile.example" in sent[0]["recipients"] and sent[0]["category"] == "weekly_report"
        assert "Weekly report for Brightsmile Dental Group" in sent[0]["body"]
    finally:
        registry.clear_overrides()
        from tests.conftest import install_fakes
        install_fakes()
        with session_scope() as db:
            db.get(Client, cid).email_weekly_report = False


# ------------------------------------------------------------------------------------------------ proposals and decisions
def _weekly_recs(cid):
    with session_scope() as db:
        return [(r.id, r.status, r.category, (r.evidence or {}).get("executable")) for r in
                db.scalars(select(Recommendation).where(Recommendation.client_id == cid, Recommendation.dedupe_key.like("weekly:%")))]


def test_proposals_explain_themselves_and_decisions_never_execute_or_repeat():
    sup, cid = Api(SUPER), _client()
    sup.put(f"/clients/{cid}/reporting-preferences", {"target_cost_per_conversion": 5})  # strict target: some keywords qualify as weak
    sup.post(f"/reports/generate/{cid}")
    recs = _weekly_recs(cid)
    assert recs, "the weekly report proposes changes for the underperforming items"
    with session_scope() as db:
        r = db.get(Recommendation, recs[0][0])
        ev = r.evidence
        for k in ("current_performance", "evidence", "proposed_change", "expected_impact", "uncertainty", "risks", "requires_authorization"):
            assert k in ev, k
    ops_before = Operation.__table__  # noqa: F841 (documentation: no Operation rows may appear)
    with session_scope() as db:
        n_ops = db.query(Operation).count()
    rid = recs[0][0]
    assert sup.post(f"/recommendations/{rid}/decision", {"decision": "reject"}).status_code == 422  # reason required
    r = sup.post(f"/recommendations/{rid}/decision", {"decision": "reject", "reason": "Seasonal keyword, keep it running"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    if len(recs) > 1:
        d = sup.post(f"/recommendations/{recs[1][0]}/decision", {"decision": "defer", "defer_days": 21, "reason": "Wait for more data"}).json()
        assert d["status"] == "DEFERRED" and d["defer_until"]
    sup.post(f"/reports/generate/{cid}")  # next report: the decided issues are not proposed again
    after = {x[0]: x[1] for x in _weekly_recs(cid)}
    assert after[rid] == "REJECTED" and (len(recs) < 2 or after[recs[1][0]] == "DEFERRED")
    assert sum(1 for x in _weekly_recs(cid) if x[0] not in {y[0] for y in recs}) == 0  # no duplicate rows for the same issues
    executable = next((x for x in _weekly_recs(cid) if x[1] in ("OPEN", "HELD") and x[3] is not False and x[2] == "PAUSE_KEYWORD"), None)
    if executable:
        out = sup.post(f"/recommendations/{executable[0]}/decision", {"decision": "approve"})
        if out.status_code == 200:
            assert out.json()["approval_id"] and "Nothing is changed in Google Ads" in out.json()["note"]
        else:
            assert out.status_code == 422 and "HOLD" in out.text  # not enough data: it cannot even become an approval
    advice = next((x for x in _weekly_recs(cid) if x[3] is False and x[1] in ("OPEN", "HELD")), None)
    if advice:
        out = sup.post(f"/recommendations/{advice[0]}/decision", {"decision": "approve"}).json()
        assert out["approval_id"] is None and "nothing is executed" in out["note"]
    with session_scope() as db:
        assert db.query(Operation).count() == n_ops  # no decision executed anything
    assert Api(ANALYST).post(f"/recommendations/{rid}/decision", {"decision": "defer"}).status_code == 403
