"""Optional light model for the Main AI (simple tasks run on a cheaper model)

Additive only: two new columns on ai_role_configs with safe defaults, so every existing row keeps working unchanged
(no light model = the main model does everything).

Revision ID: 0027
Revises: 0026
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("ai_role_configs")}


def upgrade() -> None:
    have = _columns()
    if "light_model" not in have:
        op.add_column("ai_role_configs", sa.Column("light_model", sa.String(200), nullable=False, server_default=""))
    if "light_model_meta" not in have:
        op.add_column("ai_role_configs", sa.Column("light_model_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                                                    server_default=sa.text("'{}'::jsonb")))


def downgrade() -> None:
    have = _columns()
    for col in ("light_model_meta", "light_model"):
        if col in have:
            op.drop_column("ai_role_configs", col)
