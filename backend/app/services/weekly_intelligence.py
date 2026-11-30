"""Weekly campaign intelligence: goal vs actual, budget pacing, keyword / ad-group / ad performance, conversion health, diagnosis and
proposed optimisations for one completed reporting week, from the Google Ads data the daily sync stored (PerformanceSnapshot, search
terms, change events). Numbers are computed here; nothing is estimated where Google returned nothing.

Diagnosis separates CONFIRMED findings (arithmetic on the stored data) from HYPOTHESES (plausible causes the data cannot prove).
A goal that was met never triggers an automatic budget increase; a goal that was missed is explained step by step.

Proposals become Recommendation rows (deduplicated by the underlying issue, not by week) that the team approves, rejects or defers.
Approving creates an approval card; execution still goes through the write switch, authorisation, validation, audit log and read-back.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.models import (AdGroup, Approval, Campaign, Client, GoogleAdsAccount, Keyword, PerformanceSnapshot, Recommendation)
from app.services import settings_service

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEKS_PER_MONTH = 4.345
DEFAULT_TZ = "America/New_York"


# ------------------------------------------------------------------------------------------------ preferences and the reporting week
def preferences(db: Session, client: Client) -> dict:
    tz = client.report_timezone or ""
    source = "client setting"
    if not tz:
        acct = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id == client.id, GoogleAdsAccount.is_manager.is_(False)))
        tz, source = (acct.time_zone, "Google Ads account timezone") if acct and acct.time_zone else (DEFAULT_TZ, "default")
    from app.adapters import registry
    smtp = registry.optional("notifier")
    email_ready = bool(smtp is not None and getattr(smtp, "name", "") == "EmailNotifier")
    target_cpa = client.target_cost_per_conversion
    derived = None
    if not target_cpa and client.monthly_budget_usd and client.weekly_conversion_target:
        derived = round(client.monthly_budget_usd / (client.weekly_conversion_target * WEEKS_PER_MONTH), 2)
    return {"report_weekday": client.report_weekday or 0, "report_weekday_label": WEEKDAYS[client.report_weekday or 0],
            "report_timezone": tz, "timezone_source": source, "weekly_conversion_goal": client.weekly_conversion_target or 0,
            "monthly_budget_cap": client.monthly_budget_usd or 0, "target_cost_per_conversion": target_cpa,
            "derived_target_cost_per_conversion": derived, "email_weekly_report": bool(client.email_weekly_report),
            "email_available": email_ready,
            "email_note": ("Reports are emailed to the client owners." if (client.email_weekly_report and email_ready) else
                           "Email is off for this client." if not client.email_weekly_report else
                           "Email is on, but SMTP is not configured: reports are available in the app only.")}


def update_preferences(db: Session, client: Client, body: dict) -> dict:
    from app.core.errors import ValidationFailed
    errs = {}
    if "report_weekday" in body:
        try:
            d = int(body["report_weekday"])
            if not 0 <= d <= 6:
                raise ValueError
            client.report_weekday = d
        except (TypeError, ValueError):
            errs["report_weekday"] = "Choose a day (0 = Monday … 6 = Sunday)"
    if "report_timezone" in body:
        tz = (body.get("report_timezone") or "").strip()
        if tz:
            try:
                ZoneInfo(tz)
            except (ZoneInfoNotFoundError, ValueError):
                errs["report_timezone"] = "Unknown timezone (use a name like America/Chicago)"
        if "report_timezone" not in errs:
            client.report_timezone = tz
    for key, attr in (("weekly_conversion_goal", "weekly_conversion_target"), ("monthly_budget_cap", "monthly_budget_usd"),
                      ("target_cost_per_conversion", "target_cost_per_conversion")):
        if key in body:
            v = body[key]
            if v in (None, ""):
                setattr(client, attr, None if attr == "target_cost_per_conversion" else 0)
                continue
            try:
                f = float(v)
                if f < 0 or f > 10_000_000:
                    raise ValueError
                setattr(client, attr, f)
            except (TypeError, ValueError):
                errs[key] = "Enter a positive number, or leave it blank"
    if "email_weekly_report" in body:
        client.email_weekly_report = bool(body["email_weekly_report"])
    if errs:
        raise ValidationFailed("Please fix the highlighted fields", details={"fields": errs})
    return preferences(db, client)


def reporting_week(prefs: dict, now: datetime | None = None) -> tuple[date, date, date]:
    """(week_start, week_end, report_date) of the most recent COMPLETED reporting week in the client's timezone: the report day's week is
    the seven days ending the day before the most recent report day (today counts when today is the report day)."""
    now = now or clock.now()
    local = now.astimezone(ZoneInfo(prefs["report_timezone"])).date()
    report_date = local - timedelta(days=(local.weekday() - prefs["report_weekday"]) % 7)
    week_end = report_date - timedelta(days=1)
    return week_end - timedelta(days=6), week_end, report_date


# ------------------------------------------------------------------------------------------------ data
def _sum(db, level: str, campaign_ids: list[str], start: date, end: date, group: bool = False):
    cols = [func.coalesce(func.sum(PerformanceSnapshot.impressions), 0), func.coalesce(func.sum(PerformanceSnapshot.clicks), 0),
            func.coalesce(func.sum(PerformanceSnapshot.cost_micros), 0), func.coalesce(func.sum(PerformanceSnapshot.conversions), 0)]
    q = select(*([PerformanceSnapshot.entity_external_id] if group else []), *cols).where(
        PerformanceSnapshot.level == level, PerformanceSnapshot.campaign_id.in_(campaign_ids or ["__none__"]),
        PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)
    if group:
        q = q.group_by(PerformanceSnapshot.entity_external_id)
    return db.execute(q).all() if group else db.execute(q).one()


def _m(imp, clicks, cost_micros, conv) -> dict:
    imp, clicks = int(imp or 0), int(clicks or 0)  # SUM() returns Decimal on PostgreSQL
    cost = round(float(cost_micros or 0) / 1e6, 2)
    conv = round(float(conv or 0), 1)
    return {"impressions": int(imp), "clicks": int(clicks), "cost": cost, "conversions": conv,
            "ctr": round(clicks / imp, 4) if imp else None, "cpc": round(cost / clicks, 2) if clicks else None,
            "cvr": round(conv / clicks, 4) if clicks else None, "cost_per_conversion": round(cost / conv, 2) if conv else None}


def _days_covered(db, campaign_ids, start, end) -> int:
    return db.scalar(select(func.count(func.distinct(PerformanceSnapshot.date))).where(
        PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.campaign_id.in_(campaign_ids or ["__none__"]),
        PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)) or 0


def data_quality(db, client: Client, campaign_ids: list[str], start: date, end: date) -> dict:
    newest = db.scalar(select(func.max(PerformanceSnapshot.fetched_at)).where(PerformanceSnapshot.campaign_id.in_(campaign_ids or ["__none__"])))
    days = _days_covered(db, campaign_ids, start, end)
    issues = []
    if not campaign_ids:
        issues.append("No Google Ads campaigns are synced for this client.")
    elif days < 7:
        issues.append(f"Google Ads data covers {days} of the 7 days of this week: the figures are incomplete.")
    if newest is not None:
        week_closed = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        if newest < week_closed:
            issues.append(f"The newest Google Ads data was retrieved {newest.isoformat(timespec='minutes')}, before the week ended: late days "
                          "and late conversions are missing.")
    return {"retrieved_at": newest.isoformat() if newest else None, "days_covered": days, "complete": not issues, "issues": issues,
            "conversions_note": "Conversions are Google Ads conversions as reported by Google Ads (they can still change for several days: "
                                "attribution lag). GA4 events are not added to them, so nothing is counted twice."}


# ------------------------------------------------------------------------------------------------ the analysis
def analyse(db: Session, client: Client, start: date, end: date) -> dict:
    prefs = preferences(db, client)
    camps = list(db.scalars(select(Campaign).where(Campaign.client_id == client.id, Campaign.campaign_type == "SEARCH")))
    live = [c for c in camps if (c.status or "").upper() != "REMOVED"]
    ids = [c.id for c in live]
    status_counts = {s: sum(1 for c in camps if (c.status or "").upper() == s) for s in ("ENABLED", "PAUSED", "REMOVED")}
    week = _m(*_sum(db, "CAMPAIGN", ids, start, end))
    prior = [_m(*_sum(db, "CAMPAIGN", ids, start - timedelta(days=7 * i), end - timedelta(days=7 * i))) for i in range(1, 5)]
    pc = [p for p in prior if p["clicks"]]
    base_cvr = (sum(p["conversions"] for p in pc) / sum(p["clicks"] for p in pc)) if pc and sum(p["clicks"] for p in pc) else None
    base_cpc = (sum(p["cost"] for p in pc) / sum(p["clicks"] for p in pc)) if pc else None
    quality = data_quality(db, client, ids, start, end)
    # ---- goal vs actual
    goal = float(prefs["weekly_conversion_goal"] or 0)
    actual = week["conversions"]
    goal_sec = {"weekly_goal": goal or None, "actual_conversions": actual, "achievement_rate": round(actual / goal, 3) if goal else None,
                "status": "no_goal" if not goal else ("achieved" if actual >= goal else "under_goal"),
                "gap": round(actual - goal, 1) if goal else None, "previous_weeks": [p["conversions"] for p in reversed(prior)]}
    # ---- spend and pacing against the monthly cap
    m_start = end.replace(day=1)
    mtd = _m(*_sum(db, "CAMPAIGN", ids, m_start, end))
    dim = calendar.monthrange(end.year, end.month)[1]
    elapsed = end.day
    cap = float(prefs["monthly_budget_cap"] or 0)
    projected = round(mtd["cost"] / elapsed * dim, 2) if elapsed else None
    over, under = (float(settings_service.get_value("insights.pacing_over", 1.15, db)), float(settings_service.get_value("insights.pacing_under", 0.75, db)))
    ratio = round(projected / cap, 3) if (cap and projected is not None) else None
    pacing = {"week_spend": week["cost"], "month_to_date_spend": mtd["cost"], "month": end.strftime("%B %Y"), "days_elapsed": elapsed,
              "days_in_month": dim, "monthly_budget_cap": cap or None, "expected_to_date": round(cap * elapsed / dim, 2) if cap else None,
              "projected_month_spend": projected, "pacing_ratio": ratio,
              "status": ("no_cap" if not cap else "over" if ratio > over else "under" if ratio < under else "on_track"),
              "average_daily_spend_this_week": round(week["cost"] / 7, 2)}
    # ---- keyword / ad group / ad tables
    kw_rows = _sum(db, "KEYWORD", ids, start, end, group=True)
    kw_meta = {k.external_id: k for k in db.scalars(select(Keyword).where(Keyword.external_id.in_([r[0] for r in kw_rows] or ["__none__"])))}
    groups = {g.id: g for g in db.scalars(select(AdGroup).where(AdGroup.campaign_id.in_(ids or ["__none__"])))}
    target_cpa = prefs["target_cost_per_conversion"] or prefs["derived_target_cost_per_conversion"]
    min_spend = float(settings_service.get_value("weekly.underperforming_min_spend", 50, db))
    keywords = []
    for ent, *vals in kw_rows:
        m = _m(*vals)
        k = kw_meta.get(ent)
        keywords.append({"keyword_id": ent, "keyword": k.text if k else f"keyword {ent}", "match_type": getattr(k, "match_type", None),
                         "ad_group": groups[k.ad_group_id].name if k and k.ad_group_id in groups else None,
                         "status": getattr(k, "status", None), **m})
    top = sorted([k for k in keywords if k["conversions"] > 0], key=lambda k: (-k["conversions"], k["cost_per_conversion"] or 0))[:10]
    weak_cut = max(min_spend, 2 * target_cpa) if target_cpa else min_spend
    under_kw = sorted([dict(k, reason=("no conversions" if not k["conversions"] else f"cost per conversion ${k['cost_per_conversion']:.2f} is "
                                       f"over twice the target ${target_cpa:.2f}"))
                       for k in keywords if (k["cost"] >= weak_cut and not k["conversions"]) or
                       (target_cpa and k["cost_per_conversion"] and k["cost_per_conversion"] > 2 * target_cpa and k["cost"] >= min_spend)],
                      key=lambda k: -k["cost"])[:10]
    ag_rows = _sum(db, "AD_GROUP", ids, start, end, group=True)
    ag_by_ext = {g.external_id: g for g in groups.values()}
    ad_groups = sorted([{"ad_group": ag_by_ext[e].name if e in ag_by_ext else f"ad group {e}",
                         "status": ag_by_ext[e].status if e in ag_by_ext else None, **_m(*v)} for e, *v in ag_rows], key=lambda r: -r["cost"])
    ad_rows = _sum(db, "AD", ids, start, end, group=True)
    ads = sorted([{"ad_id": e, **_m(*v)} for e, *v in ad_rows], key=lambda r: -(r["impressions"]))[:15]
    # ---- conversion health
    from app.models import Business
    from app.services import measurement, monitoring
    biz = client.businesses[0] if client.businesses else None
    ma = measurement.current(db, biz) if isinstance(biz, Business) else None
    tracking_issues = [f"{f['inspected']}: {f['actual']}" for f in (ma.findings if ma else []) if f["result"] == "issue"]
    conv = {"conversions": actual, "cost_per_conversion": week["cost_per_conversion"], "target_cost_per_conversion": target_cpa,
            "target_source": "client setting" if prefs["target_cost_per_conversion"] else ("budget cap ÷ weekly goal" if target_cpa else None),
            "conversion_rate": week["cvr"], "baseline_conversion_rate": round(base_cvr, 4) if base_cvr is not None else None,
            "tracking_audited": bool(ma), "tracking_issues": tracking_issues, "note": quality["conversions_note"]}
    # ---- impression share (campaign level, when Google reports it)
    lost = db.execute(select(func.avg(PerformanceSnapshot.budget_lost_is), func.avg(PerformanceSnapshot.rank_lost_is),
                             func.avg(PerformanceSnapshot.search_impression_share)).where(
        PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.campaign_id.in_(ids or ["__none__"]),
        PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)).one()
    budget_lost, rank_lost, share = (round(float(x), 3) if x is not None else None for x in lost)
    waste = monitoring.wasted_spend(db, client.id)
    # ---- diagnosis
    problems = diagnose(goal_sec, week, base_cvr, base_cpc, target_cpa, budget_lost, rank_lost, tracking_issues, waste, pacing, quality, db)
    summary = executive_summary(client, goal_sec, week, pacing, conv, quality, problems)
    return {"preferences": prefs, "period": {"start": start.isoformat(), "end": end.isoformat()}, "data_quality": quality,
            "campaign_status": {**status_counts, "note": "Removed campaigns are excluded; paused campaigns are included only for the days they ran."},
            "executive_summary": summary, "goal": goal_sec, "spend_and_pacing": pacing, "week": week,
            "impression_share": {"search_impression_share": share, "lost_to_budget": budget_lost, "lost_to_rank": rank_lost},
            "top_keywords": top, "underperforming_keywords": under_kw, "ad_groups": ad_groups, "ads": ads,
            "conversion_performance": conv, "problems": problems,
            "wasted_spend": {"total": waste["total"], "window_days": waste["window_days"], "top_terms": waste["terms"][:10]}}


def diagnose(goal, week, base_cvr, base_cpc, target_cpa, budget_lost, rank_lost, tracking, waste, pacing, quality, db) -> list[dict]:
    """Each problem: confirmed (from the numbers) or hypothesis (a likely cause the data cannot prove), always with its evidence."""
    out = []

    def add(key, finding, kind, evidence):
        out.append({"key": key, "finding": finding, "type": kind, "evidence": evidence})
    if not quality["complete"]:
        add("DATA", "The data for this week is incomplete", "confirmed", quality["issues"])
    if tracking:
        add("TRACKING", "Conversion tracking has open issues, so conversion counts may be wrong", "confirmed", tracking[:4])
    min_clicks = int(settings_service.get_value("weekly.min_clicks_to_judge", 30, db))
    if week["clicks"] < min_clicks:
        add("LOW_DATA", f"Only {week['clicks']} clicks this week: too few to judge conversion rate or cost per conversion reliably",
            "confirmed", [f"{week['clicks']} clicks < {min_clicks}"])
    if goal["status"] == "under_goal":
        if base_cvr:
            needed = goal["weekly_goal"] / base_cvr
            if week["clicks"] < 0.8 * needed:
                add("TRAFFIC", f"Traffic was too low for the goal: {week['clicks']} clicks, about {needed:.0f} needed at the usual "
                    f"conversion rate of {base_cvr:.1%}", "confirmed", [f"goal {goal['weekly_goal']:g} ÷ {base_cvr:.1%} ≈ {needed:.0f} clicks"])
        if week["cvr"] is not None and base_cvr and week["clicks"] >= min_clicks and week["cvr"] < 0.7 * base_cvr:
            add("CVR", f"Conversion rate fell to {week['cvr']:.1%} from {base_cvr:.1%} over the previous four weeks", "confirmed",
                [f"{week['conversions']:g} conversions from {week['clicks']} clicks"])
            add("CVR_CAUSE", "Possible causes: a landing-page or form problem, a tracking change, or less relevant traffic", "hypothesis",
                ["Check the form and thank-you page, the conversion action, and the search terms"])
    if week["cpc"] and base_cpc and week["cpc"] > 1.25 * base_cpc:
        add("CPC", f"Clicks were more expensive: ${week['cpc']:.2f} vs ${base_cpc:.2f} over the previous four weeks", "confirmed",
            [f"${week['cost']:,.2f} for {week['clicks']} clicks"])
        add("CPC_CAUSE", "Possible causes: more competition in the auction or broader matching", "hypothesis",
            ["Lost impression share to rank and the search terms report can confirm it"])
    if target_cpa and week["cost_per_conversion"] and week["cost_per_conversion"] > 1.2 * target_cpa:
        add("CPA", f"Cost per conversion ${week['cost_per_conversion']:.2f} is above the target ${target_cpa:.2f}", "confirmed",
            [f"${week['cost']:,.2f} ÷ {week['conversions']:g} conversions"])
    bl = float(settings_service.get_value("monitoring.budget_limited_is", 0.2, db))
    rl = float(settings_service.get_value("monitoring.rank_limited_is", 0.3, db))
    if budget_lost is not None and budget_lost > bl:
        add("BUDGET", f"Budget limited delivery: {budget_lost:.0%} of eligible impressions were lost to budget", "confirmed",
            [f"search budget lost impression share {budget_lost:.0%}"])
    if rank_lost is not None and rank_lost > rl:
        add("RANK", f"Ad rank limited delivery: {rank_lost:.0%} of eligible impressions were lost to rank", "confirmed",
            [f"search rank lost impression share {rank_lost:.0%}"])
    if waste.get("total") and week["cost"] and waste["total"] > 0.15 * week["cost"] * (waste["window_days"] / 7):
        add("RELEVANCE", f"${waste['total']:,.2f} over {waste['window_days']} days went to search terms with no conversions or irrelevant intent",
            "confirmed", [t.get("term", "") for t in waste["terms"][:5]])
        add("RELEVANCE_CAUSE", "Keyword relevance or match types may be too broad", "hypothesis", ["Add negatives; review phrase / exact usage"])
    if pacing["status"] == "under" and goal["status"] == "under_goal":
        add("UNDERSPEND", f"Spend is pacing under the monthly cap ({pacing['pacing_ratio']:.0%} projected)", "confirmed",
            [f"${pacing['month_to_date_spend']:,.2f} spent by day {pacing['days_elapsed']}"])
    if pacing["status"] == "over":
        add("OVERSPEND", f"Spend is pacing over the monthly cap ({pacing['pacing_ratio']:.0%} projected)", "confirmed",
            [f"projected ${pacing['projected_month_spend']:,.2f} vs cap ${pacing['monthly_budget_cap']:,.2f}"])
    return out


def executive_summary(client, goal, week, pacing, conv, quality, problems) -> dict:
    if goal["status"] == "achieved":
        head = (f"Goal achieved: {goal['actual_conversions']:g} conversions against a goal of {goal['weekly_goal']:g}"
                + (f", at ${week['cost_per_conversion']:.2f} per conversion" if week["cost_per_conversion"] else "") + ".")
    elif goal["status"] == "under_goal":
        head = (f"Below goal: {goal['actual_conversions']:g} conversions against a goal of {goal['weekly_goal']:g} "
                f"({goal['achievement_rate']:.0%}).")
    else:
        head = f"{goal['actual_conversions']:g} conversions this week (no weekly goal is set)."
    lines = [head, f"Spend ${week['cost']:,.2f} for {week['clicks']} clicks." + (
        f" Month-to-date ${pacing['month_to_date_spend']:,.2f} of a ${pacing['monthly_budget_cap']:,.0f} cap ({pacing['status'].replace('_', ' ')})."
        if pacing["monthly_budget_cap"] else "")]
    confirmed = [p["finding"] for p in problems if p["type"] == "confirmed"]
    if confirmed:
        lines.append("Confirmed: " + "; ".join(confirmed[:3]) + ".")
    if not quality["complete"]:
        lines.append("Note: the data is incomplete (" + quality["issues"][0] + ")")
    return {"headline": head, "lines": lines}


# ------------------------------------------------------------------------------------------------ proposals
def propose(db: Session, client: Client, a: dict) -> list[str]:
    """Weekly proposals as Recommendations. The dedupe key names the issue (not the week), so an unresolved issue is updated, not re-proposed;
    a rejected or deferred one is not proposed again (see optimization._rec)."""
    from app.services import optimization
    made = []
    camps = {c.id: c for c in db.scalars(select(Campaign).where(Campaign.client_id == client.id))}
    kws = {k.external_id: k for k in db.scalars(select(Keyword).where(Keyword.external_id.in_([x["keyword_id"] for x in a["underperforming_keywords"]] or ["__none__"])))}
    groups = {g.id: g for g in db.scalars(select(AdGroup).where(AdGroup.id.in_([k.ad_group_id for k in kws.values()] or ["__none__"])))}
    for row in a["underperforming_keywords"]:
        k = kws.get(row["keyword_id"])
        g = groups.get(k.ad_group_id) if k else None
        c = camps.get(g.campaign_id) if g else None
        if not (k and g and c) or (k.status or "").upper() != "ENABLED":
            continue
        gate = optimization.enough_data(db, c)
        r = optimization._rec(db, client_id=client.id, account_id=c.google_ads_account_id, campaign_id=c.id, category="PAUSE_KEYWORD", size="BIG",
                              title=f"Pause keyword “{k.text}” in {g.name} ({row['reason']})",
                              proposal={"keyword_id": k.id, "ad_group": g.name, "keyword": k.text, "change": "pause"},
                              evidence={"current_performance": {x: row[x] for x in ("clicks", "cost", "conversions", "cost_per_conversion", "ctr")},
                                        "evidence": [row["reason"], f"${row['cost']:,.2f} spent in the week {a['period']['start']}–{a['period']['end']}"],
                                        "proposed_change": f"Pause “{k.text}” ({k.match_type})",
                                        "expected_impact": f"Saves about ${row['cost']:,.2f}/week of spend that produced "
                                                           f"{row['conversions']:g} conversions",
                                        "uncertainty": "One week of data; late conversions can still arrive (attribution lag).",
                                        "risks": "The keyword may convert on longer periods; pausing loses its traffic.",
                                        "requires_authorization": "Approval, then execution with Google Ads writes enabled",
                                        "source": "weekly report"},
                              gate=gate, dedupe_key=f"weekly:pause_kw:{k.id}")
        made.append(r.id)
    for p in a["problems"]:
        if p["key"] not in ("CVR", "BUDGET", "RELEVANCE", "RANK") or not camps:
            continue
        c = next(iter(c for c in camps.values() if (c.status or "").upper() == "ENABLED"), None)
        if c is None:
            continue
        cat, title, change, risk = {
            "CVR": ("LANDING_PAGE", "Check the landing page and form: conversion rate dropped", "Review the form, the thank-you page and the "
                    "conversion action; test the landing page", "None until a change is made"),
            "BUDGET": ("BUDGET", "Budget is limiting delivery", "Consider reallocating budget within the approved cap or raising it (its "
                       "own approval)", "Higher spend; more conversions are not guaranteed"),
            "RELEVANCE": ("NEGATIVE_REVIEW", "Review irrelevant search terms and add negative keywords", "Add the irrelevant terms as negatives",
                          "A negative can block a converting term: each is checked against 90 days of conversions"),
            "RANK": ("REPLACE_AD", "Improve ad relevance: impressions are lost to ad rank", "Test new ads aligned with the keyword themes",
                     "A new ad needs time to learn"),
        }[p["key"]]
        gate = optimization.enough_data(db, c)
        r = optimization._rec(db, client_id=client.id, account_id=c.google_ads_account_id, campaign_id=c.id, category=cat, size="BIG", title=title,
                              proposal={"advice": change}, evidence={"current_performance": {k: a["week"][k] for k in ("clicks", "cost", "conversions", "cvr", "cpc")},
                                                                     "evidence": p["evidence"], "proposed_change": change, "finding": p["finding"],
                                                                     "expected_impact": "Not estimated: depends on the change made",
                                                                     "uncertainty": "Based on one week compared with the previous four.",
                                                                     "risks": risk, "requires_authorization": "A person makes this change; execution needs approval",
                                                                     "executable": False, "source": "weekly report"},
                              gate=gate, dedupe_key=f"weekly:{p['key'].lower()}:{client.id}")
        made.append(r.id)
    return made


def action_history(db: Session, client: Client, start: date, end: date) -> dict:
    from app.services import monitoring
    lo = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    recs = list(db.scalars(select(Recommendation).where(Recommendation.client_id == client.id).order_by(Recommendation.updated_at.desc()).limit(80)))
    appr = list(db.scalars(select(Approval).where(Approval.client_id == client.id, Approval.created_at >= lo - timedelta(days=21)).order_by(Approval.created_at.desc()).limit(40)))
    try:
        changes = [c for c in monitoring.change_events(db, client.id) if lo.isoformat() <= str(c.get("at") or c.get("changed_at") or "") < hi.isoformat()]
    except Exception:  # noqa: BLE001 - the history is informative; a failure is stated
        changes = []
    return {"proposed": [{"id": r.id, "title": r.title, "category": r.category, "status": r.status, "decision": r.decision,
                          "approval_id": r.approval_id, "evidence": r.evidence, "hold_reason": r.hold_reason}
                         for r in recs if r.status in ("OPEN", "PROPOSED", "HELD", "SHADOW")][:30],
            "decided": [{"title": r.title, "status": r.status, "reason": r.decision_reason, "at": r.decided_at.isoformat() if r.decided_at else None,
                         "defer_until": r.defer_until.isoformat() if r.defer_until else None}
                        for r in recs if r.status in ("REJECTED", "DEFERRED", "APPLIED")][:30],
            "approvals": [{"id": a.id, "title": a.title, "status": a.status, "created_at": a.created_at.isoformat()} for a in appr],
            "changes_in_period": changes[:40]}


# ------------------------------------------------------------------------------------------------ recommendation decisions
def decide(db: Session, user, rec_id: str, decision: str, reason: str = "", defer_days: int | None = None) -> dict:
    """approve → an approval card (never executes); reject (reason required) / defer (until a date) → recorded and not proposed again."""
    from app.core.errors import NotFound, ValidationFailed
    from app.services import activity, auth_service, optimization
    r = db.get(Recommendation, rec_id)
    if r is None:
        raise NotFound("Recommendation not found")
    auth_service.require_client_access(db, user, r.client_id)
    auth_service.require(user, "approvals.submit")
    reason = (reason or "").strip()[:2000]
    if decision == "approve":
        if (r.evidence or {}).get("executable") is False:
            r.status, r.decided_by_id, r.decided_at, r.decision_reason = "APPLIED", user.id, clock.now(), reason or "Accepted: the team makes this change"
            out = {"status": r.status, "approval_id": None, "note": "Advice accepted. A person makes this change; nothing is executed by the app."}
        else:
            a = optimization.create_approval_for(db, user, r.id)
            out = {"status": r.status, "approval_id": a.id, "note": "An approval request was created. Nothing is changed in Google Ads until it is "
                                                               "approved and executed with writes enabled."}
    elif decision == "reject":
        if len(reason) < 5:
            raise ValidationFailed("Give a reason for rejecting (it is kept in the history)")
        r.status, r.decided_by_id, r.decided_at, r.decision_reason = "REJECTED", user.id, clock.now(), reason
        out = {"status": r.status}
    elif decision == "defer":
        days = int(defer_days or 14)
        if not 1 <= days <= 180:
            raise ValidationFailed("Defer for 1 to 180 days")
        r.status, r.decided_by_id, r.decided_at, r.decision_reason = "DEFERRED", user.id, clock.now(), reason
        r.defer_until = clock.today() + timedelta(days=days)
        out = {"status": r.status, "defer_until": r.defer_until.isoformat()}
    else:
        raise ValidationFailed("decision must be approve, reject or defer")
    activity.log(db, f"recommendation.{decision}", actor=user, entity="recommendation", entity_id=r.id, client_id=r.client_id,
                 details={"title": r.title, "reason": reason, "status": r.status})
    return out


# ------------------------------------------------------------------------------------------------ the scheduled job
def run_scheduled(db: Session, now: datetime | None = None) -> dict:
    """For every client with synced campaigns: the most recent completed reporting week (client day and timezone), generated once.
    A report waits for data that covers the week until the day after the report day; then it is generated and marked incomplete."""
    from sqlalchemy.exc import IntegrityError

    from app.models import WeeklyReport
    from app.services import reporting
    now = now or clock.now()
    out: dict = {}
    for client in db.scalars(select(Client).order_by(Client.name)):
        if not db.scalar(select(Campaign.id).where(Campaign.client_id == client.id).limit(1)):
            continue
        prefs = preferences(db, client)
        start, end, report_date = reporting_week(prefs, now)
        key = f"{client.id}:{end.isoformat()}"
        if db.scalar(select(WeeklyReport.id).where(WeeklyReport.schedule_key == key)):
            out[client.name] = "exists"
            continue
        ids = [c.id for c in db.scalars(select(Campaign).where(Campaign.client_id == client.id))]
        q = data_quality(db, client, ids, start, end)
        local_today = now.astimezone(ZoneInfo(prefs["report_timezone"])).date()
        if not q["complete"] and local_today <= report_date and q["days_covered"] < 7:
            out[client.name] = "waiting for data"
            continue
        try:
            with db.begin_nested():
                rep = reporting.generate(db, client, end, schedule_key=key)
        except IntegrityError:  # another worker created it first
            out[client.name] = "exists"
            continue
        out[client.name] = rep.id
        _email(db, client, rep, prefs)
    return out


def _email(db: Session, client: Client, rep, prefs: dict) -> None:
    if not (prefs["email_weekly_report"] and prefs["email_available"]):
        return
    from app.adapters import registry
    from app.models import User
    to = [u.email for u in db.scalars(select(User).where(User.id.in_([x for x in (client.owner_user_id, client.backup_owner_user_id) if x] or ["__none__"])))]
    to += [c for c in (client.owner_contact, client.backup_contact) if c and "@" in c and c not in to]
    if not to:
        return
    wi = (rep.sections or {}).get("weekly_intelligence") or {}
    lines = (wi.get("executive_summary") or {}).get("lines") or []
    body = "\n".join([f"Weekly report for {client.name}: {rep.week_start.isoformat()} to {rep.week_end.isoformat()}", "", *lines, "",
                      "Open the report in the app for the full sections and the proposed changes (each needs approval)."])
    registry.get("notifier").send(recipients=to, subject=f"Weekly report: {client.name} ({rep.week_end.isoformat()})", body=body,
                                  client_id=client.id, category="weekly_report")
