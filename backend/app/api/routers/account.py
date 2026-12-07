"""The signed-in account: profile, workspace, onboarding, usage and AI model choice. Public: the plan catalogue (pricing page)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models import User
from app.services.saas import account, ai_catalog, plans

router = APIRouter(tags=["account"])


@router.get("/public/plans")
def public_plans(db: Session = Depends(get_db)):
    """Public pricing: active public plans with their limits, features and model categories (no provider ids or costs)."""
    return {"plans": plans.public_catalogue(db), "sales_contact": plans.sales_contact()}


class ProfileIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)


@router.patch("/account/profile")
def update_profile(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return account.update_profile(db, user, name=body.name)


class WorkspaceIn(BaseModel):
    name: str = Field(max_length=200)


@router.patch("/account/workspace")
def rename_workspace(body: WorkspaceIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return account.rename_workspace(db, user, body.name)


class OnboardingIn(BaseModel):
    step: str | None = None
    status: str | None = None
    skip: bool = False
    complete: bool = False


@router.post("/account/onboarding")
def onboarding(body: OnboardingIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return account.set_onboarding(db, user, step=body.step, status=body.status, skip=body.skip, complete=body.complete)


@router.get("/account/usage")
def usage(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return account.usage_overview(db, user)


@router.get("/models")
def models(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return ai_catalog.overview(db, user)


class ModelChoice(BaseModel):
    model_id: str


@router.post("/models/select")
def select_model(body: ModelChoice, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return ai_catalog.select_model(db, user, body.model_id)
