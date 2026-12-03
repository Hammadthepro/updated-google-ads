"""Billing (Creem). The webhook is public but signature-verified; everything else is the signed-in workspace's own billing."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models import User
from app.services.saas import billing

router = APIRouter(tags=["billing"])


@router.get("/billing")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.overview(db, user)


@router.get("/billing/history")
def history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"payments": billing.history(db, user)}


class CheckoutIn(BaseModel):
    plan_id: str
    interval: str = "month"


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.checkout(db, user, body.plan_id, body.interval)


class CreditsIn(BaseModel):
    pack_id: str


@router.post("/billing/credits/checkout")
def buy_credits(body: CreditsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.buy_credits(db, user, body.pack_id)


@router.post("/billing/change-plan")
def change_plan(body: CheckoutIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.change_plan(db, user, body.plan_id, body.interval)


@router.post("/billing/cancel")
def cancel(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.cancel(db, user)


@router.post("/billing/resume")
def resume(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.resume(db, user)


@router.post("/billing/portal")
def portal(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.portal(db, user)


@router.post("/billing/refresh")
def refresh(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return billing.refresh(db, user)


@router.post("/billing/webhooks/creem", include_in_schema=False)
async def creem_webhook(request: Request, db: Session = Depends(get_db)):
    """Creem → us. Verified by HMAC signature over the raw body; no session, no origin check."""
    from starlette.concurrency import run_in_threadpool
    raw = await request.body()
    return await run_in_threadpool(billing.handle_webhook, db, raw, request.headers.get("creem-signature"))
