"""Performance snapshots are unique per Google Ads account (no data change)

Why: the unique key was (level, entity_external_id, date, source_type) without the account. Keyword criterion IDs are reused by Google
across ad groups and across advertisers, so two ad groups (or two clients) with the same keyword on the same day collided:
`UniqueViolation performance_snapshots_level_entity_external_id_date_source_type…` (FMD Cabinets, 2026-11-24). The key now includes
google_ads_account_id, and keyword / ad snapshots use "adGroupId~criterionId" / "adGroupId~adId" ids (services/monitoring.py).

Existing rows are kept: the new key is a superset of the old one, so no existing row can violate it. Only the constraint changes.

Revision ID: 0022
Revises: 0021
"""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

NEW = "uq_performance_snapshots_account_level_entity_date_source"
OLD_COLS = ["level", "entity_external_id", "date", "source_type"]


def _old_constraint_names(bind) -> list[str]:
    """The old unnamed unique constraint's generated name (PostgreSQL truncates it, so it is looked up, not assumed)."""
    insp = sa.inspect(bind)
    return [u["name"] for u in insp.get_unique_constraints("performance_snapshots")
            if u.get("name") and sorted(u["column_names"]) == sorted(OLD_COLS)]


def upgrade() -> None:
    bind = op.get_bind()
    for name in _old_constraint_names(bind):
        op.drop_constraint(name, "performance_snapshots", type_="unique")
    op.create_unique_constraint(NEW, "performance_snapshots", ["google_ads_account_id", *OLD_COLS])


def downgrade() -> None:
    # Recreating the narrower key fails if two accounts now hold the same keyword on the same day; that is reported, not hidden.
    op.drop_constraint(NEW, "performance_snapshots", type_="unique")
    op.create_unique_constraint("uq_performance_snapshots_level_entity_date_source", "performance_snapshots", OLD_COLS)
