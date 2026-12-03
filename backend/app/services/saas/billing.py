"""Billing for a workspace: checkout, plan changes, cancel/resume, the Creem customer portal, history, and the verified webhook.

Rules: a paid plan is activated only by data from Creem (a signed webhook, or a server-to-server API read after the redirect).
The success redirect itself proves nothing and only triggers that read. Every webhook event is stored once (provider + event id),
so Creem's retries are idempotent; a failed event is retried by Creem and processed again.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import tenancy
from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.util import new_id
from app.models import BillingEvent, CreditPack, Payment, Plan, User
from app.services import activity, auth_service
from app.services.saas import billing_sync as sync
from app.services.saas import creem, plans

log = logging.getLogger("gaa.billing")
SUBSCRIPTION_EVENTS = {"subscription.active", "subscription.paid", "subscription.canceled", "subscription.scheduled_cancel",
                       "subscription.past_due", "subscription.unpaid", "subscription.expired", "subscription.trialing",
                       "subscription.paused", "subscription.update"}


class InvalidSignature(AppError):
    status_code = 401
    code = "invalid_signature"


def _workspace(db: Session) -> str:
    return tenancy.effective(db)


def _return_url(path: str = "/billing") -> str:
    return get_settings().APP_URL.rstrip("/") + path


# ------------------------------------------------------------------------------------------------ overview
def overview(db: Session, user: User) -> dict:
    auth_service.require(user, "billing.view")
    from app.services.saas import account, entitlements
    wid = _workspace(db)
    ent = entitlements.for_workspace(db, wid)
    sub = None if ent.unlimited else sync.subscription_row(db, wid)
    db.commit()  # subscription_row may have created the row (and released its lock)
    packs = db.scalars(select(CreditPack).where(CreditPack.is_active.is_(True)).order_by(CreditPack.price_cents))
    return {"payments": {"configured": creem.configured(), "mode": creem.mode()},
            "plan": None if ent.plan is None else plans.serialize_public(ent.plan), "status": ent.status, "platform": ent.unlimited,
            "subscription": account.subscription_view(sub), "has_customer": bool(sub and sub.creem_customer_id),
            "checkout_pending": bool(sub and sub.pending_checkout_id),
            "credit_packs": [{"id": p.id, "name": p.name, "metric": p.metric, "amount": p.amount, "price_cents": p.price_cents,
                              "currency": p.currency, "purchasable": bool(p.creem_product_id)} for p in packs],
            "can_manage": auth_service.has_permission(user, "billing.manage")}


def history(db: Session, user: User) -> list[dict]:
    auth_service.require(user, "billing.view")
    rows = db.scalars(select(Payment).where(Payment.workspace_id == _workspace(db)).order_by(Payment.paid_at.desc()).limit(200))
    return [{"id": p.id, "kind": p.kind, "description": p.description, "amount_cents": p.amount_cents, "tax_cents": p.tax_cents,
             "refunded_cents": p.refunded_cents, "currency": p.currency, "status": p.status,
             "paid_at": p.paid_at.isoformat() if p.paid_at else None,
             "period_start": p.period_start.isoformat() if p.period_start else None,
             "period_end": p.period_end.isoformat() if p.period_end else None} for p in rows]


# ------------------------------------------------------------------------------------------------ checkout and changes
def checkout(db: Session, user: User, plan_id: str, interval: str) -> dict:
    """A Creem checkout for a paid plan. A workspace with a live Creem subscription changes plan instead (no second subscription)."""
    auth_service.require(user, "billing.manage")
    if interval not in ("month", "year"):
        raise ValidationFailed("Choose monthly or yearly billing")
    plan = plans.get(db, plan_id)
    if plan.is_free:
        return cancel(db, user)
    if not plans.purchasable(plan, interval):
        raise ValidationFailed(f"The {plan.name} plan is not available for {interval}ly billing yet")
    wid = _workspace(db)
    sub = sync.subscription_row(db, wid)
    if sub.provider == "creem" and sub.creem_subscription_id and sub.status not in ("canceled", "expired"):
        db.rollback()
        return change_plan(db, user, plan_id, interval)
    product = plan.creem_product_monthly if interval == "month" else plan.creem_product_yearly
    request_id = new_id()
    out = creem.create_checkout(product_id=product, request_id=request_id, email=user.email,
                                success_url=_return_url("/billing?checkout=return"),
                                metadata={"workspace_id": wid, "plan_id": plan.id, "interval": interval, "kind": "subscription",
                                          "user_id": user.id})
    sub.pending_checkout_id = str(out.get("id") or "")
    activity.log(db, "billing.checkout_started", actor=user, entity="plan", entity_id=plan.id, details={"interval": interval})
    db.commit()
    if not out.get("checkout_url"):
        raise creem.CreemError("The payment provider returned no checkout link")
    return {"checkout_url": out["checkout_url"]}


def buy_credits(db: Session, user: User, pack_id: str) -> dict:
    auth_service.require(user, "billing.manage")
    pack = db.get(CreditPack, pack_id)
    if pack is None or not pack.is_active:
        raise NotFound("Credit pack not found")
    if not pack.creem_product_id:
        raise ValidationFailed("This credit pack is not available for purchase yet")
    from app.services.saas import entitlements
    entitlements.require_active(entitlements.for_workspace(db, _workspace(db)))
    out = creem.create_checkout(product_id=pack.creem_product_id, request_id=new_id(), email=user.email,
                                success_url=_return_url("/billing?checkout=return"),
                                metadata={"workspace_id": _workspace(db), "pack_id": pack.id, "kind": "credit_pack", "user_id": user.id})
    activity.log(db, "billing.credit_checkout_started", actor=user, entity="credit_pack", entity_id=pack.id)
    db.commit()
    return {"checkout_url": out["checkout_url"]}


def _live_creem(db: Session) -> "sync.Subscription":
    sub = sync.subscription_row(db, _workspace(db))
    if sub.provider != "creem" or not sub.creem_subscription_id:
        db.rollback()
        raise Conflict("There is no paid subscription to change")
    return sub


def change_plan(db: Session, user: User, plan_id: str, interval: str) -> dict:
    """Upgrade or downgrade through Creem (prorated). The new plan applies from Creem's answer, never from the request."""
    auth_service.require(user, "billing.manage")
    plan = plans.get(db, plan_id)
    if not plans.purchasable(plan, interval):
        raise ValidationFailed(f"The {plan.name} plan is not available for {interval}ly billing yet")
    sub = _live_creem(db)
    product = plan.creem_product_monthly if interval == "month" else plan.creem_product_yearly
    if product == sub.creem_product_id:
        db.rollback()
        raise Conflict("You are already on this plan")
    obj = creem.upgrade_subscription(sub.creem_subscription_id, product)
    sync.apply_subscription(db, sub.workspace_id, obj, source="api.upgrade")
    activity.log(db, "billing.plan_changed", actor=user, entity="plan", entity_id=plan.id, details={"interval": interval})
    db.commit()
    return overview(db, user)


def cancel(db: Session, user: User) -> dict:
    """Cancel at the end of the paid period (the plan stays usable until then; then the workspace returns to the free plan)."""
    auth_service.require(user, "billing.manage")
    sub = _live_creem(db)
    creem.cancel_subscription(sub.creem_subscription_id)
    sync.apply_subscription(db, sub.workspace_id, creem.get_subscription(sub.creem_subscription_id), source="api.cancel")
    activity.log(db, "billing.cancel_requested", actor=user, entity="subscription", entity_id=sub.id)
    db.commit()
    return overview(db, user)


def resume(db: Session, user: User) -> dict:
    auth_service.require(user, "billing.manage")
    sub = _live_creem(db)
    if sub.status not in ("scheduled_cancel", "paused"):
        db.rollback()
        raise Conflict("The subscription is not scheduled to cancel")
    creem.resume_subscription(sub.creem_subscription_id)
    sync.apply_subscription(db, sub.workspace_id, creem.get_subscription(sub.creem_subscription_id), source="api.resume")
    activity.log(db, "billing.resumed", actor=user, entity="subscription", entity_id=sub.id)
    db.commit()
    return overview(db, user)


def portal(db: Session, user: User) -> dict:
    auth_service.require(user, "billing.manage")
    sub = sync.subscription_row(db, _workspace(db))
    db.rollback()
    if not sub.creem_customer_id:
        raise Conflict("There is no billing account yet; subscribe to a plan first")
    return {"url": creem.customer_portal(sub.creem_customer_id)}


def refresh(db: Session, user: User) -> dict:
    """After the checkout redirect (or on demand): read the real state from Creem's API. Never trusts redirect parameters."""
    auth_service.require(user, "billing.view")
    if not creem.configured():
        return overview(db, user)
    sub = sync.subscription_row(db, _workspace(db))
    if sub.pending_checkout_id:
        chk = creem.get_checkout(sub.pending_checkout_id)
        if chk.get("status") == "completed":
            sync.apply_checkout(db, chk, source="api.checkout")
    elif sub.provider == "creem" and sub.creem_subscription_id:
        sync.apply_subscription(db, sub.workspace_id, creem.get_subscription(sub.creem_subscription_id), source="api.refresh")
    db.commit()
    return overview(db, user)


# ------------------------------------------------------------------------------------------------ webhook
def handle_webhook(db: Session, raw: bytes, signature: str | None) -> dict:
    if not creem.verify_signature(raw, signature):
        raise InvalidSignature("Invalid webhook signature")
    try:
        event = json.loads(raw)
    except ValueError as exc:
        raise ValidationFailed("Invalid JSON") from exc
    event_id, etype, obj = str(event.get("id") or ""), str(event.get("eventType") or ""), event.get("object") or {}
    if not event_id or not etype or not isinstance(obj, dict):
        raise ValidationFailed("Not a Creem event")
    row = _claim_event(db, event_id, etype, event)
    if row is None:
        return {"status": "duplicate"}
    try:
        wid, status = _dispatch(db, etype, obj)
        row.workspace_id, row.status, row.processed_at = wid, status, datetime.now(timezone.utc)
        db.commit()
    except Exception as exc:
        db.rollback()
        log.exception("Creem event %s (%s) failed", event_id, etype)
        row = db.scalar(select(BillingEvent).where(BillingEvent.provider == "creem", BillingEvent.event_id == event_id))
        row.status, row.error = "FAILED", f"{type(exc).__name__}: {str(exc)[:500]}"
        db.commit()
        raise  # a 5xx makes Creem retry; the retry processes it again (FAILED events are not duplicates)
    return {"status": row.status.lower()}


def _claim_event(db: Session, event_id: str, etype: str, payload: dict) -> BillingEvent | None:
    """The event row, locked; None when it was processed already (a retry)."""
    try:
        db.add(BillingEvent(provider="creem", event_id=event_id, event_type=etype, payload=payload, status="RECEIVED"))
        db.commit()
    except IntegrityError:
        db.rollback()
    row = db.scalar(select(BillingEvent).where(BillingEvent.provider == "creem", BillingEvent.event_id == event_id).with_for_update())
    if row.status in ("PROCESSED", "IGNORED"):
        db.rollback()
        return None
    return row


def _dispatch(db: Session, etype: str, obj: dict) -> tuple[str | None, str]:
    if etype == "checkout.completed":
        return sync.apply_checkout(db, obj, source="webhook"), "PROCESSED"
    if etype in SUBSCRIPTION_EVENTS:
        sub_id = sync.ref_id(obj)
        wid = sync.find_workspace(db, obj.get("metadata"), sub_id, sync.ref_id(obj.get("customer")))
        if wid is None:
            return None, "IGNORED"
        # confirm with Creem's API when it is reachable (authoritative current state; events may arrive out of order)
        state = obj
        if creem.configured():
            try:
                state = {**obj, **creem.get_subscription(sub_id)}
            except creem.CreemError:
                log.warning("could not confirm subscription %s with Creem; using the signed event", sub_id)
        if etype == "subscription.expired":
            state = {**state, "status": "expired"}
        sync.apply_subscription(db, wid, state, source=f"webhook.{etype}")
        return wid, "PROCESSED"
    if etype in ("refund.created", "dispute.created"):
        return _refund_or_dispute(db, etype, obj)
    return None, "IGNORED"


def _refund_or_dispute(db: Session, etype: str, obj: dict) -> tuple[str | None, str]:
    tx_id = sync.ref_id(obj.get("transaction"))
    with tenancy.unscoped():
        pay = db.scalar(select(Payment).where(Payment.creem_transaction_id == tx_id)) if tx_id else None
    if pay is None:
        return None, "IGNORED"
    if etype == "refund.created":
        pay.refunded_cents = min(pay.amount_cents, pay.refunded_cents + int(obj.get("refund_amount") or 0))
        pay.status = "refunded" if pay.refunded_cents >= pay.amount_cents else "partially_refunded"
    else:
        pay.status = "disputed"
    with tenancy.scope(pay.workspace_id):
        activity.log(db, f"billing.{etype.split('.')[0]}", entity="payment", entity_id=pay.id, details={"transaction": tx_id})
    return pay.workspace_id, "PROCESSED"


# ------------------------------------------------------------------------------------------------ platform admin
def grant_plan(db: Session, admin: User, workspace_id: str, plan_id: str) -> None:
    """An administrator puts a workspace on a plan without payment (internal grant; e.g. a partner). Never touches Creem."""
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise NotFound("Plan not found")
    sub = sync.subscription_row(db, workspace_id)
    if sub.provider == "creem" and sub.status not in ("canceled", "expired"):
        raise Conflict("This workspace has a paid Creem subscription; change it in Creem or cancel it first")
    sub.plan_id, sub.provider, sub.granted_by_id = plan.id, "internal", admin.id
    sub.status, sub.interval = ("free" if plan.is_free else "active"), "none"
    sub.current_period_start, sub.current_period_end = datetime.now(timezone.utc), None
    with tenancy.scope(workspace_id):
        activity.log(db, "billing.plan_granted", actor=admin, entity="plan", entity_id=plan.id)
    from app.services.saas import ai_catalog
    ai_catalog.invalidate()
