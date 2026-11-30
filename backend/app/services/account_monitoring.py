"""MCC monitoring: every discovered advertiser account is a monitoring entity, with or without an internal client link.

Model (single source of truth = google_ads_accounts, upserted by mcc_service.discover):
  manager account   is_manager = True (never synced for metrics; its children are)
  advertiser        is_manager = False, reached through login_customer_id (the manager), stable customer_id
  internal client   optional association (client_id); monitoring never requires it, linking never changes the account record

Eligibility for automatic read-only sync: advertiser, ENABLED, seen in the latest discovery, no access error on its branch, not hidden,
monitoring enabled. Canceled / closed / suspended / inaccessible accounts keep their history but are not synced, and say why.
A failure in one account is recorded on that account (sync_status / sync_error) and never stops the others.
Metrics are aggregated per CURRENCY: spend in different currencies is never added together.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.models import Campaign, Client, GoogleAdsAccount, PerformanceSnapshot, User

STATUS_LABEL = {"NEVER": "Not synced yet", "OK": "Synced", "NO_DATA": "Synced, no metrics", "PARTIAL": "Synced with gaps", "FAILED": "Sync failed",
                "AUTH_FAILED": "Authentication failed", "ACCESS_DENIED": "No API access", "SKIPPED": "Not eligible"}


def eligibility(a: GoogleAdsAccount) -> tuple[bool, str]:
    if a.is_manager:
        return False, "Manager account (its advertiser accounts are monitored)"
    if (a.status or "").upper() != "ENABLED":
        return False, f"Account status is {a.status or 'UNKNOWN'} in Google Ads"
    if a.discovery_state != "ACTIVE":
        return False, "Not seen in the latest account discovery"
    if a.discovery_error:
        return False, f"Google Ads refused access to this account ({a.discovery_error})"
    if a.is_hidden:
        return False, "Hidden from the account list"
    if not a.monitoring_enabled:
        return False, "Monitoring is turned off for this account"
    return True, ""


def visible_accounts(db: Session, user: User | None) -> list[GoogleAdsAccount]:
    """Admins see every discovered account; other users see the accounts linked to the clients they can access."""
    from app.services import auth_service
    rows = list(db.scalars(select(GoogleAdsAccount).order_by(GoogleAdsAccount.descriptive_name, GoogleAdsAccount.customer_id)))
    if user is None:
        return rows
    ids = auth_service.accessible_client_ids(db, user)
    return rows if ids is None else [a for a in rows if a.client_id and a.client_id in ids]


def _classify(result: dict) -> str:
    """From what Google Ads actually returned (error codes), not from words in a message: a query or request error is not an
    authorization problem."""
    st = (result.get("status") or "").upper()
    if st == "SUCCEEDED":
        if result.get("partial_failures"):
            return "PARTIAL"
        return "OK" if (result.get("snapshots") or 0) > 0 else "NO_DATA"
    if st == "AUTH_FAILED":
        return "AUTH_FAILED"
    codes = [e.get("code", "") for e in ((result.get("google_ads") or {}).get("errors") or [])] + [str(result.get("code") or "")]
    if result.get("kind") == "permission_denied":  # the adapter raises it only for authorization / account-access codes
        return "ACCESS_DENIED"
    if any(c.startswith("authentication_error") for c in codes):
        return "AUTH_FAILED"
    if any(c.startswith("authorization_error") or c in ("USER_PERMISSION_DENIED", "CUSTOMER_NOT_ENABLED", "DEVELOPER_TOKEN_NOT_APPROVED")
           for c in codes):
        return "ACCESS_DENIED"
    return "FAILED"


def sync_account(db: Session, a: GoogleAdsAccount) -> dict:
    """One account's read-only sync; the outcome is stored on the account whatever happens."""
    from app.services import monitoring
    ok, why = eligibility(a)
    aid = a.id
    if not ok:
        a.sync_status, a.sync_error = "SKIPPED", why
        db.flush()
        return {"status": "SKIPPED", "reason": why}
    try:
        res = monitoring.daily_sync(db, a)
    except Exception as exc:  # noqa: BLE001 - recorded on this account; the next account still runs
        db.rollback()
        res = {"status": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    a = db.get(GoogleAdsAccount, aid)  # daily_sync may have rolled the session back
    a.sync_status = _classify(res)
    if a.sync_status == "PARTIAL":
        a.sync_error = "Synced; some supplementary data could not be read: " + "; ".join(
            f"{p['part']}: {p['error']}" for p in res.get("partial_failures") or [])[:1900]
    else:
        a.sync_error = "" if a.sync_status in ("OK", "NO_DATA") else (res.get("error") or "")[:2000]
    a.sync_attempted_at = clock.now()
    if a.sync_status in ("OK", "NO_DATA", "PARTIAL"):
        a.last_synced_at = clock.now()
    db.flush()
    return {"status": a.sync_status, "error": a.sync_error}


def sync_all(db: Session, *, only: list[str] | None = None) -> dict:
    """Every eligible advertiser account (or the given customer ids), each committed on its own. Idempotent: snapshots are upserted."""
    from app.adapters import registry
    from app.core.errors import IntegrationNotConfigured
    try:
        registry.get("google_ads")
    except IntegrationNotConfigured as exc:
        return {"skipped": exc.message}
    out = {}
    q = select(GoogleAdsAccount).where(GoogleAdsAccount.is_manager.is_(False))
    if only:
        q = q.where(GoogleAdsAccount.customer_id.in_(only))
    for a in list(db.scalars(q)):
        out[a.customer_id] = sync_account(db, a)
        db.commit()
    return out


def _metrics(db: Session, account_ids: list[str], start, end) -> dict[str, dict]:
    rows = db.execute(select(PerformanceSnapshot.google_ads_account_id, func.coalesce(func.sum(PerformanceSnapshot.impressions), 0),
                             func.coalesce(func.sum(PerformanceSnapshot.clicks), 0), func.coalesce(func.sum(PerformanceSnapshot.cost_micros), 0),
                             func.coalesce(func.sum(PerformanceSnapshot.conversions), 0), func.max(PerformanceSnapshot.fetched_at),
                             func.count(func.distinct(PerformanceSnapshot.date)))
                      .where(PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id.in_(account_ids or ["__none__"]),
                             PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)
                      .group_by(PerformanceSnapshot.google_ads_account_id)).all()
    return {r[0]: {"impressions": int(r[1]), "clicks": int(r[2]), "cost": round(float(r[3]) / 1e6, 2), "conversions": round(float(r[4]), 1),
                   "retrieved_at": r[5].isoformat() if r[5] else None, "days": int(r[6])} for r in rows}


def _kpis(impressions: float, clicks: float, cost: float, conversions: float, value: float | None) -> dict:
    """Totals plus derived rates; a rate whose denominator is zero is None (not zero), so "no activity" never reads as "0% CTR"."""
    impressions, clicks, cost, conversions = float(impressions or 0), float(clicks or 0), float(cost or 0), float(conversions or 0)
    value = float(value) if value is not None else None
    return {"impressions": int(impressions), "clicks": int(clicks), "cost": round(cost, 2), "conversions": round(conversions, 1),
            "conversion_value": round(value, 2) if value is not None else None,
            "ctr": round(clicks / impressions, 4) if impressions else None, "avg_cpc": round(cost / clicks, 2) if clicks else None,
            "cpa": round(cost / conversions, 2) if conversions else None,
            "conversion_rate": round(conversions / clicks, 4) if clicks else None}


def _window(db: Session, account_ids: list[str], start, end, *, by: str = "currency", accounts: dict | None = None) -> dict:
    """KPIs per currency (agency) or for one account, over [start, end], from stored CAMPAIGN snapshots."""
    rows = db.execute(select(PerformanceSnapshot.google_ads_account_id, func.coalesce(func.sum(PerformanceSnapshot.impressions), 0),
                             func.coalesce(func.sum(PerformanceSnapshot.clicks), 0), func.coalesce(func.sum(PerformanceSnapshot.cost_micros), 0),
                             func.coalesce(func.sum(PerformanceSnapshot.conversions), 0), func.sum(PerformanceSnapshot.conversion_value))
                      .where(PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id.in_(account_ids or ["__none__"]),
                             PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)
                      .group_by(PerformanceSnapshot.google_ads_account_id)).all()
    acc: dict[str, list] = {}
    for aid, imp, clk, cost, conv, val in rows:
        key = ((accounts or {}).get(aid) or "?") if by == "currency" else aid
        t = acc.setdefault(key, [0, 0, 0.0, 0.0, None, 0])
        t[0] += imp
        t[1] += clk
        t[2] += float(cost) / 1e6
        t[3] += float(conv)
        t[4] = (t[4] or 0.0) + float(val) if val is not None else t[4]
        t[5] += 1
    return {k: {**_kpis(*v[:5]), "accounts": v[5]} for k, v in acc.items()}


def _series(db: Session, account_ids: list[str], start, end, accounts: dict | None = None) -> dict[str, list[dict]]:
    """Daily totals per currency (never summed across currencies), with every day of the range present (a missing day is no data)."""
    rows = db.execute(select(PerformanceSnapshot.google_ads_account_id, PerformanceSnapshot.date, func.sum(PerformanceSnapshot.impressions),
                             func.sum(PerformanceSnapshot.clicks), func.sum(PerformanceSnapshot.cost_micros), func.sum(PerformanceSnapshot.conversions),
                             func.sum(PerformanceSnapshot.conversion_value))
                      .where(PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id.in_(account_ids or ["__none__"]),
                             PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)
                      .group_by(PerformanceSnapshot.google_ads_account_id, PerformanceSnapshot.date)).all()
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    out: dict[str, dict] = {}
    for aid, d, imp, clk, cost, conv, val in rows:
        cur = (accounts or {}).get(aid) or "?"
        t = out.setdefault(cur, {}).setdefault(d, [0, 0, 0.0, 0.0, None])
        t[0] += imp or 0
        t[1] += clk or 0
        t[2] += float(cost or 0) / 1e6
        t[3] += float(conv or 0)
        t[4] = (t[4] or 0.0) + float(val) if val is not None else t[4]
    return {cur: [{"date": d.isoformat(), "has_data": d in m, **({"impressions": int(m[d][0]), "clicks": int(m[d][1]), "cost": round(m[d][2], 2),
                                                                   "conversions": round(m[d][3], 1),
                                                                   "conversion_value": round(m[d][4], 2) if m[d][4] is not None else None}
                                                                  if d in m else {"impressions": None, "clicks": None, "cost": None,
                                                                                  "conversions": None, "conversion_value": None})}
                  for d in days] for cur, m in out.items()}


def _change(cur: dict | None, prev: dict | None) -> dict:
    """Relative change vs the previous period per metric (None when the previous value is missing or zero)."""
    out = {}
    for k in ("impressions", "clicks", "cost", "conversions", "conversion_value", "ctr", "avg_cpc", "cpa"):
        a, b = (cur or {}).get(k), (prev or {}).get(k)
        out[k] = round((a - b) / b, 4) if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b else None
    return out


def state_of(a: GoogleAdsAccount, m: dict | None) -> str:
    ok, _ = eligibility(a)
    if not ok:
        return "not_eligible"
    if a.sync_status == "NEVER":
        return "not_synced"
    if a.sync_status in ("AUTH_FAILED", "ACCESS_DENIED", "FAILED"):
        return {"AUTH_FAILED": "auth_failed", "ACCESS_DENIED": "access_denied", "FAILED": "sync_failed"}[a.sync_status]
    if not m or not (m["impressions"] or m["clicks"] or m["cost"]):
        return "no_metrics"
    return "ok"


def overview(db: Session, user: User | None, *, days: int = 30, q: str = "", state: str = "", page: int = 1, per_page: int = 50) -> dict:
    """The MCC overview: counts, per-currency totals, and one row per advertiser account (search, filter, paginate)."""
    from app.services import mcc_service
    end = clock.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    accounts = visible_accounts(db, user)
    advertisers = [a for a in accounts if not a.is_manager]
    metrics = _metrics(db, [a.id for a in advertisers], start, end)
    clients = {c.id: c.name for c in db.scalars(select(Client).where(Client.id.in_([a.client_id for a in advertisers if a.client_id] or ["__none__"])))}
    campaigns = dict(db.execute(select(Campaign.google_ads_account_id, func.count(Campaign.id)).where(
        Campaign.google_ads_account_id.in_([a.id for a in advertisers] or ["__none__"])).group_by(Campaign.google_ads_account_id)).all())
    rows = []
    for a in advertisers:
        ok, why = eligibility(a)
        m = metrics.get(a.id)
        rows.append({"id": a.id, "customer_id": a.customer_id, "name": a.descriptive_name or a.customer_id, "status": a.status,
                     "manager_customer_id": a.parent_customer_id or a.login_customer_id, "level": a.level, "currency": a.currency_code,
                     "time_zone": a.time_zone, "client_id": a.client_id, "client_name": clients.get(a.client_id), "eligible": ok,
                     "not_eligible_reason": why, "monitoring_enabled": a.monitoring_enabled, "sync_status": a.sync_status,
                     "sync_status_label": STATUS_LABEL.get(a.sync_status, a.sync_status), "sync_error": a.sync_error,
                     "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
                     "sync_attempted_at": a.sync_attempted_at.isoformat() if a.sync_attempted_at else None,
                     "campaigns": int(campaigns.get(a.id, 0)), "metrics": m, "state": state_of(a, m), "writes_allowed": a.writes_allowed,
                     "ga4_property_id": a.ga4_property_id or None, "ga4_property_name": a.ga4_property_name or None,
                     "ga4_association": a.ga4_association or None})
    cur_of = {a.id: a.currency_code for a in advertisers}
    ids = [a.id for a in advertisers]
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    now_k, prev_k = _window(db, ids, start, end, accounts=cur_of), _window(db, ids, prev_start, prev_end, accounts=cur_of)
    kpis_by_currency = [{"currency": c, **k, "previous": prev_k.get(c), "change": _change(k, prev_k.get(c))} for c, k in
                        sorted(now_k.items(), key=lambda x: -x[1]["accounts"])]
    status_counts = dict(db.execute(select(Campaign.status, func.count(Campaign.id)).where(
        Campaign.google_ads_account_id.in_(ids or ["__none__"])).group_by(Campaign.status)).all())
    attention = [{"customer_id": r["customer_id"], "name": r["name"], "reason": (
        r["sync_status_label"] + (f": {r['sync_error'][:200]}" if r["sync_error"] else "")) if r["sync_status"] in (
        "FAILED", "AUTH_FAILED", "ACCESS_DENIED", "PARTIAL") else "spend without conversions in this period"}
        for r in rows if r["eligible"] and (r["sync_status"] in ("FAILED", "AUTH_FAILED", "ACCESS_DENIED", "PARTIAL")
                                            or (r["metrics"] and r["metrics"]["cost"] > 0 and not r["metrics"]["conversions"]))]
    totals: dict[str, dict] = {}
    for r in rows:
        if r["metrics"]:
            t = totals.setdefault(r["currency"] or "?", {"currency": r["currency"], "accounts": 0, "cost": 0.0, "clicks": 0, "impressions": 0,
                                                         "conversions": 0.0})
            t["accounts"] += 1
            for k in ("cost", "clicks", "impressions", "conversions"):
                t[k] += r["metrics"][k]
    for t in totals.values():
        t["cost"], t["conversions"] = round(t["cost"], 2), round(t["conversions"], 1)
    counts = {"discovered": len(advertisers), "managers": sum(1 for a in accounts if a.is_manager),
              "eligible": sum(1 for r in rows if r["eligible"]), "synced": sum(1 for r in rows if r["sync_status"] in ("OK", "NO_DATA", "PARTIAL")),
              "failed": sum(1 for r in rows if r["sync_status"] in ("FAILED", "AUTH_FAILED", "ACCESS_DENIED")),
              "never_synced": sum(1 for r in rows if r["eligible"] and r["sync_status"] == "NEVER"),
              "linked": sum(1 for r in rows if r["client_id"]), "with_metrics": sum(1 for r in rows if r["state"] == "ok")}
    last = max((r["sync_attempted_at"] for r in rows if r["sync_attempted_at"]), default=None)
    ws = mcc_service.default_workspace(db)
    if q:
        ql = q.lower().replace("-", "")
        rows = [r for r in rows if ql in r["name"].lower() or ql in r["customer_id"] or ql in (r["client_name"] or "").lower()]
    if state:
        rows = [r for r in rows if r["state"] == state or (state == "eligible" and r["eligible"]) or (state == "unlinked" and not r["client_id"])]
    total_rows = len(rows)
    rows = rows[(page - 1) * per_page: page * per_page]
    return {"period": {"start": start.isoformat(), "end": end.isoformat(), "days": days,
                       "previous": {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
                       "note": "Each account's days are in its own time zone (as Google Ads reports them)."},
            "kpis_by_currency": kpis_by_currency, "series_by_currency": _series(db, ids, start, end, cur_of),
            "campaigns": {"active": int(status_counts.get("ENABLED", 0)), "paused": int(status_counts.get("PAUSED", 0)),
                          "other": int(sum(v for k, v in status_counts.items() if k not in ("ENABLED", "PAUSED")))},
            "attention": attention[:50],
            "counts": counts, "last_refresh": last,
            "totals_by_currency": sorted(totals.values(), key=lambda t: -t["accounts"]),
            "mixed_currencies": len(totals) > 1,
            "attribution_note": "Conversions are Google Ads conversions as reported per account (attribution settings differ per account and "
                                "late conversions can still be added); they are summed only within one currency group.",
            "manager": ({"customer_id": ws.google_ads_manager_customer_id, "name": ws.google_ads_manager_name,
                         "discovered_at": ws.accounts_discovered_at.isoformat() if ws.accounts_discovered_at else None,
                         "discovery_status": ws.discovery_status, "discovery_message": ws.discovery_message} if ws else None),
            "accounts": rows, "page": page, "per_page": per_page, "total": total_rows,
            "state": ("no_accounts" if not advertisers else "no_eligible" if not counts["eligible"] else
                      "not_synced" if not counts["synced"] and not counts["failed"] else "partial_failure" if counts["failed"] else
                      "no_metrics" if not counts["with_metrics"] else "ok")}


def account_detail(db: Session, user: User | None, customer_id: str, days: int = 30) -> dict:
    """One advertiser: KPIs vs the previous period, daily performance, campaigns, budget pacing, conversion tracking and alerts.
    From stored read-only snapshots; a day without a snapshot is "no data", never zero."""
    from app.core.errors import NotFound
    from app.models import ConversionAction
    from app.services import monitoring
    a = next((x for x in visible_accounts(db, user) if x.customer_id == customer_id.replace("-", "")), None)
    if a is None:
        raise NotFound("Account not found")
    end = monitoring.account_yesterday(a)
    start = end - timedelta(days=days - 1)
    prev_end, prev_start = start - timedelta(days=1), start - timedelta(days=days)
    now_k = _window(db, [a.id], start, end, by="account").get(a.id)
    prev_k = _window(db, [a.id], prev_start, prev_end, by="account").get(a.id)
    camps = list(db.scalars(select(Campaign).where(Campaign.google_ads_account_id == a.id).order_by(Campaign.name)))
    per = db.execute(select(PerformanceSnapshot.campaign_id, func.coalesce(func.sum(PerformanceSnapshot.impressions), 0),
                            func.coalesce(func.sum(PerformanceSnapshot.clicks), 0), func.coalesce(func.sum(PerformanceSnapshot.cost_micros), 0),
                            func.coalesce(func.sum(PerformanceSnapshot.conversions), 0), func.sum(PerformanceSnapshot.conversion_value))
                     .where(PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id == a.id,
                            PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end).group_by(PerformanceSnapshot.campaign_id)).all()
    pm = {r[0]: _kpis(r[1], r[2], float(r[3]) / 1e6, float(r[4]), float(r[5]) if r[5] is not None else None) for r in per}
    # budget pacing: month-to-date spend vs the enabled campaigns' daily budgets over the days elapsed (account time zone)
    month_start = end.replace(day=1)
    mtd = db.scalar(select(func.coalesce(func.sum(PerformanceSnapshot.cost_micros), 0)).where(
        PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id == a.id,
        PerformanceSnapshot.date >= month_start, PerformanceSnapshot.date <= end)) or 0
    daily_budget = sum((c.daily_budget_micros or 0) for c in camps if c.status == "ENABLED") / 1e6
    elapsed = (end - month_start).days + 1
    expected = round(daily_budget * elapsed, 2)
    pacing = {"month_to_date_spend": round(float(mtd) / 1e6, 2), "expected_to_date": expected, "daily_budget_total": round(daily_budget, 2),
              "days_elapsed": elapsed, "pace": round(float(mtd) / 1e6 / expected, 3) if expected else None,
              "note": "Month-to-date spend against the enabled campaigns' daily budgets for the days elapsed."}
    convs = list(db.scalars(select(ConversionAction).where(ConversionAction.google_ads_account_id == a.id)))
    enabled_conv = [c for c in convs if c.status == "ENABLED"]
    tracking = {"auto_tagging": a.auto_tagging_enabled, "conversion_actions": len(convs), "enabled": len(enabled_conv),
                "primary": sum(1 for c in enabled_conv if c.primary_for_goal),
                "status": ("not_read" if a.sync_status == "NEVER" else "none" if not enabled_conv else
                           "no_primary" if not any(c.primary_for_goal for c in enabled_conv) else "configured"),
                "actions": [{"name": c.name, "type": c.type, "category": c.category, "primary": c.primary_for_goal, "status": c.status} for c in convs][:20]}
    active = [c for c in camps if c.status == "ENABLED"]
    alerts = []
    if a.sync_status in ("FAILED", "AUTH_FAILED", "ACCESS_DENIED", "PARTIAL"):
        alerts.append({"level": "red" if a.sync_status != "PARTIAL" else "amber", "text": f"{STATUS_LABEL.get(a.sync_status)}: {a.sync_error}"})
    if tracking["status"] in ("none", "no_primary"):
        alerts.append({"level": "amber", "text": "No enabled primary conversion action: conversions and CPA cannot be measured."})
    if now_k and now_k["cost"] > 0 and not now_k["conversions"]:
        alerts.append({"level": "amber", "text": f"{now_k['cost']:,.2f} {a.currency_code} spent in this period without a recorded conversion."})
    if pacing["pace"] is not None and pacing["pace"] > 1.15:
        alerts.append({"level": "amber", "text": f"Spending ahead of budget this month ({pacing['pace']:.0%} of the expected amount)."})
    if pacing["pace"] is not None and pacing["pace"] < 0.6 and elapsed >= 7:
        alerts.append({"level": "blue", "text": f"Spending below budget this month ({pacing['pace']:.0%}): check limited campaigns or low demand."})
    ok, why = eligibility(a)
    failed = a.sync_status in ("FAILED", "AUTH_FAILED", "ACCESS_DENIED", "RATE_LIMITED")
    trace = monitoring.last_sync_trace(db, a)
    series = _series(db, [a.id], start, end, {a.id: a.currency_code}).get(a.currency_code) or [
        {"date": (start + timedelta(days=i)).isoformat(), "has_data": False, "impressions": None, "clicks": None, "cost": None, "conversions": None,
         "conversion_value": None} for i in range(days)]
    return {"customer_id": a.customer_id, "name": a.descriptive_name, "status": a.status, "currency": a.currency_code, "time_zone": a.time_zone,
            "client_id": a.client_id, "eligible": ok, "not_eligible_reason": why, "sync_status": a.sync_status,
            "sync_status_label": STATUS_LABEL.get(a.sync_status, a.sync_status), "sync_error": a.sync_error,
            "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
            "kpis": now_k, "previous": prev_k, "change": _change(now_k, prev_k),
            "campaigns": [{"id": c.id, "name": c.name, "status": c.status, "type": c.campaign_type,
                           "daily_budget": round((c.daily_budget_micros or 0) / 1e6, 2), "bidding_strategy": c.bidding_strategy,
                           **(pm.get(c.id) or _kpis(0, 0, 0.0, 0.0, None)), "has_data": c.id in pm} for c in camps],
            "campaign_counts": {"total": len(camps), "active": len(active), "paused": sum(1 for c in camps if c.status == "PAUSED")},
            # a failed or never-run sync is never presented as "no campaigns": that would claim something Google did not say
            "empty_state": ("sync_failed" if failed and not camps and not now_k else
                            "never_synced" if a.sync_status in (None, "", "NEVER") and not a.last_synced_at and not camps else
                            "no_campaigns" if not camps else "no_active_campaigns" if not active else "no_data" if not now_k else None),
            "stale": bool(failed and (camps or now_k)), "data_as_of": a.last_synced_at.isoformat() if a.last_synced_at else None,
            "sync_attempted_at": a.sync_attempted_at.isoformat() if a.sync_attempted_at else None,
            "sync_trace": trace,
            "series": series, "pacing": pacing, "tracking": tracking, "alerts": alerts,
            "change_events": [c for c in (monitoring.change_events(db, a.client_id) if a.client_id else [])][:20],
            "period": {"start": start.isoformat(), "end": end.isoformat(), "days": days,
                       "previous": {"start": prev_start.isoformat(), "end": prev_end.isoformat()}, "time_zone": a.time_zone}}
