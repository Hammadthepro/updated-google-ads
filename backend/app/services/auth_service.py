"""Role-based permissions and user management (enforced on the backend for every protected route).

Sign-in, sessions, email verification and password reset are Better Auth's (the /auth service); requests are authenticated by
app.services.auth_bridge. Roles:
  SUPER_ADMIN       platform operator (the company). Only in the platform workspace. Admin dashboard, company integrations, AI catalogue.
  ADMIN             a workspace's owner/administrator: its users, clients, Google connections, billing and model choice.
  CAMPAIGN_MANAGER  builds and runs campaigns for assigned clients.
  ANALYST           read-only reporting and research.
Every query is additionally confined to the user's workspace (app.core.tenancy), so "all clients" means all clients of that workspace.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotFound
from app.models import Role, User, UserClientAssignment
from app.services import activity, auth_bridge

# permission -> roles
PERMISSIONS: dict[str, set[str]] = {
    "users.manage": {Role.SUPER_ADMIN, Role.ADMIN},
    "integrations.manage": {Role.SUPER_ADMIN},
    "settings.manage": {Role.SUPER_ADMIN},
    "settings.view": {Role.SUPER_ADMIN, Role.ADMIN},
    "killswitch.global": {Role.SUPER_ADMIN},
    "killswitch.client": {Role.SUPER_ADMIN, Role.ADMIN},
    "clients.create": {Role.SUPER_ADMIN, Role.ADMIN},
    "clients.edit": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    "clients.view": set(Role.ALL),
    "audits.run": set(Role.ALL),
    "tasks.run": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    "plans.create": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    "approvals.submit": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    "approvals.decide": {Role.SUPER_ADMIN, Role.ADMIN},
    "approvals.decide_privileged": {Role.SUPER_ADMIN},
    "execution.run": {Role.SUPER_ADMIN, Role.ADMIN},
    "real_writes.authorize": {Role.SUPER_ADMIN},
    "experiments.pick_winner": {Role.SUPER_ADMIN, Role.ADMIN},
    "playbook.manage": {Role.SUPER_ADMIN, Role.ADMIN},
    "reports.view": set(Role.ALL),
    "monitor.run": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    "activity.view_all": {Role.SUPER_ADMIN},
    "activity.view_clients": {Role.SUPER_ADMIN, Role.ADMIN},
    "activity.view_own": {Role.SUPER_ADMIN, Role.ADMIN, Role.CAMPAIGN_MANAGER},
    # SaaS (workspace level)
    "google.connect": {Role.SUPER_ADMIN, Role.ADMIN},
    "billing.view": {Role.SUPER_ADMIN, Role.ADMIN},
    "billing.manage": {Role.SUPER_ADMIN, Role.ADMIN},
    "models.select": {Role.SUPER_ADMIN, Role.ADMIN},
    "usage.view": set(Role.ALL),
    # platform administration (company staff only)
    "platform.admin": {Role.SUPER_ADMIN},
}
ANALYST_AUDITS = {"WEBSITE", "GBP", "COMPETITOR", "KEYWORD"}


def has_permission(user: User, permission: str) -> bool:
    return user.is_active and user.role in PERMISSIONS.get(permission, set())


def require(user: User, permission: str) -> None:
    if not has_permission(user, permission):
        raise Forbidden(f"Your role ({user.role}) does not allow '{permission}'")


def accessible_client_ids(db: Session, user: User) -> set[str] | None:
    """None = all clients of the user's workspace (Super Admin / Admin). Otherwise the assigned set."""
    if user.role in (Role.SUPER_ADMIN, Role.ADMIN):
        return None
    return set(db.scalars(select(UserClientAssignment.client_id).where(UserClientAssignment.user_id == user.id)))


def require_client_access(db: Session, user: User, client_id: str | None) -> None:
    if client_id is None:
        return
    ids = accessible_client_ids(db, user)
    if ids is not None and client_id not in ids:
        raise Forbidden("You are not assigned to this client")


# ---------------------------------------------------------------- users
def serialize_user(u: User, db: Session | None = None) -> dict:
    data = {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active, "email_verified": u.email_verified,
            "image": u.image, "workspace_id": u.workspace_id,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "permissions": sorted(p for p, roles in PERMISSIONS.items() if u.role in roles)}
    if db is not None:
        data["client_ids"] = list(db.scalars(select(UserClientAssignment.client_id).where(UserClientAssignment.user_id == u.id)))
    return data


def create_user(db: Session, actor: User, email: str, name: str, role: str, client_ids: list[str]) -> User:
    require(actor, "users.manage")
    if role not in Role.ALL:
        raise Forbidden("Unknown role")
    if role == Role.SUPER_ADMIN and actor.role != Role.SUPER_ADMIN:
        raise Forbidden("Only a Super Admin can create Super Admins")
    if db.scalar(select(User.id).where(User.email == email.lower())):
        raise Forbidden("A user with this email already exists")
    u = User(email=email.lower(), name=name, role=role, created_by_id=actor.id)
    db.add(u)
    db.flush()
    for cid in client_ids:
        db.add(UserClientAssignment(user_id=u.id, client_id=cid))
    activity.log(db, "user.created", actor=actor, entity="user", entity_id=u.id, details={"email": u.email, "role": role})
    return u


def update_user(db: Session, actor: User, user_id: str, *, role: str | None = None, name: str | None = None,
                is_active: bool | None = None, client_ids: list[str] | None = None) -> User:
    require(actor, "users.manage")
    u = db.get(User, user_id)
    if not u:
        raise NotFound("User not found")
    if (u.role == Role.SUPER_ADMIN or role == Role.SUPER_ADMIN) and actor.role != Role.SUPER_ADMIN:
        raise Forbidden("Only a Super Admin can change Super Admin accounts")
    if u.id == actor.id and is_active is False:
        raise Forbidden("You cannot deactivate yourself")
    before = serialize_user(u)
    if role:
        u.role = role
    if name is not None:
        u.name = name
    if is_active is not None:
        u.is_active = is_active
        if not is_active:
            auth_bridge.revoke_user_sessions(db, u.id)
    if client_ids is not None:
        for a in db.scalars(select(UserClientAssignment).where(UserClientAssignment.user_id == u.id)):
            db.delete(a)
        db.flush()
        for cid in client_ids:
            db.add(UserClientAssignment(user_id=u.id, client_id=cid))
    activity.log(db, "user.updated", actor=actor, entity="user", entity_id=u.id,
                 details={"before": {k: before[k] for k in ("role", "is_active")}, "after": {"role": u.role, "is_active": u.is_active}})
    return u
