"""Read-only MCC verification report (`cli mcc-report`): every discovered advertiser account, linked to a client or not, with its
eligibility, monitoring sync outcome, GA4 association and write state, plus checks. Optionally refreshes discovery and runs the
read-only sync first. Never writes to Google Ads and never changes write settings."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import GoogleAdsAccount
from app.services import account_monitoring, mcc_service, settings_service


def report(db: Session, *, refresh: bool = False, sync: bool = False) -> dict:
    out: dict = {"refresh": None, "sync": None}
    if refresh:
        out["refresh"] = mcc_service.discover(db, None)
        db.commit()
    if sync:
        res = account_monitoring.sync_all(db)
        out["sync"] = {"skipped": res["skipped"]} if "skipped" in res else {"accounts": len(res)}
    mgr = mcc_service.effective_manager(db)
    accts = list(db.scalars(select(GoogleAdsAccount).order_by(GoogleAdsAccount.level, GoogleAdsAccount.descriptive_name)))
    rows = []
    for a in accts:
        ok, why = account_monitoring.eligibility(a)
        rows.append({"customer_id": a.customer_id, "name": a.descriptive_name, "manager": a.is_manager, "level": a.level,
                     "parent": a.parent_customer_id, "status": a.status, "linked_client": bool(a.client_id), "eligible": ok, "reason": why,
                     "sync_status": a.sync_status, "sync_error": a.sync_error or "", "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
                     "currency": a.currency_code, "ga4": a.ga4_property_id or "", "writes_allowed": a.writes_allowed})
    adv = [r for r in rows if not r["manager"]]
    eligible = [r for r in adv if r["eligible"]]
    unlinked = [r for r in eligible if not r["linked_client"]]
    synced = [r for r in eligible if r["sync_status"] in ("OK", "NO_DATA", "PARTIAL")]
    failed = [r for r in eligible if r["sync_status"] in ("FAILED", "AUTH_FAILED", "ACCESS_DENIED")]
    never = [r for r in eligible if r["sync_status"] == "NEVER"]
    mode = settings_service.get_value("operating_mode", "read_only", db)
    writes_key = bool(settings_service.get_value("real_writes_authorized", False, db))
    env_writes = bool(get_settings().GOOGLE_ADS_WRITES_ENABLED)
    checks = [
        ("a manager account is selected", bool(mgr["customer_id"]), f"{mgr['customer_id'] or 'none'} ({mgr['source'] or '-'})"),
        ("advertiser accounts were discovered", len(adv) > 0, f"{len(adv)} advertiser(s), {len(rows) - len(adv)} manager(s)"),
        ("eligible accounts exist", len(eligible) > 0, f"{len(eligible)} eligible, {len(adv) - len(eligible)} not monitored"),
        ("unlinked eligible accounts are monitored too", all(r["eligible"] for r in unlinked), f"{len(unlinked)} unlinked eligible account(s)"),
        ("every eligible account has been synced at least once", not never, f"{len(never)} never synced" + (" — run with --sync" if never else "")),
        ("sync failures are isolated and explained", all(r["sync_error"] for r in failed), f"{len(failed)} failed, {len(synced)} synced"),
        ("Google Ads writes stay disabled", mode == "read_only" and not writes_key and not env_writes,
         f"operating_mode={mode}, real_writes_authorized={writes_key}, GOOGLE_ADS_WRITES_ENABLED={env_writes}"),
    ]
    out.update({"manager": mgr, "accounts": rows, "counts": {"advertisers": len(adv), "eligible": len(eligible), "unlinked_eligible": len(unlinked),
                "synced": len(synced), "failed": len(failed), "never_synced": len(never)},
                "checks": [{"check": c, "ok": ok, "detail": d} for c, ok, d in checks]})
    return out
