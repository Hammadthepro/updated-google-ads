"""First sign-in of a new account: create its workspace (tenant) and start it on the free plan.

Better Auth creates the `users` row at sign-up (no workspace yet). The first authenticated API request calls `ensure_workspace`,
which locks the user row, so two parallel first requests create exactly one workspace. BOOTSTRAP_ADMIN_EMAIL's first sign-in
becomes the platform Super Admin (in the platform workspace) while no Super Admin exists.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tenancy
from app.core.config import get_settings
from app.core.errors import Forbidden
from app.core.util import new_id
from app.models import Role, Subscription, User, Workspace
from app.services import activity
from app.services.saas import plans


def _allowed(email: str) -> bool:
    domains = get_settings().allowed_login_domains
    return not domains or email.rsplit("@", 1)[-1].lower() in domains


def _workspace_name(user: User) -> str:
    base = (user.name or user.email.split("@")[0]).strip() or "My"
    return f"{base[:100]}'s workspace"


def start_subscription(db: Session, ws: Workspace) -> Subscription | None:
    """The free plan for a new workspace (when configured). Paid plans only ever start from a verified Creem payment."""
    plan = plans.free_plan(db)
    if plan is None:
        return None
    sub = Subscription(workspace_id=ws.id, plan_id=plan.id, status="free", interval="none", provider="internal",
                       current_period_start=datetime.now(timezone.utc))
    db.add(sub)
    return sub


def ensure_workspace(db: Session, user: User) -> str:
    """The user's workspace id, creating the workspace on first use."""
    if user.workspace_id:
        return user.workspace_id
    with tenancy.unscoped():
        locked = db.scalar(select(User).where(User.id == user.id).with_for_update())
        if locked.workspace_id:  # a parallel request won the race
            user.workspace_id = locked.workspace_id
            return locked.workspace_id
        if not _allowed(locked.email):
            raise Forbidden("Sign-up is limited to approved email domains")
        s = get_settings()
        bootstrap = bool(s.BOOTSTRAP_ADMIN_EMAIL) and locked.email.lower() == s.BOOTSTRAP_ADMIN_EMAIL and \
            not db.scalar(select(User.id).where(User.role == Role.SUPER_ADMIN, User.is_active.is_(True)))
        if bootstrap:
            locked.workspace_id, locked.role, locked.is_bootstrap_admin = tenancy.platform_workspace_id(db), Role.SUPER_ADMIN, True
            activity.log(db, "user.bootstrap_super_admin", actor=locked, entity="user", entity_id=locked.id)
        else:
            ws = Workspace(name=_workspace_name(locked), slug=f"ws-{new_id()[:16]}", owner_user_id=locked.id, onboarding={})
            db.add(ws)
            db.flush()
            locked.workspace_id, locked.role = ws.id, Role.ADMIN
            start_subscription(db, ws)
            with tenancy.scope(ws.id):
                activity.log(db, "workspace.created", actor=locked, entity="workspace", entity_id=ws.id, details={"name": ws.name})
        db.commit()
    user.workspace_id, user.role = locked.workspace_id, locked.role
    return user.workspace_id
