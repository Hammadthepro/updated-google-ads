"""Usage metering: per workspace, metric, period and model. Every increment is ONE conditional INSERT ... ON CONFLICT DO UPDATE ...
WHERE used + n <= limit, so concurrent requests can never overshoot an allowance (the losing request gets nothing back and is refused).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.util import new_id
from app.models import UsageCounter, UsageCredit

ALL_MODELS = ""


def period_key(period: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{now.year}" if period == "year" else f"{now.year}-{now.month:02d}"


def period_bounds(period: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(timezone.utc)
    if period == "year":
        return datetime(now.year, 1, 1, tzinfo=timezone.utc), datetime(now.year + 1, 1, 1, tzinfo=timezone.utc)
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=timezone.utc)
    return start, end


def used(db: Session, workspace_id: str, metric: str, period: str, model_id: str = ALL_MODELS) -> int:
    return int(db.scalar(select(UsageCounter.used).where(
        UsageCounter.workspace_id == workspace_id, UsageCounter.metric == metric, UsageCounter.period_key == period,
        UsageCounter.model_id == model_id)) or 0)


def used_by_model(db: Session, workspace_id: str, metric: str, period: str) -> dict[str, int]:
    rows = db.execute(select(UsageCounter.model_id, UsageCounter.used).where(
        UsageCounter.workspace_id == workspace_id, UsageCounter.metric == metric, UsageCounter.period_key == period,
        UsageCounter.model_id != ALL_MODELS))
    return {m: int(u) for m, u in rows}


def credits(db: Session, workspace_id: str, metric: str, period: str) -> int:
    """Extra allowance bought (credit packs) or granted for this period."""
    return int(db.scalar(select(func.coalesce(func.sum(UsageCredit.amount), 0)).where(
        UsageCredit.workspace_id == workspace_id, UsageCredit.metric == metric, UsageCredit.period_key == period)) or 0)


def try_consume(db: Session, workspace_id: str, metric: str, period: str, amount: int, limit: int | None,
                model_id: str = ALL_MODELS, cost_usd: float = 0.0) -> bool:
    """Add `amount` unless that would pass `limit` (None = unlimited). True when taken. Runs in the caller's transaction."""
    if amount <= 0:
        return True
    if limit is not None and amount > limit:
        return False
    ins = insert(UsageCounter).values(id=new_id(), workspace_id=workspace_id, metric=metric, period_key=period, model_id=model_id,
                                      used=amount, cost_usd=cost_usd, created_at=func.now(), updated_at=func.now())
    stmt = ins.on_conflict_do_update(
        constraint="uq_usage_counter",
        set_={"used": UsageCounter.used + amount, "cost_usd": UsageCounter.cost_usd + cost_usd, "updated_at": func.now()},
        where=(UsageCounter.used + amount <= limit) if limit is not None else None,
    ).returning(UsageCounter.used)
    return db.execute(stmt.execution_options(tenant_unscoped=True)).first() is not None


def release(db: Session, workspace_id: str, metric: str, period: str, amount: int, model_id: str = ALL_MODELS) -> None:
    """Give back a reservation that was not used (never below zero)."""
    row = db.scalar(select(UsageCounter).where(UsageCounter.workspace_id == workspace_id, UsageCounter.metric == metric,
                                               UsageCounter.period_key == period, UsageCounter.model_id == model_id).with_for_update())
    if row is not None:
        row.used = max(0, row.used - amount)


def record(db: Session, workspace_id: str, metric: str, period: str, amount: int, model_id: str = ALL_MODELS,
           cost_usd: float = 0.0) -> None:
    """Add usage that already happened (e.g. the actual tokens of a finished AI call): never refused."""
    try_consume(db, workspace_id, metric, period, amount, None, model_id, cost_usd)


def grant_credit(db: Session, workspace_id: str, metric: str, period: str, amount: int, *, source: str, reference: str) -> bool:
    """Add extra allowance once per reference (a Creem order id or an admin grant id). False when already applied."""
    if db.scalar(select(UsageCredit.id).where(UsageCredit.reference == reference)):
        return False
    db.add(UsageCredit(workspace_id=workspace_id, metric=metric, period_key=period, amount=amount, source=source, reference=reference))
    db.flush()
    return True
