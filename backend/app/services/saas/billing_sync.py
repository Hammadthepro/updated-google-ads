"""Apply what Creem says (a webhook already verified, or a server-to-server API response) to our subscription and payment rows.

The ONLY way a paid plan becomes active is through here, from data that came from Creem itself, never from the browser.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core import tenancy
from app.models import CreditPack, Payment, Plan, Subscription, Workspace
from app.services import activity
from app.services.saas import ai_catalog, usage

log = logging.getLogger("gaa.billing")
CREEM_STATUSES = {"active", "trialing", "past_due", "unpaid", "paused", "scheduled_cancel", "canceled", "expired"}


def ts(value) -> datetime | None:
    """Creem sends ISO date-times in objects and Unix milliseconds in some envelopes."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ref_id(value) -> str:
    """Creem embeds related objects either as an object or as its id."""
    if isinstance(value, dict):
        return str(value.get("id") or "")
    return str(value or "")


def plan_for_product(db: Session, product_id: str) -> tuple[Plan | None, str]:
    if not product_id:
        return None, ""
    plan = db.scalar(select(Plan).where(or_(Plan.creem_product_monthly == product_id, Plan.creem_product_yearly == product_id)))
    if plan is None:
        return None, ""
    return plan, "month" if plan.creem_product_monthly == product_id else "year"


def find_workspace(db: Session, metadata: dict | None, subscription_id: str = "", customer_id: str = "") -> str | None:
    """Our workspace for a Creem object: the id we put in the checkout metadata, else a subscription/customer we already know."""
    with tenancy.unscoped():
        wid = (metadata or {}).get("workspace_id")
        if wid and db.get(Workspace, wid) is not None:
            return wid
        for col, val in ((Subscription.creem_subscription_id, subscription_id), (Subscription.creem_customer_id, customer_id)):
            if val:
                found = db.scalar(select(Subscription.workspace_id).where(col == val))
                if found:
                    return found
    return None


def subscription_row(db: Session, workspace_id: str) -> Subscription:
    with tenancy.unscoped():
        sub = db.scalar(select(Subscription).where(Subscription.workspace_id == workspace_id).with_for_update())
    if sub is None:
        from app.services.saas import plans
        free = plans.free_plan(db)
        sub = Subscription(workspace_id=workspace_id, plan_id=free.id if free else None, status="free", interval="none", provider="internal")
        db.add(sub)
        db.flush()
    return sub


def apply_subscription(db: Session, workspace_id: str, obj: dict, *, source: str) -> Subscription | None:
    """Mirror a Creem subscription object onto the workspace's subscription row."""
    sub_id = ref_id(obj)
    status = str(obj.get("status") or "")
    if not sub_id or status not in CREEM_STATUSES:
        log.warning("ignoring Creem subscription without id/known status (%s)", status)
        return None
    product_id = ref_id(obj.get("product")) or next((i.get("product_id") for i in obj.get("items") or [] if i.get("product_id")), "")
    plan, interval = plan_for_product(db, product_id)
    row = subscription_row(db, workspace_id)
    if row.provider == "creem" and row.creem_subscription_id and row.creem_subscription_id != sub_id and status in ("canceled", "expired"):
        return row  # the end of an OLD subscription must not cancel the newer one
    before = (row.plan_id, row.status)
    if plan is None:
        log.error("Creem product %s is not mapped to any plan (workspace %s); status recorded, plan unchanged", product_id, workspace_id)
    else:
        row.plan_id, row.interval = plan.id, interval
    row.provider, row.status = "creem", status
    row.creem_subscription_id, row.creem_product_id = sub_id, product_id or row.creem_product_id
    row.creem_customer_id = ref_id(obj.get("customer")) or row.creem_customer_id
    row.current_period_start = ts(obj.get("current_period_start_date")) or row.current_period_start
    row.current_period_end = ts(obj.get("current_period_end_date")) or row.current_period_end
    row.canceled_at = ts(obj.get("canceled_at"))
    row.cancel_at_period_end = status == "scheduled_cancel"
    if status == "trialing":
        row.trial_end = row.current_period_end
    row.pending_checkout_id = ""
    row.last_event_at = datetime.now(timezone.utc)
    db.flush()
    if before != (row.plan_id, row.status):
        with tenancy.scope(workspace_id):
            activity.log(db, "billing.subscription_updated", entity="subscription", entity_id=row.id,
                         details={"status": status, "plan_id": row.plan_id, "source": source})
        ai_catalog.invalidate()  # the plan (and so the models) may have changed
    if obj.get("last_transaction"):
        record_payment(db, workspace_id, obj["last_transaction"], subscription_id=row.id,
                       description=f"{plan.name if plan else 'Subscription'} ({interval or row.interval})")
    return row


def record_payment(db: Session, workspace_id: str, tx: dict, *, subscription_id: str | None = None, kind: str = "subscription",
                   description: str = "", order_id: str = "") -> Payment | None:
    """A Creem transaction, once (keyed by its id)."""
    tx_id = ref_id(tx)
    if not tx_id or not isinstance(tx, dict):
        return None
    with tenancy.unscoped():
        row = db.scalar(select(Payment).where(Payment.creem_transaction_id == tx_id))
    amount = int(tx.get("amount_paid") or tx.get("amount") or 0)
    if row is None:
        row = Payment(workspace_id=workspace_id, creem_transaction_id=tx_id, kind=kind, subscription_id=subscription_id)
        db.add(row)
    row.creem_order_id = order_id or ref_id(tx.get("order")) or row.creem_order_id or ""
    row.description = (description or row.description or "")[:300]
    row.amount_cents, row.tax_cents = amount, int(tx.get("tax_amount") or 0)
    row.currency = str(tx.get("currency") or row.currency or "USD")[:3].upper()
    row.status = str(tx.get("status") or "paid")[:20]
    row.period_start, row.period_end = ts(tx.get("period_start")), ts(tx.get("period_end"))
    row.paid_at = ts(tx.get("created_at")) or row.paid_at or datetime.now(timezone.utc)
    db.flush()
    return row


def apply_checkout(db: Session, checkout: dict, *, source: str) -> str | None:
    """A completed checkout: subscription purchase (mirror the subscription) or credit pack (grant the extra allowance once)."""
    metadata = checkout.get("metadata") or {}
    sub_obj = checkout.get("subscription") if isinstance(checkout.get("subscription"), dict) else None
    wid = find_workspace(db, metadata, ref_id(checkout.get("subscription")), ref_id(checkout.get("customer")))
    if wid is None:
        log.error("Creem checkout %s does not belong to any workspace", ref_id(checkout))
        return None
    order = checkout.get("order") if isinstance(checkout.get("order"), dict) else {}
    paid = str(order.get("status") or "").lower() in ("paid", "completed") or str(checkout.get("status")) == "completed"
    if metadata.get("kind") == "credit_pack":
        pack = db.get(CreditPack, metadata.get("pack_id") or "")
        if pack is None or not paid:
            log.error("credit pack checkout %s not applied (pack %s, paid %s)", ref_id(checkout), metadata.get("pack_id"), paid)
            return wid
        from app.services.saas import entitlements
        ent = entitlements.for_workspace(db, wid)
        if usage.grant_credit(db, wid, pack.metric, ent.period_key, pack.amount, source="purchase", reference=ref_id(order) or ref_id(checkout)):
            with tenancy.scope(wid):
                activity.log(db, "billing.credit_pack_purchased", entity="credit_pack", entity_id=pack.id,
                             details={"metric": pack.metric, "amount": pack.amount, "source": source})
        tx = order.get("transaction")
        record_payment(db, wid, tx if isinstance(tx, dict) else {**order, "id": tx or ref_id(order)}, kind="credit_pack",
                       description=pack.name, order_id=ref_id(order))
        return wid
    if sub_obj is not None and paid:
        apply_subscription(db, wid, sub_obj, source=source)
        tx = order.get("transaction")
        if tx:
            record_payment(db, wid, tx if isinstance(tx, dict) else {**order, "id": tx}, order_id=ref_id(order),
                           subscription_id=subscription_row(db, wid).id, description="Subscription")
    return wid
