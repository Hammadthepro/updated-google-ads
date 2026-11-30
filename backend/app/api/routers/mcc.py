"""Google Ads manager (MCC) connection, client-account discovery and per-user account selection. Read-only toward Google Ads."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select as sql_select
from sqlalchemy.orm import Session

from app.api.deps import current_user, require
from app.db.session import get_db
from app.models import User
from app.services import mcc_service

router = APIRouter(prefix="/google-ads", tags=["google ads accounts"])


class CustomerIn(BaseModel):
    customer_id: str


@router.get("/status")
def status(user: User = Depends(require("clients.view")), db: Session = Depends(get_db)):
    out = {**mcc_service.workspace_summary(db), **mcc_service.get_selection(db, user)}
    db.commit()
    return out


@router.get("/managers")
def managers(user: User = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    out = mcc_service.manager_candidates(db)
    db.commit()
    return out


@router.put("/manager")
def choose_manager(body: CustomerIn, user: User = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    out = mcc_service.select_manager(db, user, body.customer_id)
    db.commit()
    return out


@router.post("/accounts/refresh")
def refresh(sync_new: bool = True, user: User = Depends(require("clients.edit")), db: Session = Depends(get_db)):
    """Discover the manager hierarchy, then (background, read-only) sync the eligible advertiser accounts that were never synced, so the
    Monitoring page fills without manual linking."""
    out = mcc_service.discover(db, user)
    db.commit()
    if sync_new:
        import threading
        from app.db.session import session_scope
        from app.models import GoogleAdsAccount
        from app.services import account_monitoring
        new = [a.customer_id for a in db.scalars(sql_select(GoogleAdsAccount).where(GoogleAdsAccount.is_manager.is_(False),
                                                                                GoogleAdsAccount.sync_status == "NEVER"))
               if account_monitoring.eligibility(a)[0]]

        def run():
            with session_scope() as s:
                account_monitoring.sync_all(s, only=new)
        if new:
            threading.Thread(target=run, daemon=True).start()
        out = {**out, "sync_started_for": len(new)}
    return out


@router.get("/accounts")
def accounts(q: str = "", status: str = "", include_managers: bool = False, only_selectable: bool = False, limit: int = 200, offset: int = 0,
             linked: str = "", monitoring: str = "", sort: str = "name", direction: str = "asc",
             user: User = Depends(require("clients.view")), db: Session = Depends(get_db)):
    """The one account-management list: every discovered account with its optional client link, monitoring status, GA4 property and
    write authorization. Search, filters, sorting and pagination happen here."""
    out = mcc_service.list_accounts(db, user, q=q, status=status, include_managers=include_managers, only_selectable=only_selectable,
                                    limit=limit, offset=offset, linked=linked, monitoring=monitoring, sort=sort, direction=direction)
    db.commit()
    return out


@router.get("/selection")
def selection(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out = mcc_service.get_selection(db, user)
    db.commit()
    return out


@router.put("/selection")
def select(body: CustomerIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    out = mcc_service.select_account(db, user, body.customer_id)
    db.commit()
    return out


class Ga4In(BaseModel):
    property_id: str


@router.get("/accounts/{customer_id}/ga4")
def ga4_candidates(customer_id: str, user: User = Depends(require("clients.edit")), db: Session = Depends(get_db)):
    """GA4 property of one Ads account: confirmed, suggested from a verified Ads-GA4 link, ambiguous, or none. Never guessed."""
    from app.services import ga4_association
    out = ga4_association.candidates(db, customer_id)
    db.commit()
    return out


@router.put("/accounts/{customer_id}/ga4")
def ga4_confirm(customer_id: str, body: Ga4In, user: User = Depends(require("clients.edit")), db: Session = Depends(get_db)):
    from app.services import activity, ga4_association
    out = ga4_association.confirm(db, user, customer_id, body.property_id)
    activity.log(db, "google_ads.ga4_confirmed", actor=user, entity="google_ads_account", entity_id=out["customer_id"],
                 details={"property": out["current"]["property"], "linked_in_ga4": out["linked_in_ga4"]})
    db.commit()
    return out


@router.delete("/accounts/{customer_id}/ga4")
def ga4_clear(customer_id: str, user: User = Depends(require("clients.edit")), db: Session = Depends(get_db)):
    from app.services import activity, ga4_association
    out = ga4_association.clear(db, customer_id)
    activity.log(db, "google_ads.ga4_cleared", actor=user, entity="google_ads_account", entity_id=out["customer_id"])
    db.commit()
    return out


# ------------------------------------------------------------------------------------------------ Keyword Planner (capability of Google Ads)
class KPTestIn(BaseModel):
    business_id: str = ""
    customer_id: str = ""


def _business(db: Session, user: User, business_id: str):
    if not business_id:
        return None
    from app.core.errors import NotFound
    from app.models import Business
    from app.services import auth_service
    b = db.get(Business, business_id)
    if b is None:
        raise NotFound("Business not found")
    auth_service.require_client_access(db, user, b.client_id)
    return b


@router.get("/keyword-planner")
def keyword_planner_capability(business_id: str = "", user: User = Depends(require("clients.view")), db: Session = Depends(get_db)):
    """Keyword Planner status, derived from the existing Google Ads connection and the last real test for an actual advertiser."""
    from app.services import research_customer
    return research_customer.capability(db, user, _business(db, user, business_id))


@router.post("/keyword-planner/test")
def keyword_planner_test(body: KPTestIn, user: User = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    """One real, read-only Keyword Planner request under the advertiser research would use (a client's account, the user's working
    account, or a chosen one) with its manager as login customer. Uses the existing Google Ads credentials; nothing is changed."""
    from app.core.errors import ValidationFailed
    from app.services import activity, research_customer
    from app.services import integrations_service as isvc
    b = _business(db, user, body.business_id)
    sub = research_customer.subject(db, user, b, body.customer_id or None)
    if sub.get("status") != "resolved":
        raise ValidationFailed(sub.get("message") or "No advertiser account to test under")
    res = isvc.test_connection(db, "keyword_planner", user_id=user.id, override={"test_customer_id": sub["customer_id"]})
    activity.log(db, "integrations.tested", actor=user, entity="integration", entity_id="keyword_planner",
                 details={"ok": res["ok"], "customer_id": sub["customer_id"], "basis": sub.get("basis")})
    db.commit()
    return {"test": {k: res[k] for k in ("ok", "connected", "status", "steps") if k in res}, **research_customer.capability(db, user, b)}


# ------------------------------------------------------------------------------------------------ GA4: discover once, associate per account
@router.post("/ga4/discover")
def ga4_discover(user: User = Depends(require("clients.edit")), db: Session = Depends(get_db)):
    """Discover every accessible GA4 property and its Google Ads links; associate single verified links automatically."""
    from app.services import activity, ga4_association
    out = ga4_association.discover_all(db)
    activity.log(db, "google_ads.ga4_discovered", actor=user, entity="integration", entity_id="ga4", details=out["counts"])
    db.commit()
    return out


@router.get("/ga4/coverage")
def ga4_coverage(user: User = Depends(require("clients.view")), db: Session = Depends(get_db)):
    from app.services import ga4_association
    return ga4_association.coverage(db)
