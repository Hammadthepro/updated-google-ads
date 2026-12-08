"""Platform administration of the AI catalogue: provider keys (encrypted, write-only), real key tests, model discovery, and the
client-facing model list (name, category, description, costs, activation).

Keys never leave the backend: views return a fingerprint and status only.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ads_oauth import encrypt_token
from app.adapters.ai import providers as P
from app.adapters.base import AdapterError
from app.core.errors import NotFound, ValidationFailed
from app.core.util import fingerprint
from app.models import AIModel, AIProvider, PlanModelAccess, User
from app.services import activity
from app.services.saas import ai_catalog, plans

EDITABLE_MODEL_FIELDS = ("display_name", "category", "description", "use_cases", "show_model_name", "is_active",
                         "sort_order", "input_cost_per_mtok", "output_cost_per_mtok", "context_window", "max_output_tokens")


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def serialize_provider(p: AIProvider) -> dict:
    spec = P.SPECS.get(p.provider)
    return {"id": p.id, "provider": p.provider, "label": p.label or (spec.label if spec else p.provider), "enabled": p.enabled,
            "status": p.status, "key_set": bool(p.secrets_ciphertext), "key_fingerprint": p.key_fingerprint, "last_error": p.last_error,
            "last_test_at": _iso(p.last_test_at), "models_fetched_at": _iso(p.models_fetched_at),
            "key_hint": spec.key_hint if spec else "", "console": spec.console if spec else ""}


def serialize_model(m: AIModel, plan_ids: list[str] | None = None) -> dict:
    return {"id": m.id, "provider_id": m.provider_id, "model": m.model, **{f: getattr(m, f) for f in EDITABLE_MODEL_FIELDS},
            "use_cases": list(m.use_cases or []), "plan_ids": plan_ids or []}


def catalogue(db: Session) -> dict:
    access: dict[str, list[str]] = {}
    for a in db.scalars(select(PlanModelAccess)):
        access.setdefault(a.model_id, []).append(a.plan_id)
    provs = list(db.scalars(select(AIProvider).order_by(AIProvider.provider)))
    known = {p.provider for p in provs}
    return {"providers": [serialize_provider(p) for p in provs],
            "available_providers": [{"provider": k, "label": s.label} for k, s in P.SPECS.items() if k not in known],
            "models": [serialize_model(m, access.get(m.id)) for m in db.scalars(select(AIModel).order_by(AIModel.sort_order, AIModel.display_name))],
            "categories": plans.CATEGORIES}


def _provider(db: Session, provider_id: str) -> AIProvider:
    p = db.get(AIProvider, provider_id)
    if p is None:
        raise NotFound("Provider not found")
    return p


def save_provider(db: Session, admin: User, provider: str, *, api_key: str = "", enabled: bool | None = None, label: str | None = None) -> dict:
    """Create/update a provider. A blank key keeps the stored one. A new key is tested with a real request before it is enabled."""
    if provider not in P.SPECS:
        raise ValidationFailed("Unknown AI provider")
    p = db.scalar(select(AIProvider).where(AIProvider.provider == provider))
    if p is None:
        p = AIProvider(provider=provider, label=P.SPECS[provider].label, enabled=False, status="NOT_CONFIGURED")
        db.add(p)
    if label is not None:
        p.label = label.strip()[:80]
    if api_key.strip():
        p.secrets_ciphertext, p.key_fingerprint = encrypt_token(api_key.strip()), fingerprint(api_key.strip())
        p.status, p.last_error = "UNTESTED", ""
    if enabled is not None:
        if enabled and not p.secrets_ciphertext:
            raise ValidationFailed("Save an API key before enabling this provider")
        p.enabled = enabled
    p.updated_by_id = admin.id
    db.flush()
    activity.log(db, "ai.provider_saved", actor=admin, entity="ai_provider", entity_id=p.id,
                 details={"provider": provider, "key_changed": bool(api_key.strip()), "enabled": p.enabled})
    if api_key.strip():
        test_provider(db, admin, p.id)
    db.commit()
    ai_catalog.invalidate()
    return serialize_provider(p)


def test_provider(db: Session, admin: User, provider_id: str) -> dict:
    p = _provider(db, provider_id)
    key = ai_catalog.provider_key(p)
    if not key:
        raise ValidationFailed("No readable API key is stored for this provider")
    try:
        P.check_key(p.provider, key)
        p.status, p.last_error = "CONNECTED", ""
    except AdapterError as exc:
        p.status, p.last_error = "FAILED", exc.message[:500]
    p.last_test_at = datetime.now(timezone.utc)
    activity.log(db, "ai.provider_tested", actor=admin, entity="ai_provider", entity_id=p.id, details={"status": p.status})
    db.commit()
    return serialize_provider(p)


def discover_models(db: Session, admin: User, provider_id: str) -> dict:
    """Read the provider's model list (real request) so the admin can add models without typing ids."""
    p = _provider(db, provider_id)
    key = ai_catalog.provider_key(p)
    if not key:
        raise ValidationFailed("No readable API key is stored for this provider")
    try:
        found = P.list_models(p.provider, key)
    except AdapterError as exc:
        raise ValidationFailed(f"The provider refused the model listing: {exc.message}") from None
    p.models_cache = [m.to_dict() for m in found][:2000]
    p.models_fetched_at = datetime.now(timezone.utc)
    _backfill_meta(db, p)
    db.commit()
    return {"provider": serialize_provider(p), "models": p.models_cache}


def _backfill_meta(db: Session, p: AIProvider) -> None:
    """Give catalogue models added before the listing was read (or by typing an id) the provider's metadata. Without it a reasoning
    model's hidden reasoning is not capped and can use the whole output budget before the answer starts."""
    cache = {x.get("id"): x for x in p.models_cache or []}
    for m in db.scalars(select(AIModel).where(AIModel.provider_id == p.id)):
        hit = cache.get(m.model)
        if hit and not (m.model_meta or {}).get("capabilities"):
            m.model_meta = hit
            m.context_window = m.context_window or hit.get("context_window")
            m.max_output_tokens = m.max_output_tokens or hit.get("max_output")


def _cached_meta(p: AIProvider, name: str) -> dict:
    """The provider's metadata for a model id, reading the model list once when it has not been read yet (best effort)."""
    key = ai_catalog.provider_key(p)
    if not p.models_cache and key:
        try:
            p.models_cache = [x.to_dict() for x in P.list_models(p.provider, key)][:2000]
            p.models_fetched_at = datetime.now(timezone.utc)
        except AdapterError:
            return {}
    return next((x for x in p.models_cache or [] if x.get("id") == name), {})


def _apply_model_fields(m: AIModel, body: dict) -> None:
    for f in EDITABLE_MODEL_FIELDS:
        if f not in body:
            continue
        v = body[f]
        if f == "category" and v not in plans.CATEGORIES:
            raise ValidationFailed("Category must be low_cost, balanced or premium")
        if f == "use_cases":
            v = [str(x).strip()[:120] for x in (v or []) if str(x).strip()][:12]
        if f in ("input_cost_per_mtok", "output_cost_per_mtok") and v not in (None, ""):
            v = float(v)
            if v < 0:
                raise ValidationFailed("Costs cannot be negative")
        if f in ("input_cost_per_mtok", "output_cost_per_mtok", "context_window", "max_output_tokens") and v == "":
            v = None
        setattr(m, f, v)


def save_model(db: Session, admin: User, body: dict, model_id: str | None = None) -> dict:
    if model_id:
        m = db.get(AIModel, model_id)
        if m is None:
            raise NotFound("Model not found")
    else:
        p = _provider(db, body.get("provider_id") or "")
        name = str(body.get("model") or "").strip()
        if not name:
            raise ValidationFailed("Enter the provider's model id")
        if db.scalar(select(AIModel.id).where(AIModel.provider_id == p.id, AIModel.model == name)):
            raise ValidationFailed("This model is already in the catalogue")
        cached = _cached_meta(p, name)
        m = AIModel(provider_id=p.id, model=name, display_name=cached.get("name") or name, category="balanced",
                    context_window=cached.get("context_window"), max_output_tokens=cached.get("max_output"),
                    input_cost_per_mtok=(cached.get("pricing") or {}).get("input"),
                    output_cost_per_mtok=(cached.get("pricing") or {}).get("output"), use_cases=[], model_meta=cached)
        db.add(m)
    _apply_model_fields(m, body)
    if not (m.display_name or "").strip():
        raise ValidationFailed("Enter a client-facing name")
    db.flush()
    if "plan_ids" in body:
        _set_plans(db, m.id, list(body.get("plan_ids") or []))
    activity.log(db, "ai.model_saved", actor=admin, entity="ai_model", entity_id=m.id, details={k: body[k] for k in body if k != "model_meta"})
    db.commit()
    ai_catalog.invalidate()
    return serialize_model(m, list(db.scalars(select(PlanModelAccess.plan_id).where(PlanModelAccess.model_id == m.id))))


def _set_plans(db: Session, model_id: str, plan_ids: list[str]) -> None:
    rows = {a.plan_id: a for a in db.scalars(select(PlanModelAccess).where(PlanModelAccess.model_id == model_id))}
    for pid in set(rows) - set(plan_ids):
        db.delete(rows[pid])
    for pid in set(plan_ids) - set(rows):
        plans.get(db, pid)
        db.add(PlanModelAccess(plan_id=pid, model_id=model_id))


def delete_model(db: Session, admin: User, model_id: str) -> None:
    """Deactivating keeps history; deleting removes it from every plan (usage rows keep the id as plain text)."""
    m = db.get(AIModel, model_id)
    if m is None:
        raise NotFound("Model not found")
    db.delete(m)
    activity.log(db, "ai.model_deleted", actor=admin, entity="ai_model", entity_id=model_id, details={"model": m.model})
    db.commit()
    ai_catalog.invalidate()
