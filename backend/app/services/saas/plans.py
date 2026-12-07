"""Subscription plans: the starting catalogue (created once, then edited only by administrators) and their public view.

The starting plans are EXAMPLES. Every price, limit, feature and model assignment is stored in the database and changed on the admin
dashboard; nothing below is read again once the plans exist. Plans without Creem product ids cannot be bought (the pricing page says
so) until an administrator pastes the product ids from the Creem dashboard.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationFailed
from app.models import AIModel, Plan, PlanModelAccess

METRICS = ("campaigns", "ai_runs", "tokens")
LIMIT_KEYS = (*METRICS, "rate_per_minute")
FEATURES = {
    "basic_reporting": "Weekly reports and performance overview",
    "advanced_reporting": "Advanced reporting: intelligence modules, research appendix, exports",
    "advanced_monitoring": "Advanced campaign monitoring and alerts",
    "optimization": "Optimization recommendations and experiments",
    "priority_processing": "Priority processing of campaign builds",
}
CATEGORIES = {"low_cost": "Low-cost", "balanced": "Balanced", "premium": "Premium"}

DEFAULT_PLANS: list[dict] = [
    {"code": "free", "name": "Free", "is_free": True, "sort_order": 0, "description": "Try the agent on one campaign.",
     "highlights": ["1 campaign build per month", "Low-cost models", "Basic reporting"],
     "limits": {"campaigns": 1, "ai_runs": 40, "tokens": 400_000, "rate_per_minute": 10},
     "features": {"basic_reporting": True}},
    {"code": "starter", "name": "Starter", "sort_order": 1, "price_monthly_cents": 4900, "price_yearly_cents": 49000,
     "description": "For a single business getting started with Google Ads.",
     "highlights": ["5 campaign builds per month", "Low-cost models", "Basic reporting"],
     "limits": {"campaigns": 5, "ai_runs": 300, "tokens": 3_000_000, "rate_per_minute": 20},
     "features": {"basic_reporting": True}},
    {"code": "professional", "name": "Professional", "sort_order": 2, "price_monthly_cents": 14900, "price_yearly_cents": 149000,
     "description": "For growing teams running several campaigns.",
     "highlights": ["20 campaign builds per month", "Balanced and selected premium models", "Advanced monitoring", "Optimization"],
     "limits": {"campaigns": 20, "ai_runs": 1500, "tokens": 15_000_000, "rate_per_minute": 40},
     "features": {"basic_reporting": True, "advanced_monitoring": True, "optimization": True}},
    {"code": "business", "name": "Business", "sort_order": 3, "price_monthly_cents": 39900, "price_yearly_cents": 399000,
     "description": "For agencies and high-volume accounts.",
     "highlights": ["40 campaign builds per month", "Premium models", "Advanced reporting", "Priority processing"],
     "limits": {"campaigns": 40, "ai_runs": 3500, "tokens": 60_000_000, "rate_per_minute": 80},
     "features": {k: True for k in FEATURES}},
]


def ensure_defaults(db: Session) -> int:
    """Create the starting plans when there are none (idempotent, race-safe). They are committed in their own transaction so a
    read-only request (the pricing page) seeds them once; a parallel seeder losing the race is harmless. Returns how many were created."""
    if db.scalar(select(Plan.id).limit(1)):
        return 0
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session as _Session
    with _Session(bind=db.get_bind()) as own:
        for spec in DEFAULT_PLANS:
            own.add(Plan(**{"is_active": True, "is_public": True, "currency": "USD", "trial_days": 0, "usage_period": "month",
                            "price_monthly_cents": 0, "price_yearly_cents": 0, "creem_product_monthly": "", "creem_product_yearly": "",
                            **spec}))
        try:
            own.commit()
        except IntegrityError:
            own.rollback()
            return 0
    return len(DEFAULT_PLANS)


def free_plan(db: Session) -> Plan | None:
    ensure_defaults(db)
    return db.scalar(select(Plan).where(Plan.is_free.is_(True), Plan.is_active.is_(True)).order_by(Plan.sort_order))


def get(db: Session, plan_id: str) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise NotFound("Plan not found")
    return plan


def by_code(db: Session, code: str) -> Plan:
    plan = db.scalar(select(Plan).where(Plan.code == code))
    if plan is None:
        raise NotFound("Plan not found")
    return plan


def model_access(db: Session, plan_id: str) -> dict[str, PlanModelAccess]:
    """model id -> access row, for active models only."""
    rows = db.execute(select(PlanModelAccess).join(AIModel, AIModel.id == PlanModelAccess.model_id)
                      .where(PlanModelAccess.plan_id == plan_id, AIModel.is_active.is_(True))).scalars()
    return {r.model_id: r for r in rows}


def purchasable(plan: Plan, interval: str) -> bool:
    return bool(plan.is_active and not plan.is_free and (plan.creem_product_monthly if interval == "month" else plan.creem_product_yearly))


def serialize_public(plan: Plan, models: list[dict] | None = None) -> dict:
    """What anyone (the pricing page) may see. No Creem product ids, no internal fields."""
    return {"id": plan.id, "code": plan.code, "name": plan.name, "description": plan.description, "highlights": list(plan.highlights or []),
            "is_free": plan.is_free, "currency": plan.currency, "price_monthly_cents": plan.price_monthly_cents,
            "price_yearly_cents": plan.price_yearly_cents, "trial_days": plan.trial_days, "usage_period": plan.usage_period,
            "limits": {k: (plan.limits or {}).get(k) for k in LIMIT_KEYS}, "features": {k: bool((plan.features or {}).get(k)) for k in FEATURES},
            "purchasable": {"month": purchasable(plan, "month"), "year": purchasable(plan, "year")},
            "models": models if models is not None else []}


def serialize_admin(plan: Plan, access: list[PlanModelAccess]) -> dict:
    return {**serialize_public(plan), "is_active": plan.is_active, "is_public": plan.is_public, "sort_order": plan.sort_order,
            "creem_product_monthly": plan.creem_product_monthly, "creem_product_yearly": plan.creem_product_yearly,
            "model_access": [{"model_id": a.model_id, "campaign_limit": a.campaign_limit, "token_limit": a.token_limit} for a in access]}


_EMAIL = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[a-z]{2,}$", re.I)


def sales_contact(raw: str | None = None) -> dict | None:
    """The "Contact sales" destination from SALES_CONTACT: an email (mailto) or an https link. Anything else is ignored (no button)."""
    if raw is None:
        from app.core.config import get_settings
        raw = get_settings().SALES_CONTACT
    v = (raw or "").strip()
    if _EMAIL.match(v):
        return {"kind": "email", "href": f"mailto:{v}", "label": v}
    if re.match(r"^https://[^\s<>\"']+$", v):
        return {"kind": "url", "href": v, "label": v}
    return None


def public_catalogue(db: Session) -> list[dict]:
    from app.services.saas import ai_catalog
    ensure_defaults(db)
    plans = list(db.scalars(select(Plan).where(Plan.is_public.is_(True), Plan.is_active.is_(True)).order_by(Plan.sort_order)))
    return [serialize_public(p, ai_catalog.models_for_plan(db, p.id)) for p in plans]


# ------------------------------------------------------------------------------------------------ admin edits (validated)
def _limits(raw: dict) -> dict:
    out = {}
    for k in LIMIT_KEYS:
        v = (raw or {}).get(k)
        if v in (None, ""):
            out[k] = None
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise ValidationFailed(f"Limit '{k}' must be a whole number or empty (unlimited)") from None
        if n < 0:
            raise ValidationFailed(f"Limit '{k}' cannot be negative")
        out[k] = n
    return out


def apply_admin_edit(db: Session, plan: Plan, body: dict) -> Plan:
    simple = ("name", "description", "highlights", "is_active", "is_public", "is_free", "sort_order", "currency", "price_monthly_cents",
              "price_yearly_cents", "creem_product_monthly", "creem_product_yearly", "trial_days", "usage_period")
    for k in simple:
        if k in body:
            setattr(plan, k, body[k])
    if plan.usage_period not in ("month", "year"):
        raise ValidationFailed("usage_period must be month or year")
    if min(plan.price_monthly_cents or 0, plan.price_yearly_cents or 0, plan.trial_days or 0) < 0:
        raise ValidationFailed("Prices and trial days cannot be negative")
    if "limits" in body:
        plan.limits = _limits(body["limits"])
    if "features" in body:
        unknown = set(body["features"]) - set(FEATURES)
        if unknown:
            raise ValidationFailed(f"Unknown features: {', '.join(sorted(unknown))}")
        plan.features = {k: bool(v) for k, v in body["features"].items()}
    if "model_access" in body:
        set_model_access(db, plan, body["model_access"])
    return plan


def set_model_access(db: Session, plan: Plan, rows: list[dict]) -> None:
    wanted = {r["model_id"]: r for r in rows or []}
    for mid in wanted:
        if db.get(AIModel, mid) is None:
            raise ValidationFailed("Unknown model in model_access")
    for existing in db.scalars(select(PlanModelAccess).where(PlanModelAccess.plan_id == plan.id)):
        if existing.model_id not in wanted:
            db.delete(existing)
        else:
            r = wanted.pop(existing.model_id)
            existing.campaign_limit, existing.token_limit = _model_limits(r)
    for mid, r in wanted.items():
        campaigns, tokens = _model_limits(r)
        db.add(PlanModelAccess(plan_id=plan.id, model_id=mid, campaign_limit=campaigns, token_limit=tokens))
    db.flush()


def _model_limits(row: dict) -> tuple[int | None, int | None]:
    lim = _limits({"campaigns": row.get("campaign_limit"), "tokens": row.get("token_limit")})
    return lim["campaigns"], lim["tokens"]
