"""Per-account monitoring status and an optional GA4 property association on Google Ads accounts (additive)

Why: every discovered advertiser account is a monitoring entity on its own (an internal client link is optional). Each account keeps the
outcome of its last read-only sync (status, error, attempt time) and whether it takes part in automatic monitoring; a failure in one
account never hides the others. An account can also carry a GA4 property association (id, name, how it was established, who confirmed
it); GA4 stays optional for Google Ads monitoring. Existing rows get NEVER / enabled / no GA4 property; nothing else changes.

Revision ID: 0019
Revises: 0018
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

COLS = [
    sa.Column("sync_status", sa.String(16), nullable=False, server_default="NEVER"),
    sa.Column("sync_error", sa.Text, nullable=False, server_default=""),
    sa.Column("sync_attempted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("monitoring_enabled", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("ga4_property_id", sa.String(32), nullable=False, server_default=""),
    sa.Column("ga4_property_name", sa.String(200), nullable=False, server_default=""),
    sa.Column("ga4_association", sa.String(24), nullable=False, server_default=""),
    sa.Column("ga4_confirmed_by_id", sa.String(32), nullable=True),
]


def upgrade() -> None:
    for c in COLS:
        op.add_column("google_ads_accounts", c)


def downgrade() -> None:
    for c in reversed(COLS):
        op.drop_column("google_ads_accounts", c.name)
