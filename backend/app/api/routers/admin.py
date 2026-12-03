"""Platform admin dashboard API (Super Admins of the platform workspace only)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import platform_require
from app.db.session import get_db
from app.models import User
from app.services.saas import admin as svc
from app.services.saas import ai_catalog_admin as ai

router = APIRouter(prefix="/admin", tags=["platform admin"])
Admin = Depends(platform_require("platform.admin"))


@router.get("/overview")
def overview(user: User = Admin, db: Session = Depends(get_db)):
    return svc.overview(db)


@router.get("/config")
def config(user: User = Admin):
    return svc.system_config()


@router.get("/reports/usage")
def usage_report(period: str = "", user: User = Admin, db: Session = Depends(get_db)):
    return svc.usage_report(db, period)


@router.get("/reports/revenue")
def revenue_report(months: int = 12, user: User = Admin, db: Session = Depends(get_db)):
    return svc.revenue_report(db, months)


# ---------------------------------------------------------------- workspaces & users
@router.get("/workspaces")
def workspaces(q: str = "", limit: int = 100, user: User = Admin, db: Session = Depends(get_db)):
    return {"workspaces": svc.workspaces(db, q, limit)}


@router.get("/workspaces/{workspace_id}")
def workspace(workspace_id: str, user: User = Admin, db: Session = Depends(get_db)):
    return svc.workspace_detail(db, workspace_id)


class StatusIn(BaseModel):
    suspended: bool
    reason: str = Field(default="", max_length=300)


@router.post("/workspaces/{workspace_id}/status")
def workspace_status(workspace_id: str, body: StatusIn, user: User = Admin, db: Session = Depends(get_db)):
    return svc.set_workspace_status(db, user, workspace_id, body.suspended, body.reason)


class FeaturesIn(BaseModel):
    overrides: dict[str, bool | None]


@router.put("/workspaces/{workspace_id}/features")
def workspace_features(workspace_id: str, body: FeaturesIn, user: User = Admin, db: Session = Depends(get_db)):
    return svc.set_feature_overrides(db, user, workspace_id, body.overrides)


class GrantPlanIn(BaseModel):
    plan_id: str


@router.post("/workspaces/{workspace_id}/plan")
def workspace_plan(workspace_id: str, body: GrantPlanIn, user: User = Admin, db: Session = Depends(get_db)):
    return svc.grant_plan(db, user, workspace_id, body.plan_id)


class CreditsIn(BaseModel):
    metric: str
    amount: int = Field(gt=0)
    note: str = Field(default="", max_length=300)


@router.post("/workspaces/{workspace_id}/credits")
def workspace_credits(workspace_id: str, body: CreditsIn, user: User = Admin, db: Session = Depends(get_db)):
    return svc.grant_credits(db, user, workspace_id, body.metric, body.amount, body.note)


@router.get("/users")
def users(q: str = "", limit: int = 100, user: User = Admin, db: Session = Depends(get_db)):
    return {"users": svc.users(db, q, limit)}


class UserStatusIn(BaseModel):
    active: bool
    reason: str = Field(default="", max_length=300)


@router.post("/users/{user_id}/status")
def user_status(user_id: str, body: UserStatusIn, user: User = Admin, db: Session = Depends(get_db)):
    return svc.set_user_status(db, user, user_id, body.active, body.reason)


# ---------------------------------------------------------------- plans, credit packs, billing records
@router.get("/plans")
def plans(user: User = Admin, db: Session = Depends(get_db)):
    return {"plans": svc.plan_list(db)}


@router.post("/plans")
def create_plan(body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return svc.save_plan(db, user, body)


@router.patch("/plans/{plan_id}")
def update_plan(plan_id: str, body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return svc.save_plan(db, user, body, plan_id)


@router.get("/credit-packs")
def credit_packs(user: User = Admin, db: Session = Depends(get_db)):
    return {"credit_packs": svc.credit_packs(db)}


@router.post("/credit-packs")
def create_credit_pack(body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return {"credit_packs": svc.save_credit_pack(db, user, body)}


@router.patch("/credit-packs/{pack_id}")
def update_credit_pack(pack_id: str, body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return {"credit_packs": svc.save_credit_pack(db, user, body, pack_id)}


@router.get("/subscriptions")
def subscriptions(status: str = "", user: User = Admin, db: Session = Depends(get_db)):
    return {"subscriptions": svc.subscriptions(db, status)}


@router.get("/payments")
def payments(user: User = Admin, db: Session = Depends(get_db)):
    return {"payments": svc.payments(db)}


@router.get("/billing-events")
def billing_events(status: str = "", user: User = Admin, db: Session = Depends(get_db)):
    return {"events": svc.billing_events(db, status)}


@router.get("/audit-log")
def audit_log(workspace_id: str = "", action: str = "", user: User = Admin, db: Session = Depends(get_db)):
    return {"entries": svc.audit_log(db, workspace_id, action)}


# ---------------------------------------------------------------- AI catalogue
@router.get("/ai")
def ai_catalogue(user: User = Admin, db: Session = Depends(get_db)):
    return ai.catalogue(db)


class ProviderIn(BaseModel):
    api_key: str = ""          # write-only; blank keeps the stored key
    enabled: bool | None = None
    label: str | None = None


@router.put("/ai/providers/{provider}")
def save_provider(provider: str, body: ProviderIn, user: User = Admin, db: Session = Depends(get_db)):
    return ai.save_provider(db, user, provider, api_key=body.api_key, enabled=body.enabled, label=body.label)


@router.post("/ai/providers/{provider_id}/test")
def test_provider(provider_id: str, user: User = Admin, db: Session = Depends(get_db)):
    return ai.test_provider(db, user, provider_id)


@router.post("/ai/providers/{provider_id}/discover")
def discover_models(provider_id: str, user: User = Admin, db: Session = Depends(get_db)):
    return ai.discover_models(db, user, provider_id)


@router.post("/ai/models")
def create_model(body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return ai.save_model(db, user, body)


@router.patch("/ai/models/{model_id}")
def update_model(model_id: str, body: dict, user: User = Admin, db: Session = Depends(get_db)):
    return ai.save_model(db, user, body, model_id)


@router.delete("/ai/models/{model_id}")
def delete_model(model_id: str, user: User = Admin, db: Session = Depends(get_db)):
    ai.delete_model(db, user, model_id)
    return {"deleted": model_id}
