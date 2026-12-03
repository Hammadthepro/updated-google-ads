from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, require
from app.core.config import get_settings
from app.db.session import get_db
from app.models import User
from app.services import auth_service
from app.services.saas import google_connect

router = APIRouter(tags=["auth & users"])


@router.get("/auth/config")
def auth_config():
    """Public: which sign-in methods the auth service offers (sign-in itself is Better Auth's, under /api/auth/*)."""
    s = get_settings()
    return {"email_password": True, "google": google_connect.sign_in_enabled(), "app_env": s.APP_ENV,
            "signup_domains": s.allowed_login_domains}


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services.saas import account
    return account.me(db, user)


@router.get("/users")
def list_users(user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    return [auth_service.serialize_user(u, db) for u in db.scalars(select(User).order_by(User.email))]


class UserIn(BaseModel):
    email: EmailStr
    name: str = ""
    role: str
    client_ids: list[str] = []


@router.post("/users")
def create_user(body: UserIn, user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    u = auth_service.create_user(db, user, body.email, body.name, body.role, body.client_ids)
    db.commit()
    return auth_service.serialize_user(u, db)


class UserPatch(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    client_ids: list[str] | None = None


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserPatch, user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    u = auth_service.update_user(db, user, user_id, **body.model_dump(exclude_none=True))
    db.commit()
    return auth_service.serialize_user(u, db)
