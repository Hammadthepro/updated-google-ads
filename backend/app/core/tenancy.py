"""Workspace (tenant) isolation, enforced in one place for every ORM query.

Every tenant-owned model inherits `TenantMixin` (a `workspace_id` column). While a workspace is in scope:
  - every ORM SELECT / UPDATE / DELETE on a tenant model gets `workspace_id = <scope>` added (lazy loads and `Session.get` included),
  - every new tenant row is stamped with the workspace in scope.
Requests are scoped by the auth dependency (the signed-in user's workspace); Celery jobs scope themselves per workspace.
Code that must see every tenant (platform admin dashboard, migrations, the auth bridge) runs inside `unscoped()`.

Nothing is scoped by default, so tooling and the test-suite's direct service calls keep working; new rows created outside any scope
belong to the platform workspace (slug "default"), which holds all pre-SaaS data.
"""
from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from typing import Callable, Iterator

from sqlalchemy import event, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

PLATFORM_SLUG = "default"

_scope: contextvars.ContextVar[str | None] = contextvars.ContextVar("tenant_scope", default=None)
_bypass: contextvars.ContextVar[bool] = contextvars.ContextVar("tenant_bypass", default=False)
_platform_ids: dict[str, str] = {}  # engine url -> platform workspace id (stable for the life of a database)


def current() -> str | None:
    """The workspace in scope, or None (unscoped)."""
    return None if _bypass.get() else _scope.get()


@contextmanager
def scope(workspace_id: str) -> Iterator[None]:
    token, btoken = _scope.set(workspace_id), _bypass.set(False)
    try:
        yield
    finally:
        _bypass.reset(btoken)
        _scope.reset(token)


def enter(workspace_id: str) -> None:
    """Scope the rest of the current context (a request). Contexts are per request/task, so nothing leaks to the next one."""
    _scope.set(workspace_id)
    _bypass.set(False)


@contextmanager
def unscoped() -> Iterator[None]:
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def spawn(target: Callable, *args, name: str | None = None) -> threading.Thread:
    """Start a daemon thread that keeps the caller's context (tenant scope, research bindings). Plain threads start empty."""
    ctx = contextvars.copy_context()
    t = threading.Thread(target=lambda: ctx.run(target, *args), daemon=True, name=name)
    t.start()
    return t


def bind(fn: Callable) -> Callable:
    """Wrap a callable for a thread pool so it runs in the caller's context."""
    ctx = contextvars.copy_context()
    return lambda *a, **kw: ctx.run(fn, *a, **kw)


def platform_workspace_id(db: Session) -> str:
    """The platform's own workspace (slug "default"): pre-SaaS data, company integrations and platform administrators.
    Safe to call while the session is flushing: the lookup never autoflushes, and a missing workspace is inserted right away on the
    session's own connection (same transaction), so rows stamped with it can reference it."""
    key = str(db.get_bind().url)
    wid = _platform_ids.get(key)
    if wid:
        return wid
    from app.core.util import new_id
    from app.models import Workspace
    with unscoped(), db.no_autoflush:
        wid = db.scalar(select(Workspace.id).where(Workspace.slug == PLATFORM_SLUG))
        if wid is None:
            from sqlalchemy.dialects.postgresql import insert
            conn = db.connection()
            conn.execute(insert(Workspace.__table__).values(id=new_id(), name="Platform", slug=PLATFORM_SLUG)
                         .on_conflict_do_nothing(index_elements=["slug"]))
            return conn.execute(select(Workspace.id).where(Workspace.slug == PLATFORM_SLUG)).scalar_one()  # cached once committed
    _platform_ids[key] = wid
    return wid


def is_tenant_workspace(workspace_id: str | None) -> bool:
    """True for a customer workspace (anything but the platform's own). The platform id is looked up once when nothing is cached yet
    (right after a restart): without it the platform's own administrators were refused as if they were a customer."""
    if not workspace_id:
        return False
    if not _platform_ids:
        _load_platform_id()
    return workspace_id not in _platform_ids.values()


def _load_platform_id() -> None:
    try:
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            platform_workspace_id(db)
    except Exception:  # noqa: BLE001 - database unreachable: stay on the safe side (treated as a customer workspace)
        pass


def reset_cache() -> None:
    _platform_ids.clear()


def effective(db: Session) -> str:
    """The workspace a write belongs to: the scope, else the platform workspace."""
    return current() or platform_workspace_id(db)


# ------------------------------------------------------------------------------------------------ SQLAlchemy hooks
def install() -> None:
    """Register the session hooks once (idempotent)."""
    from app.models.base import TenantMixin

    if getattr(install, "_done", False):
        return

    @event.listens_for(Session, "do_orm_execute")
    def _filter(state: ORMExecuteState) -> None:
        wid = current()
        if wid is None or not (state.is_select or state.is_update or state.is_delete):
            return
        if state.execution_options.get("tenant_unscoped"):
            return
        state.statement = state.statement.options(
            with_loader_criteria(TenantMixin, lambda cls: cls.workspace_id == wid, include_aliases=True))

    @event.listens_for(Session, "before_flush")
    def _stamp(session: Session, _ctx, _instances) -> None:
        pending = [o for o in session.new if isinstance(o, TenantMixin) and not o.workspace_id]
        if not pending:
            return
        wid = current() or platform_workspace_id(session)
        for obj in pending:
            obj.workspace_id = wid

    install._done = True  # type: ignore[attr-defined]
