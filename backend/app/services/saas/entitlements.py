"""What a workspace may do right now: its effective plan, status, features, limits and models. Checked on the BACKEND before every
restricted operation (campaign builds, AI calls, gated features); the frontend only displays the same data.

Effective plan: the subscription's plan while the subscription is in good standing, else the free plan (when one is configured),
else nothing (restricted operations are refused with 402 Payment Required). The platform workspace is unlimited.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tenancy
from app.core.errors import AppError
from app.models import AIModel, Plan, Subscription, Workspace
from app.services.saas import plans as plan_svc
from app.services.saas import usage

GOOD_STANDING = {"free", "trialing", "active", "past_due", "scheduled_cancel"}  # past_due: Creem is retrying the payment (grace)


class PaymentRequired(AppError):
    status_code = 402
    code = "payment_required"


class LimitReached(AppError):
    status_code = 402
    code = "limit_reached"


class FeatureNotIncluded(AppError):
    status_code = 403
    code = "feature_not_in_plan"


@dataclass
class Entitlements:
    workspace_id: str
    unlimited: bool                      # the platform workspace
    plan: Plan | None
    subscription: Subscription | None
    status: str
    features: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)
    period: str = "month"
    period_key: str = ""

    @property
    def active(self) -> bool:
        return self.unlimited or self.plan is not None

    def limit(self, metric: str) -> int | None:
        return None if self.unlimited else self.limits.get(metric)

    def has(self, feature: str) -> bool:
        return self.unlimited or bool(self.features.get(feature))


def _in_good_standing(sub: Subscription | None, now: datetime) -> bool:
    if sub is None or sub.status not in GOOD_STANDING:
        return False
    end = sub.current_period_end
    if sub.status in ("scheduled_cancel",) and end is not None and end.replace(tzinfo=end.tzinfo or timezone.utc) < now:
        return False  # the cancellation took effect; the expired webhook may still be on its way
    return True


def for_workspace(db: Session, workspace_id: str) -> Entitlements:
    now = datetime.now(timezone.utc)
    if workspace_id == tenancy.platform_workspace_id(db):
        return Entitlements(workspace_id, True, None, None, "platform", period_key=usage.period_key("month", now))
    ws = db.get(Workspace, workspace_id)
    with tenancy.unscoped():
        sub = db.scalar(select(Subscription).where(Subscription.workspace_id == workspace_id))
    good = sub is not None and _in_good_standing(sub, now)
    plan = db.get(Plan, sub.plan_id) if good else None
    status = sub.status if good else "none"
    if plan is None:  # no subscription, or it lapsed: the free plan when one is configured
        plan = plan_svc.free_plan(db)
        status = "free" if plan else (sub.status if sub else "none")
    overrides = (ws.feature_overrides or {}) if ws else {}
    features = {**((plan.features or {}) if plan else {}), **{k: bool(v) for k, v in overrides.items()}}
    period = plan.usage_period if plan else "month"
    return Entitlements(workspace_id, False, plan, sub, status, features, dict(plan.limits or {}) if plan else {}, period,
                        usage.period_key(period, now))


def current(db: Session) -> Entitlements | None:
    """Entitlements of the workspace in scope (None outside a tenant scope: tooling and tests run unrestricted)."""
    wid = tenancy.current()
    return for_workspace(db, wid) if wid else None


# ------------------------------------------------------------------------------------------------ guards
def require_active(ent: Entitlements) -> None:
    if not ent.active:
        raise PaymentRequired("Your workspace has no active subscription. Choose a plan on the Billing page to continue.",
                              details={"status": ent.status})


def require_feature(db: Session, feature: str) -> None:
    ent = current(db)
    if ent is None:
        return
    require_active(ent)
    if not ent.has(feature):
        label = plan_svc.FEATURES.get(feature, feature)
        raise FeatureNotIncluded(f"{label} is not included in your plan. Upgrade on the Billing page.",
                                 details={"feature": feature, "plan": ent.plan.code if ent.plan else None})


def allowance(db: Session, ent: Entitlements, metric: str) -> int | None:
    base = ent.limit(metric)
    return None if base is None else base + usage.credits(db, ent.workspace_id, metric, ent.period_key)


def model_campaign_allowance(db: Session, ent: Entitlements, model_id: str) -> int | None:
    if ent.unlimited or ent.plan is None:
        return None
    access = plan_svc.model_access(db, ent.plan.id).get(model_id)
    return access.campaign_limit if access else None


def consume_campaign(db: Session, model_id: str | None) -> dict | None:
    """Reserve one campaign build for the workspace in scope (and for its selected model when that model has its own allowance).
    Raises LimitReached when either allowance is used up. Returns the reservation (for release) or None outside a tenant scope."""
    ent = current(db)
    if ent is None or ent.unlimited:
        return None
    require_active(ent)
    total = allowance(db, ent, "campaigns")
    if not usage.try_consume(db, ent.workspace_id, "campaigns", ent.period_key, 1, total):
        raise LimitReached(f"You have used all {total} campaign builds included this {ent.period}. Upgrade your plan or buy extra "
                           "campaigns on the Billing page.", details={"metric": "campaigns", "limit": total})
    per_model = model_campaign_allowance(db, ent, model_id) if model_id else None
    if model_id and not usage.try_consume(db, ent.workspace_id, "campaigns", ent.period_key, 1, per_model, model_id=model_id):
        usage.release(db, ent.workspace_id, "campaigns", ent.period_key, 1)
        model = db.get(AIModel, model_id)
        raise LimitReached(f"You have used all {per_model} campaign builds included for the "
                           f"{model.display_name if model else 'selected'} model this {ent.period}. Choose another model or upgrade.",
                           details={"metric": "campaigns", "model_id": model_id, "limit": per_model})
    return {"workspace_id": ent.workspace_id, "period_key": ent.period_key, "model_id": model_id or ""}


def release_campaign(db: Session, reservation: dict | None) -> None:
    if not reservation:
        return
    usage.release(db, reservation["workspace_id"], "campaigns", reservation["period_key"], 1)
    if reservation.get("model_id"):
        usage.release(db, reservation["workspace_id"], "campaigns", reservation["period_key"], 1, model_id=reservation["model_id"])


# per-process sliding window for the plan's AI rate limit (requests per minute per workspace)
_recent: dict[str, list[float]] = {}


def _rate_ok(workspace_id: str, per_minute: int | None) -> bool:
    if not per_minute:
        return True
    now = time.monotonic()
    hits = [t for t in _recent.get(workspace_id, []) if now - t < 60]
    if len(hits) >= per_minute:
        _recent[workspace_id] = hits
        return False
    hits.append(now)
    _recent[workspace_id] = hits
    return True


def check_ai_call(db: Session, estimate_tokens: int, model_id: str | None) -> Entitlements | None:
    """Before an AI request: subscription active, run allowance, token allowance (incl. the model's own cap) and rate limit.
    Takes one AI run; tokens are recorded after the call with the real count (record_ai_usage)."""
    ent = current(db)
    if ent is None or ent.unlimited:
        return ent
    require_active(ent)
    if not _rate_ok(ent.workspace_id, ent.limit("rate_per_minute")):
        raise LimitReached("Too many AI requests in the last minute for your plan; wait a moment and retry.",
                           details={"metric": "rate_per_minute", "limit": ent.limit("rate_per_minute")})
    tokens_cap = allowance(db, ent, "tokens")
    if tokens_cap is not None and usage.used(db, ent.workspace_id, "tokens", ent.period_key) + estimate_tokens > tokens_cap:
        raise LimitReached(f"This request would pass your plan's {tokens_cap:,}-token allowance for this {ent.period}.",
                           details={"metric": "tokens", "limit": tokens_cap})
    if model_id and ent.plan is not None:
        access = plan_svc.model_access(db, ent.plan.id).get(model_id)
        if access and access.token_limit is not None and \
                usage.used(db, ent.workspace_id, "tokens", ent.period_key, model_id) + estimate_tokens > access.token_limit:
            raise LimitReached("This request would pass the token allowance of the selected model; choose another model or upgrade.",
                               details={"metric": "tokens", "model_id": model_id, "limit": access.token_limit})
    runs_cap = allowance(db, ent, "ai_runs")
    if not usage.try_consume(db, ent.workspace_id, "ai_runs", ent.period_key, 1, runs_cap):
        raise LimitReached(f"You have used all {runs_cap} AI runs included this {ent.period}.", details={"metric": "ai_runs", "limit": runs_cap,
                                   "resets_at": usage.period_bounds(ent.period)[1].isoformat()})
    return ent


def release_ai_run(db: Session, ent: Entitlements | None) -> None:
    """A call that failed or whose answer was rejected does not count as an AI run (owner's rule: only successful runs count).
    Its tokens still count: they were really spent."""
    if ent is None or ent.unlimited:
        return
    from sqlalchemy import func, update

    from app.models import UsageCounter
    # one atomic UPDATE, like try_consume's INSERT .. ON CONFLICT (an ORM read-modify-write could see a stale counter)
    db.execute(update(UsageCounter).where(
        UsageCounter.workspace_id == ent.workspace_id, UsageCounter.metric == "ai_runs", UsageCounter.period_key == ent.period_key,
        UsageCounter.model_id == usage.ALL_MODELS).values(used=func.greatest(UsageCounter.used - 1, 0), updated_at=func.now())
        .execution_options(tenant_unscoped=True, synchronize_session=False))


def record_ai_usage(db: Session, ent: Entitlements | None, tokens: int, model_id: str | None, cost_usd: float) -> None:
    if ent is None or tokens <= 0:
        return
    usage.record(db, ent.workspace_id, "tokens", ent.period_key, tokens, cost_usd=cost_usd)
    if model_id:
        usage.record(db, ent.workspace_id, "tokens", ent.period_key, tokens, model_id=model_id, cost_usd=cost_usd)
