"""Website-first onboarding sessions and per-field provenance on the business profile (additive)

Why: a client can be onboarded from its website URL alone. The research result is kept as an onboarding session (every field with its
value, source, verification status and retrieval time) that the team reviews, edits and confirms; the confirmed profile keeps that
provenance per field (businesses.field_provenance), so later audits, research, campaigns and monitoring know what was verified and how.
Nothing existing is changed: the new column defaults to an empty object and the new table is independent.

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("businesses", sa.Column("field_provenance", JSON, nullable=False, server_default="{}"))
    op.create_table(
        "onboarding_sessions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("website_url", sa.String(500), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="RESEARCHING"),
        sa.Column("fields", JSON, nullable=False, server_default="{}"),
        sa.Column("research", JSON, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by_id", sa.String(32), nullable=True, index=True),
        sa.Column("client_id", sa.String(32), nullable=True, index=True),
        sa.Column("business_id", sa.String(32), nullable=True),
        sa.Column("confirmed_by_id", sa.String(32), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("onboarding_sessions")
    op.drop_column("businesses", "field_provenance")
