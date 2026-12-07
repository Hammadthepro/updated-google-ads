"""Business plan: 40 campaign builds and 3,500 AI runs per month (was 60 and 5,000)

Plans are edited by administrators, so only a Business plan that still carries the old starting values is changed: its campaigns and
ai_runs limits and the "60 campaign builds per month" highlight. A plan an administrator already changed is left exactly as it is.

Revision ID: 0026
Revises: 0025
"""
import json

from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

OLD = {"campaigns": 60, "ai_runs": 5000, "highlight": "60 campaign builds per month"}
NEW = {"campaigns": 40, "ai_runs": 3500, "highlight": "40 campaign builds per month"}


def _swap(src: dict, dst: dict) -> None:
    bind = op.get_bind()
    if "plans" not in set(sa.inspect(bind).get_table_names()):
        return
    row = bind.execute(sa.text("SELECT id, limits, highlights FROM plans WHERE code = 'business'")).first()
    if row is None:
        return
    limits = dict(row.limits or {})
    if limits.get("campaigns") != src["campaigns"] or limits.get("ai_runs") != src["ai_runs"]:
        return  # an administrator changed this plan: keep their values
    limits.update(campaigns=dst["campaigns"], ai_runs=dst["ai_runs"])
    highlights = [dst["highlight"] if h == src["highlight"] else h for h in (row.highlights or [])]
    bind.execute(sa.text("UPDATE plans SET limits = CAST(:l AS JSONB), highlights = CAST(:h AS JSONB) WHERE id = :id"),
                 {"l": json.dumps(limits), "h": json.dumps(highlights), "id": row.id})


def upgrade() -> None:
    _swap(OLD, NEW)


def downgrade() -> None:
    _swap(NEW, OLD)
