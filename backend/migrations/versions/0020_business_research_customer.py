"""The Google Ads advertiser account Keyword Planner research runs under for a business (additive)

Why: research no longer needs one manually entered "research customer ID" per workspace. The advertiser is resolved per request from the
client's linked account; when a client has several, the team's choice is saved here so later research uses it automatically. "" means
resolve automatically. Nothing existing changes, and the deployment link (google_ads_accounts.client_id) is untouched.

Revision ID: 0020
Revises: 0019
"""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("businesses", sa.Column("research_customer_id", sa.String(20), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("businesses", "research_customer_id")
