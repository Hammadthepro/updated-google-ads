"""Platform admin dashboard: every workspace and user, plans, subscriptions and payments, Creem status, usage and revenue,
Google connection status, suspension and feature access. Super Admins of the platform workspace only (checked by the router).

Everything runs `unscoped` (all tenants). Provider keys, OAuth tokens and Creem secrets are never returned.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core import tenancy
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.models import (ActivityLog, BillingEvent, Client, CreditPack, IntegrationConfig, Payment, Plan, PlanModelAccess, Role, Subscription,
                        UsageCounter, User, Workspace)
from app.services import activity, auth_bridge
from app.services.saas import google_connect
from app.services.saas import ai_catalog, billing, creem, entitlements, plans, usage

GOOGLE_PRODUCTS = ("google_ads", "ga4", "search_console")


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _page(limit: int) -> int:
    return max(1, min(int(limit or 100), 500))


# ------------------------------------------------------------------------------------------------ overview / reports
def overview(db: Session) -> dict:
    with tenancy.unscoped():
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        subs = dict(db.execute(select(Subscription.status, func.count()).group_by(Subscription.status)).all())
        revenue = db.execute(select(Payment.currency, func.sum(Payment.amount_cents - Payment.refunded_cents))
                             .where(Payment.paid_at >= month_start, Payment.status.in_(("paid", "partially_refunded")))
                             .group_by(Payment.currency)).all()
        cost = db.scalar(select(func.sum(UsageCounter.cost_usd)).where(UsageCounter.metric == "tokens", UsageCounter.model_id == "",
                                                                       UsageCounter.period_key == usage.period_key("month", now))) or 0
        return {"workspaces": db.scalar(select(func.count(Workspace.id))) or 0,
                "users": db.scalar(select(func.count(User.id))) or 0,
                "new_users_7d": db.scalar(select(func.count(User.id)).where(User.created_at >= now - timedelta(days=7))) or 0,
                "subscriptions_by_status": subs,
                "revenue_this_month": [{"currency": c, "amount_cents": int(a or 0)} for c, a in revenue],
                "ai_cost_this_month_usd": round(float(cost), 4),
                "failed_billing_events": db.scalar(select(func.count(BillingEvent.id)).where(BillingEvent.status == "FAILED")) or 0,
                "payments": payments_status()}


def payments_status() -> dict:
    s = get_settings()
    return {"configured": creem.configured(), "mode": creem.mode(), "api_base": creem.base_url() if s.CREEM_API_KEY else "",
            "webhook_secret_set": bool(s.CREEM_WEBHOOK_SECRET), "webhook_url": s.APP_URL.rstrip("/") + "/api/v1/billing/webhooks/creem"}


def usage_report(db: Session, period_key: str = "") -> dict:
    """Per workspace and per model: campaigns, AI runs, tokens and estimated provider cost for a period."""
    period_key = period_key or usage.period_key("month")
    with tenancy.unscoped():
        rows = db.execute(select(UsageCounter.workspace_id, UsageCounter.metric, UsageCounter.model_id, UsageCounter.used, UsageCounter.cost_usd)
                          .where(UsageCounter.period_key == period_key)).all()
        names = dict(db.execute(select(Workspace.id, Workspace.name)).all())
    by_ws: dict[str, dict] = {}
    by_model: dict[str, dict] = {}
    for wid, metric, model_id, used, cost in rows:
        target = by_model.setdefault(model_id, {"model_id": model_id}) if model_id else by_ws.setdefault(wid, {"workspace_id": wid, "name": names.get(wid, "")})
        target[metric] = target.get(metric, 0) + int(used or 0)
        if metric == "tokens":
            target["cost_usd"] = round(target.get("cost_usd", 0) + float(cost or 0), 4)
    return {"period_key": period_key, "workspaces": sorted(by_ws.values(), key=lambda r: -r.get("tokens", 0)),
            "models": sorted(by_model.values(), key=lambda r: -r.get("tokens", 0))}


def revenue_report(db: Session, months: int = 12) -> dict:
    with tenancy.unscoped():
        since = datetime.now(timezone.utc) - timedelta(days=31 * max(1, min(months, 36)))
        # The format is a literal, not a bound parameter: Postgres only matches the SELECT expression to the GROUP BY one
        # when both are textually identical, and three separate bind parameters are not.
        month = func.to_char(Payment.paid_at, literal_column("'YYYY-MM'"))
        rows = db.execute(select(month, Payment.currency, func.count(), func.sum(Payment.amount_cents), func.sum(Payment.refunded_cents))
                          .where(Payment.paid_at >= since).group_by(month, Payment.currency).order_by(month)).all()
    return {"months": [{"month": m, "currency": c, "payments": int(n), "gross_cents": int(g or 0), "refunded_cents": int(r or 0),
                        "net_cents": int((g or 0) - (r or 0))} for m, c, n, g, r in rows]}


# ------------------------------------------------------------------------------------------------ workspaces
def workspaces(db: Session, q: str = "", limit: int = 100) -> list[dict]:
    with tenancy.unscoped():
        stmt = select(Workspace).order_by(Workspace.created_at.desc()).limit(_page(limit))
        if q:
            stmt = stmt.where(Workspace.name.ilike(f"%{q}%"))
        rows = list(db.scalars(stmt))
        ids = [w.id for w in rows]
        subs = {s.workspace_id: s for s in db.scalars(select(Subscription).where(Subscription.workspace_id.in_(ids)))}
        plan_names = dict(db.execute(select(Plan.id, Plan.name)).all())
        members = dict(db.execute(select(User.workspace_id, func.count()).where(User.workspace_id.in_(ids)).group_by(User.workspace_id)).all())
        clients = dict(db.execute(select(Client.workspace_id, func.count()).where(Client.workspace_id.in_(ids)).group_by(Client.workspace_id)).all())
        owners = dict(db.execute(select(User.id, User.email).where(User.id.in_([w.owner_user_id for w in rows if w.owner_user_id]))).all())
    platform = tenancy.platform_workspace_id(db)
    return [{"id": w.id, "name": w.name, "status": w.status, "suspended_reason": w.suspended_reason, "is_platform": w.id == platform,
             "owner_email": owners.get(w.owner_user_id or "", ""), "members": members.get(w.id, 0), "clients": clients.get(w.id, 0),
             "plan": plan_names.get(subs[w.id].plan_id) if w.id in subs else None, "subscription_status": subs[w.id].status if w.id in subs else None,
             "billing_provider": subs[w.id].provider if w.id in subs else None, "created_at": _iso(w.created_at)} for w in rows]


def workspace_detail(db: Session, workspace_id: str) -> dict:
    ws = _workspace(db, workspace_id)
    ent = entitlements.for_workspace(db, workspace_id)
    from app.services.saas import account
    with tenancy.unscoped():
        users = list(db.scalars(select(User).where(User.workspace_id == workspace_id).order_by(User.email)))
        pays = list(db.scalars(select(Payment).where(Payment.workspace_id == workspace_id).order_by(Payment.paid_at.desc()).limit(50)))
        google = {r.provider: r for r in db.scalars(select(IntegrationConfig).where(IntegrationConfig.workspace_id == workspace_id,
                                                                                  IntegrationConfig.provider.in_(GOOGLE_PRODUCTS)))}
    return {"workspace": {"id": ws.id, "name": ws.name, "status": ws.status, "suspended_reason": ws.suspended_reason,
                          "feature_overrides": dict(ws.feature_overrides or {}), "selected_model_id": ws.selected_model_id,
                          "onboarding": dict(ws.onboarding or {}), "created_at": _iso(ws.created_at)},
            "plan": None if ent.plan is None else {"id": ent.plan.id, "name": ent.plan.name}, "status": ent.status,
            "subscription": account.subscription_view(ent.subscription),
            "features": {k: ent.has(k) for k in plans.FEATURES}, "usage": account.usage_summary(db, ent),
            "users": [user_row(u) for u in users],
            "payments": [{"id": p.id, "description": p.description, "amount_cents": p.amount_cents, "currency": p.currency, "status": p.status,
                          "paid_at": _iso(p.paid_at)} for p in pays],
            "google": {p: {"connected": bool(google.get(p) and google[p].secrets_ciphertext), "status": google[p].status if p in google else "NOT_CONNECTED",
                           "last_error": google[p].last_error if p in google else "", "last_test_at": _iso(google[p].last_test_at) if p in google else None}
                       for p in GOOGLE_PRODUCTS}}


def _workspace(db: Session, workspace_id: str) -> Workspace:
    with tenancy.unscoped():
        ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise NotFound("Workspace not found")
    return ws


def set_workspace_status(db: Session, admin: User, workspace_id: str, suspended: bool, reason: str = "") -> dict:
    ws = _workspace(db, workspace_id)
    if ws.id == tenancy.platform_workspace_id(db):
        raise ValidationFailed("The platform workspace cannot be suspended")
    ws.status, ws.suspended_reason = ("SUSPENDED", reason[:300]) if suspended else ("ACTIVE", "")
    revoked = 0
    if suspended:
        with tenancy.unscoped():
            for uid in db.scalars(select(User.id).where(User.workspace_id == ws.id)):
                revoked += auth_bridge.revoke_user_sessions(db, uid)
    with tenancy.scope(ws.id):
        activity.log(db, "admin.workspace_suspended" if suspended else "admin.workspace_reactivated", actor=admin, entity="workspace",
                     entity_id=ws.id, details={"reason": reason, "sessions_revoked": revoked})
    db.commit()
    return workspace_detail(db, ws.id)


def set_feature_overrides(db: Session, admin: User, workspace_id: str, overrides: dict) -> dict:
    """Grant (true) or revoke (false) single features on top of the plan; null removes the override."""
    unknown = set(overrides) - set(plans.FEATURES)
    if unknown:
        raise ValidationFailed(f"Unknown features: {', '.join(sorted(unknown))}")
    ws = _workspace(db, workspace_id)
    current = dict(ws.feature_overrides or {})
    for k, v in overrides.items():
        if v is None:
            current.pop(k, None)
        else:
            current[k] = bool(v)
    ws.feature_overrides = current
    flag_modified(ws, "feature_overrides")
    with tenancy.scope(ws.id):
        activity.log(db, "admin.features_changed", actor=admin, entity="workspace", entity_id=ws.id, details={"overrides": current})
    db.commit()
    return workspace_detail(db, ws.id)


def grant_plan(db: Session, admin: User, workspace_id: str, plan_id: str) -> dict:
    _workspace(db, workspace_id)
    billing.grant_plan(db, admin, workspace_id, plan_id)
    db.commit()
    return workspace_detail(db, workspace_id)


def grant_credits(db: Session, admin: User, workspace_id: str, metric: str, amount: int, note: str = "") -> dict:
    if metric not in plans.METRICS or amount <= 0:
        raise ValidationFailed("Choose campaigns, ai_runs or tokens and a positive amount")
    _workspace(db, workspace_id)
    ent = entitlements.for_workspace(db, workspace_id)
    from app.core.util import new_id
    usage.grant_credit(db, workspace_id, metric, ent.period_key, amount, source="admin", reference=f"admin:{new_id()}")
    with tenancy.scope(workspace_id):
        activity.log(db, "admin.credits_granted", actor=admin, entity="workspace", entity_id=workspace_id,
                     details={"metric": metric, "amount": amount, "note": note})
    db.commit()
    return workspace_detail(db, workspace_id)


# ------------------------------------------------------------------------------------------------ users
def user_row(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active, "email_verified": u.email_verified,
            "workspace_id": u.workspace_id, "suspended_reason": u.suspended_reason, "last_login_at": _iso(u.last_login_at),
            "created_at": _iso(u.created_at)}


def users(db: Session, q: str = "", limit: int = 100) -> list[dict]:
    with tenancy.unscoped():
        stmt = select(User).order_by(User.created_at.desc()).limit(_page(limit))
        if q:
            stmt = stmt.where(User.email.ilike(f"%{q}%") | User.name.ilike(f"%{q}%"))
        rows = list(db.scalars(stmt))
        names = dict(db.execute(select(Workspace.id, Workspace.name).where(Workspace.id.in_([u.workspace_id for u in rows if u.workspace_id]))).all())
    return [{**user_row(u), "workspace_name": names.get(u.workspace_id or "", "")} for u in rows]


def set_user_status(db: Session, admin: User, user_id: str, active: bool, reason: str = "") -> dict:
    with tenancy.unscoped():
        u = db.get(User, user_id)
    if u is None:
        raise NotFound("User not found")
    if u.id == admin.id:
        raise ValidationFailed("You cannot suspend your own account")
    if not active and u.role == Role.SUPER_ADMIN:
        with tenancy.unscoped():
            others = db.scalar(select(func.count(User.id)).where(User.role == Role.SUPER_ADMIN, User.is_active.is_(True), User.id != u.id))
        if not others:
            raise ValidationFailed("The last active Super Admin cannot be suspended")
    u.is_active, u.suspended_reason = active, ("" if active else reason[:300])
    revoked = 0 if active else auth_bridge.revoke_user_sessions(db, u.id)
    with tenancy.scope(u.workspace_id or tenancy.platform_workspace_id(db)):
        activity.log(db, "admin.user_reactivated" if active else "admin.user_suspended", actor=admin, entity="user", entity_id=u.id,
                     details={"reason": reason, "sessions_revoked": revoked})
    db.commit()
    return user_row(u)


# ------------------------------------------------------------------------------------------------ plans and credit packs
def plan_list(db: Session) -> list[dict]:
    plans.ensure_defaults(db)
    access: dict[str, list[PlanModelAccess]] = {}
    for a in db.scalars(select(PlanModelAccess)):
        access.setdefault(a.plan_id, []).append(a)
    return [plans.serialize_admin(p, access.get(p.id, [])) for p in db.scalars(select(Plan).order_by(Plan.sort_order))]


def save_plan(db: Session, admin: User, body: dict, plan_id: str | None = None) -> dict:
    if plan_id:
        plan = plans.get(db, plan_id)
    else:
        code = str(body.get("code") or "").strip().lower()
        if not code or not code.replace("_", "").replace("-", "").isalnum() or db.scalar(select(Plan.id).where(Plan.code == code)):
            raise ValidationFailed("Enter a unique plan code (letters, digits, - or _)")
        plan = Plan(code=code, name=str(body.get("name") or code.title()), limits={}, features={}, highlights=[])
        db.add(plan)
        db.flush()
    plans.apply_admin_edit(db, plan, body)
    if plan.is_free and db.scalar(select(func.count(Plan.id)).where(Plan.is_free.is_(True), Plan.is_active.is_(True), Plan.id != plan.id)):
        raise ValidationFailed("Only one active free plan is allowed (new workspaces start on it)")
    activity.log(db, "admin.plan_saved", actor=admin, entity="plan", entity_id=plan.id, details={k: v for k, v in body.items() if k != "model_access"})
    db.commit()
    ai_catalog.invalidate()
    return next(p for p in plan_list(db) if p["id"] == plan.id)


def credit_packs(db: Session) -> list[dict]:
    return [{"id": p.id, "code": p.code, "name": p.name, "metric": p.metric, "amount": p.amount, "price_cents": p.price_cents,
             "currency": p.currency, "creem_product_id": p.creem_product_id, "is_active": p.is_active}
            for p in db.scalars(select(CreditPack).order_by(CreditPack.price_cents))]


def save_credit_pack(db: Session, admin: User, body: dict, pack_id: str | None = None) -> list[dict]:
    pack = db.get(CreditPack, pack_id) if pack_id else CreditPack(code=str(body.get("code") or "").strip().lower())
    if pack is None:
        raise NotFound("Credit pack not found")
    for k in ("name", "metric", "amount", "price_cents", "currency", "creem_product_id", "is_active"):
        if k in body:
            setattr(pack, k, body[k])
    if not pack.code or pack.metric not in plans.METRICS or int(pack.amount or 0) <= 0 or int(pack.price_cents or 0) < 0:
        raise ValidationFailed("A credit pack needs a code, a metric (campaigns, ai_runs or tokens), a positive amount and a price")
    if not pack_id:
        db.add(pack)
    activity.log(db, "admin.credit_pack_saved", actor=admin, entity="credit_pack", entity_id=pack.code, details=body)
    db.commit()
    return credit_packs(db)


# ------------------------------------------------------------------------------------------------ billing records and audit log
def subscriptions(db: Session, status: str = "", limit: int = 200) -> list[dict]:
    with tenancy.unscoped():
        stmt = select(Subscription, Workspace.name, Plan.name).join(Workspace, Workspace.id == Subscription.workspace_id) \
            .join(Plan, Plan.id == Subscription.plan_id).order_by(Subscription.updated_at.desc()).limit(_page(limit))
        if status:
            stmt = stmt.where(Subscription.status == status)
        rows = db.execute(stmt).all()
    return [{"workspace_id": s.workspace_id, "workspace": wn, "plan": pn, "status": s.status, "interval": s.interval, "provider": s.provider,
             "creem_subscription_id": s.creem_subscription_id, "current_period_end": _iso(s.current_period_end),
             "cancel_at_period_end": s.cancel_at_period_end, "last_event_at": _iso(s.last_event_at)} for s, wn, pn in rows]


def payments(db: Session, limit: int = 200) -> list[dict]:
    with tenancy.unscoped():
        rows = db.execute(select(Payment, Workspace.name).join(Workspace, Workspace.id == Payment.workspace_id)
                          .order_by(Payment.paid_at.desc()).limit(_page(limit))).all()
    return [{"id": p.id, "workspace_id": p.workspace_id, "workspace": wn, "kind": p.kind, "description": p.description,
             "amount_cents": p.amount_cents, "refunded_cents": p.refunded_cents, "currency": p.currency, "status": p.status,
             "creem_transaction_id": p.creem_transaction_id, "paid_at": _iso(p.paid_at)} for p, wn in rows]


def billing_events(db: Session, status: str = "", limit: int = 200) -> list[dict]:
    stmt = select(BillingEvent).order_by(BillingEvent.created_at.desc()).limit(_page(limit))
    if status:
        stmt = stmt.where(BillingEvent.status == status)
    return [{"id": e.id, "event_id": e.event_id, "event_type": e.event_type, "workspace_id": e.workspace_id, "status": e.status,
             "error": e.error, "created_at": _iso(e.created_at), "processed_at": _iso(e.processed_at)} for e in db.scalars(stmt)]


def audit_log(db: Session, workspace_id: str = "", action: str = "", limit: int = 200) -> list[dict]:
    with tenancy.unscoped():
        stmt = select(ActivityLog).order_by(ActivityLog.created_at.desc()).limit(_page(limit))
        if workspace_id:
            stmt = stmt.where(ActivityLog.workspace_id == workspace_id)
        if action:
            stmt = stmt.where(ActivityLog.action.like(f"{action}%"))
        rows = list(db.scalars(stmt))
    return [{"id": r.id, "created_at": _iso(r.created_at), "workspace_id": r.workspace_id, "actor_email": r.actor_email, "action": r.action,
             "entity": r.entity, "entity_id": r.entity_id, "details": r.details, "ip": r.ip} for r in rows]


def system_config() -> dict:
    """Non-secret deployment facts for the admin dashboard."""
    s = get_settings()
    return {"app_env": s.APP_ENV, "app_url": s.APP_URL, **s.public_summary(), "payments": payments_status(),
            "google_sign_in": google_connect.sign_in_enabled()}
