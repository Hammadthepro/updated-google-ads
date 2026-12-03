"""The central AI model catalogue as clients see it, and how a customer workspace's AI calls are routed.

The company holds every provider key (ai_providers, encrypted). Clients choose from the active models their plan includes; they never
see keys, internal costs or the routing (provider and model id), and the real model name only when an admin turned that on.
`resolve_for_workspace` is what app.services.ai_roles uses for customer workspaces: Main AI = the workspace's chosen model (or the
plan's first model), Challenger = the platform reviewer model (AIModel.is_challenger).
"""
from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ads_oauth import decrypt_token
from app.core import tenancy
from app.core.errors import NotFound, ValidationFailed
from app.db.session import session_scope
from app.models import AIModel, AIProvider, PlanModelAccess, User, Workspace
from app.services import activity, auth_service
from app.services.saas import entitlements, plans, usage

_cache: dict[str, tuple[float, dict]] = {}
TTL_SECONDS = 15


def invalidate() -> None:
    _cache.clear()
    from app.adapters import registry
    registry.reset()


def public_model(m: AIModel, access: PlanModelAccess | None = None) -> dict:
    """Client-safe view: no provider, no model id unless enabled, no costs."""
    label = plans.CATEGORIES.get(m.category, m.category.title())
    return {"id": m.id, "category": m.category, "category_label": label, "name": m.display_name or f"{label} model",
            "model_name": m.model if m.show_model_name else None, "description": m.description, "use_cases": list(m.use_cases or []),
            "campaign_limit": access.campaign_limit if access else None}


def _active_models_query():
    return (select(AIModel).join(AIProvider, AIProvider.id == AIModel.provider_id)
            .where(AIModel.is_active.is_(True), AIModel.is_challenger.is_(False), AIProvider.enabled.is_(True))
            .order_by(AIModel.sort_order, AIModel.category, AIModel.display_name))


def models_for_plan(db: Session, plan_id: str) -> list[dict]:
    access = plans.model_access(db, plan_id)
    return [public_model(m, access[m.id]) for m in db.scalars(_active_models_query()) if m.id in access]


def _default_model_id(db: Session, plan_id: str | None) -> str | None:
    if not plan_id:
        return None
    access = plans.model_access(db, plan_id)
    return next((m.id for m in db.scalars(_active_models_query()) if m.id in access), None)


def selected_model_id(db: Session, ws: Workspace, ent: entitlements.Entitlements) -> str | None:
    """The workspace's choice when its plan still includes it, else the plan's first model."""
    plan_id = ent.plan.id if ent.plan else None
    if ws.selected_model_id and plan_id and ws.selected_model_id in plans.model_access(db, plan_id):
        model = db.get(AIModel, ws.selected_model_id)
        if model is not None and model.is_active:
            return ws.selected_model_id
    return _default_model_id(db, plan_id)


def overview(db: Session, user: User) -> dict:
    """The model picker and allowance panel of the client dashboard."""
    wid = tenancy.effective(db)
    ws = db.get(Workspace, wid)
    ent = entitlements.for_workspace(db, wid)
    if ent.unlimited:
        return {"platform": True, "models": [], "locked_models": [], "selected_model_id": None, "can_select": False}
    access = plans.model_access(db, ent.plan.id) if ent.plan else {}
    used = usage.used_by_model(db, wid, "campaigns", ent.period_key)
    models = []
    for m in db.scalars(_active_models_query()):
        if m.id not in access:
            continue
        row = public_model(m, access[m.id])
        limit = row["campaign_limit"]
        row.update(campaigns_used=used.get(m.id, 0), campaigns_remaining=None if limit is None else max(0, limit - used.get(m.id, 0)))
        models.append(row)
    locked = [public_model(m) | {"available_on": _plans_with(db, m.id)} for m in db.scalars(_active_models_query()) if m.id not in access]
    return {"platform": False, "models": models, "locked_models": locked, "selected_model_id": selected_model_id(db, ws, ent),
            "can_select": auth_service.has_permission(user, "models.select")}


def _plans_with(db: Session, model_id: str) -> list[str]:
    from app.models import Plan
    rows = db.execute(select(Plan.name).join(PlanModelAccess, PlanModelAccess.plan_id == Plan.id)
                      .where(PlanModelAccess.model_id == model_id, Plan.is_active.is_(True), Plan.is_public.is_(True)).order_by(Plan.sort_order))
    return [r[0] for r in rows]


def select_model(db: Session, user: User, model_id: str) -> dict:
    auth_service.require(user, "models.select")
    wid = tenancy.effective(db)
    ent = entitlements.for_workspace(db, wid)
    entitlements.require_active(ent)
    model = db.get(AIModel, model_id)
    if model is None or not model.is_active or model.is_challenger:
        raise NotFound("Model not found")
    if ent.plan is None or model_id not in plans.model_access(db, ent.plan.id):
        raise ValidationFailed("This model is not included in your plan. Upgrade to use it.", details={"model_id": model_id})
    ws = db.get(Workspace, wid)
    ws.selected_model_id = model_id
    activity.log(db, "ai.model_selected", actor=user, entity="workspace", entity_id=wid, details={"model_id": model_id, "category": model.category})
    db.commit()
    invalidate()
    return overview(db, user)


# ------------------------------------------------------------------------------------------------ routing (backend only)
def provider_key(p: AIProvider) -> str:
    if not p.secrets_ciphertext:
        return ""
    try:
        return decrypt_token(p.secrets_ciphertext)
    except Exception:  # noqa: BLE001 - key rotated: reported as not configured, never crashes the caller
        return ""


def _routing(m: AIModel | None, p: AIProvider | None, role: str) -> dict:
    out = {"role": role, "configured": False, "enabled": False, "reason": "", "review_policy": {}, "caps": {}}
    if m is None:
        out["reason"] = ("No AI model is available on your plan yet; contact support" if role == "main"
                         else "No independent reviewer model is configured by the platform")
        return out
    key = provider_key(p) if p else ""
    pricing = ({"input": m.input_cost_per_mtok, "output": m.output_cost_per_mtok}
               if m.input_cost_per_mtok is not None and m.output_cost_per_mtok is not None else None)
    out.update(provider=p.provider if p else "", model=m.model, api_key=key, enabled=bool(p and p.enabled and m.is_active),
               model_meta=dict(m.model_meta or {}), pricing=pricing, catalog_model_id=m.id, configured=bool(key))
    if not key:
        out["reason"] = "The AI service is temporarily unavailable (provider credentials missing); contact support"
    return out


def resolve_for_workspace(workspace_id: str, role: str) -> dict:
    ckey = f"{workspace_id}:{role}"
    hit = _cache.get(ckey)
    if hit and time.monotonic() - hit[0] < TTL_SECONDS:
        return hit[1]
    with session_scope() as db:
        if role == "challenger":
            m = db.scalar(select(AIModel).join(AIProvider, AIProvider.id == AIModel.provider_id)
                          .where(AIModel.is_challenger.is_(True), AIModel.is_active.is_(True), AIProvider.enabled.is_(True))
                          .order_by(AIModel.sort_order))
        else:
            ws = db.get(Workspace, workspace_id)
            mid = selected_model_id(db, ws, entitlements.for_workspace(db, workspace_id)) if ws else None
            m = db.get(AIModel, mid) if mid else None
        out = _routing(m, db.get(AIProvider, m.provider_id) if m is not None else None, role)
    _cache[ckey] = (time.monotonic(), out)
    return out
