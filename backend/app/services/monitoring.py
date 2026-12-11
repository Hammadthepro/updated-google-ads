"""Daily monitoring (step 10): pulls real results, re-downloads the last 30 days (conversion lag),
records search terms, calls and manual changes. Numbers come only from the adapter."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.adapters import registry
from app.adapters.base import AdapterError
from app.core import clock, tenancy
from app.core.errors import IntegrationNotConfigured
from app.models import (Business, CallRecord, Campaign, ChangeEvent, GoogleAdsAccount, JobRun, PerformanceSnapshot,
                        SearchTermRow)
from app.services import accounts_service, activity, measurement, settings_service

log = logging.getLogger("gaa.monitoring")
LEVELS = ("CAMPAIGN", "AD_GROUP", "KEYWORD", "AD")


SNAPSHOT_KEY = ("google_ads_account_id", "level", "entity_external_id", "date", "source_type")  # = the table's unique constraint
REQUIRED_LEVELS = ("CAMPAIGN",)  # campaign metrics are the sync; ad group / keyword / ad metrics are supplementary


class SyncStepFailed(Exception):
    """A required step failed; carries the step's trace record and the adapter error."""

    def __init__(self, op: dict, exc: AdapterError):
        super().__init__(op.get("error") or exc.message)
        self.op, self.exc = op, exc


def _op_record(operation: str, exc: AdapterError | None = None, rows: int | None = None) -> dict:
    if exc is None:
        return {"operation": operation, "status": "ok", "rows": rows}
    req = exc.details.get("request") or {}
    g = exc.details.get("google_ads") or {}
    return {"operation": exc.details.get("operation") or operation, "status": "failed", "error": _err_text(exc), "kind": exc.kind,
            "code": exc.details.get("code") or "", "request_id": g.get("request_id") or "", "grpc_status": g.get("grpc_status") or "",
            "google_errors": g.get("errors") or [], "customer_id": req.get("customer_id") or "",
            "login_customer_id": req.get("login_customer_id") or "", "resource": req.get("resource") or "", "query": req.get("query") or ""}


def _lock(db: Session, account: GoogleAdsAccount) -> None:
    """One sync per account at a time (PostgreSQL transaction-level advisory lock): a concurrent run waits, then upserts the same rows."""
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"monitoring.daily_sync:{account.id}"})


def upsert_snapshots(db: Session, account: GoogleAdsAccount, level: str, rows: list[dict], camp_map: dict, source: str) -> dict:
    """Write one level's rows idempotently. Rows are first de-duplicated by the table's complete unique key (the last row wins and the
    duplicate count is reported); then one INSERT … ON CONFLICT DO UPDATE per chunk refreshes metric values of existing days (late
    conversions) and inserts new ones. Concurrent runs cannot collide (same key → update). Returns {received, unique, duplicates}."""
    from app.models.base import new_id
    now = clock.now()
    by_key: dict[tuple, dict] = {}
    for r in rows:
        d = r["date"] if isinstance(r["date"], date) else date.fromisoformat(str(r["date"]))
        by_key[(str(r["entity_id"]), d)] = {
            "id": new_id(), "workspace_id": account.workspace_id or tenancy.platform_workspace_id(db), "google_ads_account_id": account.id, "client_id": account.client_id, "level": level,
            "entity_external_id": str(r["entity_id"])[:80], "date": d, "source_type": source,
            "campaign_id": camp_map.get(str(r.get("campaign_id") or "")),
            "impressions": int(r.get("impressions") or 0), "clicks": int(r.get("clicks") or 0), "cost_micros": int(r.get("cost_micros") or 0),
            "conversions": float(r.get("conversions") or 0), "conversion_value": r.get("conversion_value"),
            "form_conversions": float(r.get("form_conversions") or 0), "call_conversions": float(r.get("call_conversions") or 0),
            "search_impression_share": r.get("search_impression_share"), "budget_lost_is": r.get("search_budget_lost_impression_share"),
            "rank_lost_is": r.get("search_rank_lost_impression_share"), "fetched_at": now}
    values = list(by_key.values())
    updatable = [k for k in (values[0] if values else {}) if k not in ("id", *SNAPSHOT_KEY)]
    if values and db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        for i in range(0, len(values), 1000):
            stmt = pg_insert(PerformanceSnapshot.__table__).values(values[i:i + 1000])
            db.execute(stmt.on_conflict_do_update(index_elements=list(SNAPSHOT_KEY), set_={k: stmt.excluded[k] for k in updatable}))
    elif values:  # other databases (not used in production): the same semantics through the ORM
        existing = {(s.entity_external_id, s.date): s for s in db.scalars(select(PerformanceSnapshot).where(
            PerformanceSnapshot.google_ads_account_id == account.id, PerformanceSnapshot.level == level,
            PerformanceSnapshot.source_type == source, PerformanceSnapshot.date.in_({v["date"] for v in values})))}
        for v in values:
            row = existing.get((v["entity_external_id"], v["date"]))
            if row is None:
                db.add(PerformanceSnapshot(**v))
            else:
                for k in updatable:
                    setattr(row, k, v[k])
    db.flush()
    return {"received": len(rows), "unique": len(values), "duplicates": len(rows) - len(values),
            "keys": {(v["entity_external_id"], v["date"]) for v in values}}


def _stored(db: Session, account: GoogleAdsAccount, level: str, source: str, keys: set, since) -> int:
    """How many of this run's keys are in the database with this run's fetch time: the proof the sync stored what it read."""
    if not keys:
        return 0
    found = set(db.execute(select(PerformanceSnapshot.entity_external_id, PerformanceSnapshot.date).where(
        PerformanceSnapshot.google_ads_account_id == account.id, PerformanceSnapshot.level == level,
        PerformanceSnapshot.source_type == source, PerformanceSnapshot.fetched_at >= since,
        PerformanceSnapshot.date.in_({d for _, d in keys}))).all())
    return len(keys & {(e, d) for e, d in found})


def _replace_terms(db: Session, account: GoogleAdsAccount, window: int, terms: list[dict], source: str) -> None:
    """Replace one window's search terms (only after they were read successfully), one row per unique key."""
    ads_source = source
    db.execute(delete(SearchTermRow).where(SearchTermRow.google_ads_account_id == account.id, SearchTermRow.window_days == window))
    db.flush()
    merged: dict[tuple, dict] = {}
    for t in terms:  # one row per unique key (campaign, ad group, term) for this window
        merged[(t["campaign_id"], t["ad_group_id"], t["term"][:300])] = t
    for (cmp, grp, term), t in merged.items():
        db.add(SearchTermRow(google_ads_account_id=account.id, client_id=account.client_id, campaign_external_id=cmp,
                             ad_group_external_id=grp, term=term, matched_keyword=t.get("matched_keyword") or "",
                             window_days=window, impressions=t["impressions"], clicks=t["clicks"], cost_micros=t["cost_micros"],
                             conversions=t["conversions"] or 0,
                             last_conversion_date=date.fromisoformat(t["last_conversion_date"]) if t.get("last_conversion_date") else None,
                             source_type=ads_source))
    db.flush()


def _tail(db: Session, account: GoogleAdsAccount, ads, start, end, optional) -> None:
    """Supplementary reads: 90-day conversions onto search terms, call records, change history (each optional)."""
    # conversions_90d onto the 30-day rows (used by negative safety checks)
    conv90 = {(r.ad_group_external_id, r.term): r.conversions for r in db.scalars(select(SearchTermRow).where(
        SearchTermRow.google_ads_account_id == account.id, SearchTermRow.window_days == 90))}
    for r in db.scalars(select(SearchTermRow).where(SearchTermRow.google_ads_account_id == account.id, SearchTermRow.window_days == 30)):
        r.conversions_90d = conv90.get((r.ad_group_external_id, r.term), r.conversions)
    for c in optional("call records", lambda: ads.get_call_records(account.customer_id, start, end)) or []:
        if not db.scalar(select(CallRecord.id).where(CallRecord.external_id == c["id"])):
            db.add(CallRecord(google_ads_account_id=account.id, campaign_external_id=c["campaign_id"], external_id=c["id"],
                              started_at=datetime.fromisoformat(c["start_call_date_time"]),
                              duration_seconds=c["call_duration_seconds"], status=c["call_status"], source_type=ads.source))
            db.flush()
    for e in optional("change history", lambda: ads.get_change_events(account.customer_id, (clock.now() - timedelta(days=29)).isoformat())) or []:
        if not db.scalar(select(ChangeEvent.id).where(ChangeEvent.external_id == e["id"])):
            db.add(ChangeEvent(google_ads_account_id=account.id, external_id=e["id"], resource_name=e["change_resource_name"],
                               change_type=e["resource_change_operation"], user_email=e["user_email"], client_type=e["client_type"],
                               changed_at=datetime.fromisoformat(e["change_date_time"]),
                               made_outside_app=e["client_type"] != "GOOGLE_ADS_API", details=e.get("details") or {},
                               source_type=ads.source))
            db.flush()


def daily_sync(db: Session, account: GoogleAdsAccount) -> dict:
    """Read-only sync of one advertiser. Repeatable: snapshots are upserted on the full unique key, so re-syncing the last 30 days (or
    overlapping windows, or two runs at once) updates values instead of inserting duplicates.

    Each step is traced (operation, rows, or Google's error code, request id, resource and GAQL). Campaigns and campaign metrics are
    required; every other read is supplementary and its failure gives PARTIAL. A failed step rolls back only its own savepoint:
    data already stored — by this run or earlier ones — is never erased. The sync is SUCCEEDED only when every row read was stored."""
    ads = registry.get("google_ads")
    job = JobRun(job="monitoring.daily_sync", client_id=account.client_id, status="RUNNING")
    db.add(job)
    db.flush()
    ops: list[dict] = []
    partial: list[dict] = []
    started = clock.now()

    def optional_failed(operation: str, exc: AdapterError):
        rec = _op_record(operation, exc)
        ops.append(rec)
        partial.append({"part": rec["operation"], "error": rec["error"], "code": rec["code"], "google_ads": exc.details.get("google_ads")})
        log.warning("daily sync %s: %s failed: %s", account.customer_id, operation, exc.to_dict())

    def optional(what: str, fn):
        try:
            res = fn()
            ops.append(_op_record(what, rows=len(res) if isinstance(res, list) else None))
            return res
        except AdapterError as exc:
            optional_failed(what, exc)
            return None
    try:
        _lock(db, account)
        previous_sync = account.last_synced_at
        try:
            with db.begin_nested():  # rolled back on any error: the previous mirror stays
                counts = accounts_service.sync_account(db, account, on_partial=optional_failed)
        except AdapterError as exc:
            raise SyncStepFailed(_op_record(exc.details.get("operation") or "account structure", exc), exc) from exc
        account.last_synced_at = previous_sync  # the structure read is not the monitoring sync; success is set by the caller
        ops.append({"operation": "campaigns (list_campaigns)", "status": "ok", "rows": counts.get("campaigns")})
        end = account_yesterday(account)  # the account's own time zone: Google reports days in it
        first = not db.scalar(select(PerformanceSnapshot.id).where(PerformanceSnapshot.google_ads_account_id == account.id).limit(1))
        start = end - timedelta(days=(89 if first else 29))  # 90 days of history on the first sync, then the last 30 (late conversions)
        camp_map = {c.external_id: c.id for c in db.scalars(select(Campaign).where(Campaign.google_ads_account_id == account.id))}
        n, stored, dupes = 0, 0, 0
        for level in LEVELS:
            op = f"{level.lower()} metrics (get_metrics {level})"
            try:
                rows = ads.get_metrics(account.customer_id, start, end, level)
            except AdapterError as exc:
                exc.details.setdefault("operation", op)
                if level in REQUIRED_LEVELS:
                    raise SyncStepFailed(_op_record(op, exc), exc) from exc
                optional_failed(op, exc)
                continue
            with db.begin_nested():
                res = upsert_snapshots(db, account, level, rows, camp_map, ads.source)
                if level in ("KEYWORD", "AD") and any("~" in k for k, _ in res["keys"]):
                    # rows stored before migration 0022 used the bare criterion / ad id; this window has just been re-read completely
                    db.execute(delete(PerformanceSnapshot).where(
                        PerformanceSnapshot.google_ads_account_id == account.id, PerformanceSnapshot.level == level,
                        PerformanceSnapshot.source_type == ads.source, PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end,
                        ~PerformanceSnapshot.entity_external_id.contains("~")))
            got = _stored(db, account, level, ads.source, res["keys"], started)
            ops.append({"operation": op, "status": "ok" if got == res["unique"] else "incomplete", "rows": res["received"],
                        "unique": res["unique"], "duplicates_merged": res["duplicates"], "stored": got})
            n, stored, dupes = n + res["unique"], stored + got, dupes + res["duplicates"]
        if stored != n:
            raise RuntimeError(f"stored {stored} of {n} performance rows")
        for window in (30, 90):
            terms = optional(f"search terms ({window} days)", lambda w=window: ads.get_search_terms(account.customer_id, end - timedelta(days=w - 1), end))
            if terms is None:
                continue  # the previous rows of this window are kept
            with db.begin_nested():
                _replace_terms(db, account, window, terms, ads.source)
        with db.begin_nested():
            _tail(db, account, ads, start, end, optional)
            anomalies = detect_anomalies(db, account)
        job.status, job.details = "SUCCEEDED", {"snapshots": n, "stored": stored, "duplicates_merged": dupes, "anomalies": anomalies,
                                                "partial_failures": partial, "operations": ops,
                                                "window": {"start": start.isoformat(), "end": end.isoformat()}}
    except SyncStepFailed as f:
        log.warning("daily sync for %s failed at %s: %s", account.customer_id, f.op["operation"], f.exc.to_dict())
        ops.append(f.op)
        job.status = {"auth_failure": "AUTH_FAILED", "rate_limited": "RATE_LIMITED"}.get(f.exc.kind, "FAILED")
        job.error = f"{f.op['operation']}: {f.op['error']}"
        job.details = {"google_ads": f.exc.details.get("google_ads"), "request": f.exc.details.get("request"), "code": f.op["code"],
                       "kind": f.exc.kind, "failed_operation": f.op, "operations": ops, "partial_failures": partial}
    except Exception as exc:  # noqa: BLE001 - a database or programming error: recorded with its type, the stored data stays
        log.exception("daily sync for %s failed", account.customer_id)
        job.status, job.error = "FAILED", f"{type(exc).__name__}: {str(exc)[:600]}"
        job.details = {"kind": "internal", "operations": ops, "partial_failures": partial}
    job.details = {**(job.details or {}), "account_id": account.id, "customer_id": account.customer_id}
    job.finished_at = clock.now()
    activity.log(db, "monitoring.daily_sync", entity="google_ads_account", entity_id=account.id, client_id=account.client_id,
                 details={"status": job.status, "error": job.error}, integration_mode=accounts_service.adapter_mode())
    db.flush()
    return {"status": job.status, "error": job.error, **(job.details or {})}


def last_sync_trace(db: Session, account: GoogleAdsAccount) -> dict | None:
    """The latest sync job of this account: status, error, the failed operation (code, request id, resource, GAQL) and every step."""
    for j in db.scalars(select(JobRun).where(JobRun.job == "monitoring.daily_sync").order_by(JobRun.started_at.desc()).limit(300)):
        d = j.details or {}
        if d.get("account_id") == account.id:
            return {"status": j.status, "error": j.error, "started_at": j.started_at.isoformat() if j.started_at else None,
                    "failed_operation": d.get("failed_operation"), "operations": d.get("operations") or [],
                    "partial_failures": d.get("partial_failures") or [], "window": d.get("window"),
                    "stored": d.get("stored"), "duplicates_merged": d.get("duplicates_merged")}
    return None


def account_yesterday(account: GoogleAdsAccount):
    """Yesterday in the advertiser's own time zone (Google Ads segments dates by it); the server clock's day otherwise."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        tz = ZoneInfo(account.time_zone) if account.time_zone else None
    except (ZoneInfoNotFoundError, ValueError):
        tz = None
    today = clock.now().astimezone(tz).date() if tz else clock.today()
    return today - timedelta(days=1)


def _err_text(exc: AdapterError) -> str:
    """The adapter's message plus the request context (advertiser, manager, resource) and Google's error code: never credentials."""
    req = exc.details.get("request") or {}
    ctx = ", ".join(x for x in (f"advertiser {req['customer_id']}" if req.get("customer_id") else "",
                                f"manager {req['login_customer_id']}" if req.get("login_customer_id") else "",
                                f"resource {req['resource']}" if req.get("resource") else "",
                                f"code {exc.details['code']}" if exc.details.get("code") else "") if x)
    return f"{exc.message}" + (f" [{ctx}]" if ctx else "")


def detect_anomalies(db: Session, account: GoogleAdsAccount) -> list[str]:
    mult = float(settings_service.get_value("monitoring.anomaly_multiple", 2.0, db))
    out = []
    yesterday = clock.today() - timedelta(days=1)
    for c in db.scalars(select(Campaign).where(Campaign.google_ads_account_id == account.id, Campaign.status == "ENABLED")):
        rows = {s.date: s for s in db.scalars(select(PerformanceSnapshot).where(
            PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.entity_external_id == c.external_id,
            PerformanceSnapshot.google_ads_account_id == account.id, PerformanceSnapshot.date >= yesterday - timedelta(days=14)))}
        prior = [rows[d].cost_micros for d in rows if d < yesterday]
        if yesterday in rows and len(prior) >= 7:
            avg = sum(prior) / len(prior)
            y = rows[yesterday].cost_micros
            if avg and (y > mult * avg or y < avg / mult):
                out.append(f"{c.name}: yesterday spend ${y / 1e6:,.2f} vs 14-day average ${avg / 1e6:,.2f}")
    if out:
        registry.get("notifier").send(recipients=["team"], subject=f"Spend anomaly for {account.descriptive_name}",
                                      body="\n".join(out), client_id=account.client_id, category="anomaly")
    return out


# ------------------------------------------------------------------ read models for the Monitor screen
def campaign_summary(db: Session, client_id: str, days: int = 30) -> list[dict]:
    end = clock.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    camps = list(db.scalars(select(Campaign).where(Campaign.client_id == client_id).order_by(Campaign.name)))
    out = []
    for c in camps:
        q = select(func.sum(PerformanceSnapshot.impressions), func.sum(PerformanceSnapshot.clicks), func.sum(PerformanceSnapshot.cost_micros),
                   func.sum(PerformanceSnapshot.conversions), func.avg(PerformanceSnapshot.search_impression_share),
                   func.avg(PerformanceSnapshot.budget_lost_is), func.avg(PerformanceSnapshot.rank_lost_is),
                   func.max(PerformanceSnapshot.source_type)).where(
            PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.entity_external_id == c.external_id,
            PerformanceSnapshot.google_ads_account_id == c.google_ads_account_id,
            PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= end)
        imp, clicks, cost, conv, sis, blis, rlis, src = db.execute(q).one()
        sis, blis, rlis = (float(x) if x is not None else None for x in (sis, blis, rlis))
        clicks, cost, conv = int(clicks or 0), float(cost or 0) / 1e6, float(conv or 0)
        out.append({"campaign_id": c.id, "name": c.name, "status": c.status, "type": c.campaign_type, "read_only": c.is_read_only,
                    "business_id": c.business_id, "impressions": int(imp or 0), "clicks": clicks, "cost": round(cost, 2),
                    "conversions": round(conv, 1), "ctr": round(clicks / imp, 4) if imp else None,
                    "cpc": round(cost / clicks, 2) if clicks else None, "cvr": round(conv / clicks, 4) if clicks else None,
                    "cost_per_conversion": round(cost / conv, 2) if conv else None,
                    "search_impression_share": round(sis, 3) if sis is not None else None,
                    "budget_lost_is": round(blis, 3) if blis is not None else None,
                    "rank_lost_is": round(rlis, 3) if rlis is not None else None,
                    "daily_budget": c.daily_budget_micros / 1e6, "weekly_target": c.weekly_conversion_target,
                    "created_by_app": c.created_by_app, "source_type": src or c.source_type, "window_days": days})
    return out


def daily_series(db: Session, campaign: Campaign, days: int = 30) -> list[dict]:
    end = clock.today() - timedelta(days=1)
    rows = db.scalars(select(PerformanceSnapshot).where(
        PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.entity_external_id == campaign.external_id,
        PerformanceSnapshot.google_ads_account_id == campaign.google_ads_account_id,
        PerformanceSnapshot.date >= end - timedelta(days=days - 1)).order_by(PerformanceSnapshot.date))
    return [{"date": r.date.isoformat(), "clicks": r.clicks, "cost": round(r.cost_micros / 1e6, 2), "conversions": round(r.conversions, 1),
             "source_type": r.source_type} for r in rows]


def wasted_spend(db: Session, client_id: str) -> dict:
    min_clicks = int(settings_service.get_value("wasted.min_clicks", 10, db))
    window = int(settings_service.get_value("wasted.window_days", 30, db))
    rows = list(db.scalars(select(SearchTermRow).where(SearchTermRow.client_id == client_id, SearchTermRow.window_days == 30,
                                                       SearchTermRow.clicks >= min_clicks, SearchTermRow.conversions == 0)
                           .order_by(SearchTermRow.cost_micros.desc())))
    camps = {c.external_id: c.name for c in db.scalars(select(Campaign).where(Campaign.client_id == client_id))}
    return {"window_days": window, "min_clicks": min_clicks,
            "total": round(sum(r.cost_micros for r in rows) / 1e6, 2),
            "terms": [{"term": r.term, "campaign": camps.get(r.campaign_external_id, r.campaign_external_id), "clicks": r.clicks,
                       "cost": round(r.cost_micros / 1e6, 2), "conversions_90d": r.conversions_90d, "source_type": r.source_type}
                      for r in rows[:100]]}


def search_terms(db: Session, client_id: str, limit: int = 200) -> list[dict]:
    camps = {c.external_id: c.name for c in db.scalars(select(Campaign).where(Campaign.client_id == client_id))}
    rows = db.scalars(select(SearchTermRow).where(SearchTermRow.client_id == client_id, SearchTermRow.window_days == 30)
                      .order_by(SearchTermRow.clicks.desc()).limit(limit))
    return [{"term": r.term, "campaign": camps.get(r.campaign_external_id, r.campaign_external_id), "ad_group_id": r.ad_group_external_id,
             "matched_keyword": r.matched_keyword, "clicks": r.clicks, "cost": round(r.cost_micros / 1e6, 2), "conversions": r.conversions,
             "conversions_90d": r.conversions_90d, "source_type": r.source_type} for r in rows]


def change_events(db: Session, client_id: str) -> list[dict]:
    accts = [a.id for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id == client_id))]
    scope = ChangeEvent.google_ads_account_id.in_(accts or ["-"])
    recent = list(db.scalars(select(ChangeEvent).where(scope).order_by(ChangeEvent.changed_at.desc()).limit(100)))
    # changes made outside this app matter most (they can conflict with approved work), so they are never pushed out by the app's own writes
    outside = list(db.scalars(select(ChangeEvent).where(scope, ChangeEvent.made_outside_app.is_(True)).order_by(ChangeEvent.changed_at.desc()).limit(100)))
    seen, rows = set(), []
    for r in sorted(recent + outside, key=lambda r: r.changed_at, reverse=True):
        if r.id not in seen:
            seen.add(r.id)
            rows.append(r)
    return [{"resource": r.resource_name, "change": r.change_type, "user": r.user_email, "client_type": r.client_type,
             "changed_at": r.changed_at.isoformat(), "made_outside_app": r.made_outside_app, "source_type": r.source_type} for r in rows]


def calls_summary(db: Session, client_id: str) -> dict:
    accts = [a.id for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id == client_id))]
    rows = list(db.scalars(select(CallRecord).where(CallRecord.google_ads_account_id.in_(accts or ["-"]),
                                                    CallRecord.started_at >= clock.now() - timedelta(days=30))))
    min_len = int(settings_service.get_value("measurement.call_min_seconds", 60, db))
    missed = sum(1 for r in rows if r.status == "MISSED")
    short = sum(1 for r in rows if r.status == "ANSWERED" and r.duration_seconds < min_len)
    return {"calls": len(rows), "missed": missed, "short": short, "missed_rate": round(missed / len(rows), 3) if rows else None,
            "min_seconds": min_len}


def audit_measurement_all(db: Session) -> int:
    n = 0
    for b in db.scalars(select(Business)):
        if b.website_url:
            measurement.audit(db, b)
            n += 1
    return n


def run_daily_all(db: Session) -> dict:
    out = {}
    try:
        registry.get("google_ads")
    except IntegrationNotConfigured as exc:
        db.add(JobRun(job="monitoring.daily_sync", status="NOT_CONFIGURED", error=exc.message, finished_at=clock.now()))
        db.flush()
        return {"skipped": exc.message}
    # Every eligible advertiser account of the MCC, linked to an internal client or not (account_monitoring decides eligibility and
    # records each account's outcome; one failure never stops the others).
    from app.services import account_monitoring
    out = account_monitoring.sync_all(db)
    return out


# ------------------------------------------------------------------ data freshness (what the UI shows next to every number)
def data_status(db: Session, client_id: str) -> dict:
    """Is the data on screen current, historical, missing, or blocked by a missing integration?

    state: not_configured | no_account | no_data | data_available | historical | failed
    `retrieved_at` is always the time the data was ACTUALLY retrieved from Google Ads, never the time of the last attempt.
    """
    try:
        registry.get("google_ads")
    except IntegrationNotConfigured as exc:
        return {"state": "not_configured", "message": exc.message, "retrieved_at": None, "last_attempt": None}
    accounts = list(db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id == client_id)))
    if not accounts:
        return {"state": "no_account", "message": "No Google Ads account is linked to this client yet.", "retrieved_at": None, "last_attempt": None}
    ids = [a.id for a in accounts]
    newest = db.scalar(select(func.max(PerformanceSnapshot.fetched_at)).where(PerformanceSnapshot.google_ads_account_id.in_(ids)))
    last = db.scalar(select(JobRun).where(JobRun.job == "monitoring.daily_sync", JobRun.client_id == client_id).order_by(JobRun.created_at.desc()).limit(1))
    attempt = {"at": (last.finished_at or last.started_at).isoformat(), "status": last.status, "message": last.error} if last else None
    if last and last.status != "SUCCEEDED":
        return {"state": "historical" if newest else "failed", "retrieved_at": newest.isoformat() if newest else None, "last_attempt": attempt,
                "message": (f"Showing data retrieved on {newest:%Y-%m-%d %H:%M} UTC. The latest refresh failed: {last.error}" if newest
                            else f"Google Ads data could not be retrieved: {last.error}")}
    if not newest:
        return {"state": "no_data", "message": "Google Ads is connected but no data has been retrieved yet.", "retrieved_at": None, "last_attempt": attempt}
    return {"state": "data_available", "message": "", "retrieved_at": newest.isoformat(), "last_attempt": attempt}


# ------------------------------------------------------------------ live charts (Overview and Monitoring)
def performance_series(db: Session, client_ids: list[str], days: int = 30) -> dict:
    """Daily campaign-level totals over the last `days` days (today included, partial until the day ends), from the stored Google Ads
    snapshots. Every day of the window is present (no activity = 0). Spend is kept per account currency and never summed across
    currencies; clicks, impressions and conversions are. `campaigns`: each campaign's own daily points, largest spend first."""
    from app.services import currency
    days = max(1, min(int(days or 30), 90))
    today = clock.today()
    start = today - timedelta(days=days - 1)
    dates = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    accts = {a.id: a for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id.in_(client_ids or ["-"])))}
    cur_of = {aid: (a.currency_code or currency.DEFAULT).upper() for aid, a in accts.items()}
    camps = {(c.google_ads_account_id, c.external_id): c for c in db.scalars(select(Campaign).where(Campaign.google_ads_account_id.in_(list(accts) or ["-"])))}
    rows = db.execute(select(PerformanceSnapshot.date, PerformanceSnapshot.google_ads_account_id, PerformanceSnapshot.entity_external_id,
                             func.sum(PerformanceSnapshot.impressions), func.sum(PerformanceSnapshot.clicks),
                             func.sum(PerformanceSnapshot.cost_micros), func.sum(PerformanceSnapshot.conversions))
                      .where(PerformanceSnapshot.level == "CAMPAIGN", PerformanceSnapshot.google_ads_account_id.in_(list(accts) or ["-"]),
                             PerformanceSnapshot.date >= start, PerformanceSnapshot.date <= today)
                      .group_by(PerformanceSnapshot.date, PerformanceSnapshot.google_ads_account_id, PerformanceSnapshot.entity_external_id)).all()
    totals = {d: {"date": d, "impressions": 0, "clicks": 0, "conversions": 0.0} for d in dates}
    spend: dict[str, dict[str, float]] = {}
    per_camp: dict[tuple, dict] = {}
    for day, aid, ext, imp, clicks, cost, conv in rows:
        d, cur, cost = day.isoformat(), cur_of.get(aid, currency.DEFAULT), float(cost or 0) / 1e6
        t = totals[d]
        t["impressions"] += int(imp or 0)
        t["clicks"] += int(clicks or 0)
        t["conversions"] += float(conv or 0)
        spend.setdefault(cur, {x: 0.0 for x in dates})[d] += cost
        c = camps.get((aid, ext))
        key = (aid, ext)
        pc = per_camp.setdefault(key, {"campaign_id": c.id if c else None, "name": c.name if c else ext, "currency": cur,
                                       "points": {x: {"date": x, "cost": 0.0, "clicks": 0, "conversions": 0.0} for x in dates}})
        p = pc["points"][d]
        p["cost"] += cost
        p["clicks"] += int(clicks or 0)
        p["conversions"] += float(conv or 0)
    for t in totals.values():
        t["conversions"] = round(t["conversions"], 1)
    campaigns = []
    for pc in per_camp.values():
        pts = [{**p, "cost": round(p["cost"], 2), "conversions": round(p["conversions"], 1)} for p in pc["points"].values()]
        campaigns.append({**pc, "points": pts, "total_cost": round(sum(p["cost"] for p in pts), 2)})
    campaigns.sort(key=lambda c: (-c["total_cost"], c["name"]))
    synced = db.scalar(select(func.max(PerformanceSnapshot.fetched_at)).where(PerformanceSnapshot.google_ads_account_id.in_(list(accts) or ["-"])))
    return {"days": days, "dates": dates, "totals": list(totals.values()),
            "spend": [{"currency": cur, "points": [{"date": d, "cost": round(v, 2)} for d, v in pts.items()]} for cur, pts in sorted(spend.items())],
            "campaigns": campaigns, "last_synced": synced.isoformat() if synced else None, "as_of": clock.now().isoformat()}
