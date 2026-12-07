"""Challenger AI removed: retire its configuration rows (no table or column is dropped)

Why: the Challenger AI and the second drafter are gone; the Main AI (OpenRouter only) is the only AI. The application no longer reads
or writes campaign_plans.challenger / challenger_ai_run_id, challenger_resolutions, ai_role_configs.review_policy or
ai_models.is_challenger, so those columns and that table are LEFT IN PLACE with their data (old plans still load).

Only two non-destructive data changes are made:
- ai_role_configs rows with role = 'challenger' are deleted: they hold nothing but a provider choice and an encrypted key that nothing
  can use any more.
- ai_models rows flagged is_challenger are deactivated (is_active = false) instead of becoming ordinary, selectable models.

Revision ID: 0025
Revises: 0024
"""
from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = set(sa.inspect(op.get_bind()).get_table_names())
    if "ai_role_configs" in have:
        op.execute(sa.text("DELETE FROM ai_role_configs WHERE role = 'challenger'"))
    if "ai_models" in have:
        op.execute(sa.text("UPDATE ai_models SET is_active = false WHERE is_challenger = true"))


def downgrade() -> None:
    pass  # the removed rows cannot be restored; deactivated models stay inactive (re-activate them in the admin catalogue if needed)
