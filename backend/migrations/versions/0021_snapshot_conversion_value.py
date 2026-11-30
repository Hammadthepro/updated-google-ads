"""Conversion value on performance snapshots (additive)

Why: monitoring reports conversion value next to conversions (metrics.conversions_value). NULL means Google Ads did not report it for
that row (older snapshots, or an account without values); it is never filled with zero. Nothing existing changes.

Revision ID: 0021
Revises: 0020
"""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("performance_snapshots", sa.Column("conversion_value", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("performance_snapshots", "conversion_value")
