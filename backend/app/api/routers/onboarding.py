"""Website-first onboarding: start from a URL, review and edit the researched fields, confirm to create the client profile."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, require
from app.db.session import get_db
from app.models import OnboardingSession, User
from app.services import audit_report, auth_service, onboarding

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class StartIn(BaseModel):
    website: str


class EditIn(BaseModel):
    fields: dict


class ConfirmIn(BaseModel):
    fields: dict | None = None        # last edits sent together with the confirmation
    targeting_mode: str | None = None
    radius_miles: float | None = None
    monthly_budget: float | str | None = None
    weekly_conversion_target: float | str | None = None
    notes: str | None = None


@router.post("")
def start(body: StartIn, sync: bool = False, user: User = Depends(require("clients.create")), db: Session = Depends(get_db)):
    s = onboarding.start(db, user, body.website)
    onboarding.launch(db, s, sync=sync)
    return onboarding.serialize(db.get(OnboardingSession, s.id))


@router.get("")
def list_mine(user: User = Depends(require("clients.create")), db: Session = Depends(get_db)):
    q = select(OnboardingSession).where(OnboardingSession.created_by_id == user.id).order_by(OnboardingSession.created_at.desc()).limit(20)
    return [{k: v for k, v in onboarding.serialize(s).items() if k in ("id", "website_url", "status", "client_id", "created_at", "summary")}
            for s in db.scalars(q)]


@router.get("/{session_id}")
def read(session_id: str, user: User = Depends(require("clients.create")), db: Session = Depends(get_db)):
    return onboarding.serialize(onboarding.get(db, user, session_id))


@router.put("/{session_id}/fields")
def edit(session_id: str, body: EditIn, user: User = Depends(require("clients.create")), db: Session = Depends(get_db)):
    s = onboarding.edit(db, user, session_id, body.fields)
    db.commit()
    return onboarding.serialize(s)


@router.post("/{session_id}/confirm")
def confirm(session_id: str, body: ConfirmIn, audit: str = "background", user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.fields:
        onboarding.edit(db, user, session_id, body.fields)
    extra = body.model_dump(exclude={"fields"}, exclude_none=True)
    client, biz = onboarding.confirm(db, user, session_id, extra)
    db.commit()
    report = None
    if audit != "none" and auth_service.has_permission(user, "audits.run"):
        report = audit_report.launch(db, biz, client, user.id, sync=(audit == "sync"))
    return {"client_id": client.id, "client_code": client.client_code, "business_id": biz.id,
            "audit_report_id": report.id if report else None, "onboarding": onboarding.serialize(onboarding.get(db, user, session_id))}
