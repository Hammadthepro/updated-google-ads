"""The signed-in account as the app shell needs it: who, which workspace, which plan and what is left of it, onboarding progress.

Everything here is the CLIENT view: plan limits and usage, never prices paid to providers, keys or routing.
"""
from __future__ import annotations

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core import tenancy
from app.core.errors import ValidationFailed
from app.models import Subscription, User, Workspace
from app.services import activity, auth_service
from app.services.saas import entitlements, plans, usage

ONBOARDING_STEPS = ("google_ads", "ga4", "search_console", "model")


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def subscription_view(sub: Subscription | None) -> dict | None:
    if sub is None:
        return None
    return {"status": sub.status, "interval": sub.interval, "provider": sub.provider, "current_period_start": _iso(sub.current_period_start),
            "current_period_end": _iso(sub.current_period_end), "trial_end": _iso(sub.trial_end),
            "cancel_at_period_end": bool(sub.cancel_at_period_end), "canceled_at": _iso(sub.canceled_at)}


def usage_summary(db: Session, ent: entitlements.Entitlements) -> dict:
    """Allowance per metric for the current period: used, limit (plan + extra credits), remaining. None = unlimited."""
    start, end = usage.period_bounds(ent.period)
    metrics = {}
    for metric in plans.METRICS:
        used = usage.used(db, ent.workspace_id, metric, ent.period_key)
        limit = entitlements.allowance(db, ent, metric)
        metrics[metric] = {"used": used, "limit": limit, "remaining": None if limit is None else max(0, limit - used),
                           "extra": 0 if ent.unlimited else usage.credits(db, ent.workspace_id, metric, ent.period_key)}
    return {"period": ent.period, "period_start": start.isoformat(), "period_end": end.isoformat(), "metrics": metrics,
            "rate_per_minute": ent.limit("rate_per_minute")}


def onboarding_view(ws: Workspace | None) -> dict:
    state = dict((ws.onboarding or {}) if ws else {})
    return {"completed": bool(state.get("completed")), "skipped": bool(state.get("skipped")),
            "steps": {k: state.get(k) or "pending" for k in ONBOARDING_STEPS}}


def me(db: Session, user: User) -> dict:
    wid = tenancy.effective(db)
    ws = db.get(Workspace, wid)
    ent = entitlements.for_workspace(db, wid)
    is_platform = ent.unlimited
    return {
        "user": auth_service.serialize_user(user, db),
        "workspace": {"id": wid, "name": ws.name if ws else "", "status": ws.status if ws else "ACTIVE", "is_platform": is_platform,
                      "is_owner": bool(ws and ws.owner_user_id == user.id)},
        "plan": None if ent.plan is None else {"id": ent.plan.id, "code": ent.plan.code, "name": ent.plan.name, "is_free": ent.plan.is_free},
        "subscription_status": ent.status,
        "subscription": None if is_platform else subscription_view(ent.subscription),
        "features": {k: ent.has(k) for k in plans.FEATURES},
        "onboarding": {"completed": True, "skipped": False, "steps": {}} if is_platform else onboarding_view(ws),
        "is_platform_admin": auth_service.has_permission(user, "platform.admin"),
    }


def usage_overview(db: Session, user: User) -> dict:
    auth_service.require(user, "usage.view")
    ent = entitlements.for_workspace(db, tenancy.effective(db))
    from app.services.saas import ai_catalog
    return {"plan": None if ent.plan is None else plans.serialize_public(ent.plan), "status": ent.status, "unlimited": ent.unlimited,
            "usage": usage_summary(db, ent), "models": ai_catalog.overview(db, user)}


def update_profile(db: Session, user: User, *, name: str | None = None) -> dict:
    if name is not None:
        name = name.strip()
        if not name or len(name) > 200:
            raise ValidationFailed("Enter a name of up to 200 characters")
        user.name = name
        activity.log(db, "user.profile_updated", actor=user, entity="user", entity_id=user.id)
    db.commit()
    return me(db, user)


def rename_workspace(db: Session, user: User, name: str) -> dict:
    auth_service.require(user, "billing.manage")
    name = (name or "").strip()
    if not name or len(name) > 200:
        raise ValidationFailed("Enter a workspace name of up to 200 characters")
    ws = db.get(Workspace, tenancy.effective(db))
    ws.name = name
    activity.log(db, "workspace.renamed", actor=user, entity="workspace", entity_id=ws.id, details={"name": name})
    db.commit()
    return me(db, user)


def set_onboarding(db: Session, user: User, *, step: str | None = None, status: str | None = None, skip: bool = False,
                   complete: bool = False) -> dict:
    """Record onboarding progress (each Google connection is optional and can be done later from Integrations)."""
    ws = db.get(Workspace, tenancy.effective(db))
    state = dict(ws.onboarding or {})
    if step is not None:
        if step not in ONBOARDING_STEPS or status not in ("done", "skipped", "pending"):
            raise ValidationFailed("Unknown onboarding step or status")
        state[step] = status
    if skip:
        state["skipped"] = True
    if complete or skip:
        state["completed"] = True
    ws.onboarding = state
    flag_modified(ws, "onboarding")
    db.commit()
    return onboarding_view(ws)
