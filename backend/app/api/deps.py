from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core import tenancy
from app.core.errors import Forbidden
from app.db.session import get_db
from app.models import User
from app.services import auth_bridge, auth_service
from app.services.saas import entitlements, provisioning


def _authenticate(request: Request, db: Session) -> tuple[User, object, str]:
    auth_bridge.check_origin(request.method, request.headers)
    user, sess = auth_bridge.resolve(db, auth_bridge.session_cookie(request.cookies))
    return user, sess, provisioning.ensure_workspace(db, user)


async def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The signed-in user (Better Auth session). The request is scoped to the user's workspace from here on.

    async on purpose: the database work runs in a worker thread, but the tenant scope must be set in the REQUEST's context so the
    endpoint (and every sync dependency after this one) inherits it; a value set inside a worker thread would be lost."""
    user, sess, workspace_id = await run_in_threadpool(_authenticate, request, db)
    tenancy.enter(workspace_id)
    request.state.user = user
    request.state.session = sess
    request.state.workspace_id = workspace_id
    return user


def require(permission: str):
    def dep(user: User = Depends(current_user)) -> User:
        auth_service.require(user, permission)
        return user
    return dep


def require_feature(feature: str):
    """Plan gate for a whole route (checked on the backend; the frontend only hides what this refuses)."""
    def dep(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        entitlements.require_feature(db, feature)
        return user
    return dep


platform_admin = require("platform.admin")


def platform_require(permission: str):
    """Company-level configuration (platform integrations, AI provider keys, operating mode): staff of the platform workspace only.
    Customer workspaces get 403 even with the same role name, so company credentials and settings never reach a tenant."""
    def dep(user: User = Depends(current_user)) -> User:
        if tenancy.is_tenant_workspace(tenancy.current()):
            raise Forbidden("This page is for platform administrators")
        auth_service.require(user, permission)
        return user
    return dep
