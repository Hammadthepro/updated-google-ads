"""Budgets record their currency (money follows the linked Google Ads account's currency)

Additive only: `budget_currency` on clients and businesses, default USD, so every existing budget keeps its meaning (all budgets
so far were entered as USD).

Revision ID: 0028
Revises: 0027
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

TABLES = ("clients", "businesses")


def _has(table: str) -> bool:
    return "budget_currency" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for t in TABLES:
        if not _has(t):
            op.add_column(t, sa.Column("budget_currency", sa.String(3), nullable=False, server_default="USD"))


def downgrade() -> None:
    for t in TABLES:
        if _has(t):
            op.drop_column(t, "budget_currency")
