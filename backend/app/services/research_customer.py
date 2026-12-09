"""Which Google Ads advertiser account Keyword Planner research runs under, chosen per request (never a global "active account").

Order:
  1. a customer the team picked for this request: it must be a discovered advertiser the user can see; if the client has its own linked
     account(s) and the pick is not one of them, it is refused unless the team confirms the override (a manual ID never silently
     replaces the client's context);
  2. the business's saved research association (Business.research_customer_id, set when the team chose among several accounts);
  3. the client's single eligible linked advertiser account (automatic, unambiguous);
  4. the workspace's configured research customer (the earlier setting, kept as a fallback), only when it is a discovered, active
     advertiser (a configured ID is never assumed reachable);
  otherwise "ambiguous" (several candidates: the team chooses) or "missing" (discover, link, or enter an ID).
The login-customer-id is always the manager through which that advertiser is reached (discovery), else the selected manager.
Choosing an account does not grant Keyword Planner access: the API access level is reported as returned by Google.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.models import Business, GoogleAdsAccount


def _norm(cid: str | None) -> str:
    return (cid or "").replace("-", "").strip()


def _eligible(a: GoogleAdsAccount) -> bool:
    return (not a.is_manager) and (a.status or "").upper() == "ENABLED" and a.discovery_state == "ACTIVE" and not a.discovery_error


def _login(db: Session, a: GoogleAdsAccount | None) -> str:
    from app.services import mcc_service
    if a is not None and a.login_customer_id:
        return a.login_customer_id
    return (mcc_service.effective_manager(db).get("customer_id") or "").replace("-", "")


def _row(a: GoogleAdsAccount) -> dict:
    return {"customer_id": a.customer_id, "name": a.descriptive_name, "status": a.status, "client_id": a.client_id,
            "login_customer_id": a.login_customer_id, "eligible": _eligible(a)}


def resolve(db: Session, business: Business | None, *, requested: str | None = None, confirm_override: bool = False) -> dict:
    linked = [a for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.client_id == business.client_id))
              if _eligible(a)] if business is not None and business.client_id else []
    req = _norm(requested)
    if req:
        a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == req))
        if a is None or a.is_manager:
            return {"status": "invalid", "customer_id": None, "message": f"{req} is not a discovered advertiser account. Refresh the accounts or "
                    "check the ID.", "candidates": [_row(x) for x in linked]}
        if linked and req not in {x.customer_id for x in linked} and not confirm_override:
            return {"status": "conflict", "customer_id": None, "candidates": [_row(x) for x in linked],
                    "message": f"{req} is not linked to this client (linked: {', '.join(x.customer_id for x in linked)}). Confirm to use it for "
                               "this research only; the client's account is not changed."}
        return {"status": "resolved", "customer_id": req, "login_customer_id": _login(db, a), "source": "selected_for_this_request",
                "account": _row(a), "candidates": [_row(x) for x in linked]}
    if business is not None and business.research_customer_id:
        a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == business.research_customer_id))
        if a is not None and _eligible(a):
            return {"status": "resolved", "customer_id": a.customer_id, "login_customer_id": _login(db, a), "source": "saved_association",
                    "account": _row(a), "candidates": [_row(x) for x in linked]}
    if len(linked) == 1:
        return {"status": "resolved", "customer_id": linked[0].customer_id, "login_customer_id": _login(db, linked[0]), "source": "client_link",
                "account": _row(linked[0]), "candidates": [_row(linked[0])]}
    if len(linked) > 1:
        return {"status": "ambiguous", "customer_id": None, "candidates": [_row(x) for x in linked],
                "message": "This client has several linked Google Ads accounts. Choose the one Keyword Planner research should use."}
    from app.services import integrations_service
    cfg = _norm((integrations_service.effective("keyword_planner", integrations_service._row(db, "keyword_planner")) or {}).get("research_customer_id"))
    if cfg:
        a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cfg))
        if a is None or not _eligible(a):  # never assume the fallback is reachable: it must be a discovered, active advertiser
            why = ("is not among the advertiser accounts discovered under the manager, so access to it is unproven" if a is None else
                   "is a manager account" if a.is_manager else f"is not usable ({a.status}, {a.discovery_state}{', ' + a.discovery_error if a.discovery_error else ''})")
            return {"status": "invalid", "customer_id": None, "candidates": [], "source": "workspace_research_customer",
                    "message": f"The fallback research customer {cfg} {why}. Link this client's own Google Ads account, choose a discovered "
                               "account for this research, or change the fallback on the Integrations page."}
        return {"status": "resolved", "customer_id": cfg, "login_customer_id": _login(db, a), "source": "workspace_research_customer",
                "account": _row(a), "candidates": []}
    return {"status": "missing", "customer_id": None, "candidates": [],
            "message": "No Google Ads advertiser account is linked to this client. Refresh the accounts and link one, choose an account for "
                       "this research, or enter a customer ID."}


def save_association(db: Session, user, business_id: str, customer_id: str, *, confirm_override: bool = False) -> dict:
    """Persist the team's choice for a business (used automatically by later research). Never changes the deployment link."""
    from app.services import activity, auth_service
    b = db.get(Business, business_id)
    if b is None:
        raise NotFound("Business not found")
    auth_service.require_client_access(db, user, b.client_id)
    auth_service.require(user, "tasks.run")
    if not _norm(customer_id):
        b.research_customer_id = ""
        return resolve(db, b)
    r = resolve(db, b, requested=customer_id, confirm_override=confirm_override)
    if r["status"] == "conflict":
        raise Conflict(r["message"], details={"candidates": r["candidates"]})
    if r["status"] != "resolved":
        raise ValidationFailed(r["message"])
    b.research_customer_id = r["customer_id"]
    activity.log(db, "business.research_customer", actor=user, entity="business", entity_id=b.id, client_id=b.client_id,
                 details={"customer_id": r["customer_id"], "override": confirm_override})
    return resolve(db, b)


# ------------------------------------------------------------------------------------------------ Keyword Planner as a Google Ads capability
def subject(db: Session, user, business: Business | None = None, customer_id: str | None = None) -> dict:
    """The advertiser Keyword Planner access is tested for: an explicit account, the given client's resolved account, the user's own
    working account (Accounts page), else the first discovered active advertiser. Always one that research would really use."""
    if customer_id:
        r = resolve(db, business, requested=customer_id, confirm_override=True)
        return {**r, "basis": "chosen for this test"}
    if business is not None:
        return {**resolve(db, business), "basis": f"the account research uses for {business.name}"}
    if user is not None:
        from app.services import mcc_service
        sel = (mcc_service.get_selection(db, user) or {}).get("selected")
        if sel and sel.get("selectable"):
            a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == sel["customer_id"]))
            if a is not None and _eligible(a):
                return {"status": "resolved", "customer_id": a.customer_id, "login_customer_id": _login(db, a), "account": _row(a),
                        "source": "user_selection", "basis": "your working account (Accounts page)"}
    a = next((x for x in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.is_manager.is_(False)).order_by(
        GoogleAdsAccount.descriptive_name, GoogleAdsAccount.customer_id)) if _eligible(x)), None)
    if a is None:
        return {"status": "missing", "customer_id": None, "basis": "no advertiser discovered",
                "message": "No active advertiser account has been discovered under the manager. Refresh the accounts first."}
    return {"status": "resolved", "customer_id": a.customer_id, "login_customer_id": _login(db, a), "account": _row(a),
            "source": "first_discovered", "basis": "the first discovered active advertiser"}


RECHECK_AFTER = timedelta(hours=6)  # a stored "API access level" refusal is shown as stale after this; research re-tries it on every run anyway


def note_live_success(db: Session, customer_id: str, login_customer_id: str | None = None) -> bool:
    """A real Keyword Planner request just succeeded during research (e.g. the project moved from Explorer to Basic access). Clear any stored
    refusal, so the capability panel and the Google Ads access level stop saying "restricted" without anyone pressing Test. Idempotent."""
    from app.services import integrations_service as isvc
    row = isvc._row(db, "keyword_planner", create=True)
    disc = dict(row.discovered or {})
    if row.last_test_ok and disc.get("keyword_planner_access") == "available":
        return False
    now = datetime.now(timezone.utc)
    row.last_test_at, row.last_test_ok = now, True
    row.last_test_steps = [{"name": "Generate keyword ideas", "status": "PASSED", "detail": (
        f"Keyword Planner answered a real research request for advertiser {customer_id} (manager {login_customer_id or '(none)'}); "
        "the API access level allows it.")}]
    row.discovered = {**disc, "keyword_planner_access": "available", "observed_by": "research_run",
                      "tested": {"customer_id": customer_id, "login_customer_id": login_customer_id}}
    ads = isvc._row(db, "google_ads")
    if ads is not None and ((ads.discovered or {}).get("cloud_access") or {}).get("level") in ("test", "explorer"):
        ads.discovered = {**ads.discovered, "cloud_access": {**ads.discovered["cloud_access"], "level": "unknown",
                          "basis": "Keyword Planner answered a real request, so the access level is no longer Test or Explorer."}}
    db.flush()
    return True


def capability(db: Session, user, business: Business | None = None) -> dict:
    """Keyword Planner status derived from the existing Google Ads connection and the last real test (never assumed):
    available / restricted (API access level or account access) / failed / not_tested / unavailable (Google Ads not connected)."""
    from app.services import integrations_service as isvc
    ads = isvc._row(db, "google_ads")
    sub = subject(db, user, business)
    base = {"advertiser": sub, "fallback_research_customer_id": _norm((isvc.effective("keyword_planner", isvc._row(db, "keyword_planner"))
                                                                      or {}).get("research_customer_id")) or None}
    if ads is None or ads.status == "NOT_CONNECTED":
        return {**base, "status": "unavailable", "reason": "Google Ads is not connected. Keyword Planner uses the Google Ads connection."}
    row = isvc._row(db, "keyword_planner")
    if row is None or row.last_test_at is None:
        return {**base, "status": "not_tested", "reason": "Not tested yet. Test access to run one real Keyword Planner request for the advertiser."}
    disc = row.discovered or {}
    tested = disc.get("tested") or {}
    failed = next((x for x in row.last_test_steps or [] if x.get("status") == "FAILED"), None)
    access = disc.get("keyword_planner_access")
    if row.last_test_ok:
        status, reason = "available", next((x.get("detail") for x in row.last_test_steps or [] if x.get("name") == "Generate keyword ideas"), "")
    elif failed and (failed.get("name") == "Account access" or access in ("account_access", "no_permission")):
        status, reason = "restricted", f"Account access: {failed.get('detail')}. {failed.get('hint') or ''}".strip()
    elif failed and (failed.get("needs_approval") or access in ("explorer_only", "test_only", "project_access", "api_disabled")):
        status, reason = "restricted", f"API access level: {failed.get('detail')}. {failed.get('hint') or ''}".strip()
    else:
        status, reason = "failed", (f"{failed.get('name')}: {failed.get('detail')}. {failed.get('hint') or ''}".strip() if failed else row.last_error or "")
    recheck_due = bool(status == "restricted" and row.last_test_at and datetime.now(timezone.utc) - (
        row.last_test_at if row.last_test_at.tzinfo else row.last_test_at.replace(tzinfo=timezone.utc)) > RECHECK_AFTER and not (failed and failed.get("name") == "Account access"))
    if recheck_due:
        reason += (" This result is old: when Google grants Basic access, Keyword Planner switches on by itself on the next research run "
                   "(or press Test Keyword Planner to check now).")
    stale = bool(sub.get("customer_id") and tested.get("customer_id") and tested["customer_id"] != sub["customer_id"])
    return {**base, "status": status, "reason": reason, "tested": tested, "tested_at": row.last_test_at.isoformat(),
            "tested_other_account": stale, "recheck_due": recheck_due, "steps": row.last_test_steps or []}
