"""Weekly reporting preferences per client, one scheduled report per client and week, and recorded decisions on recommendations (additive)

Why: each client chooses its reporting day and timezone, weekly conversion goal, monthly budget cap and target cost per conversion, and
whether the report is emailed (only when SMTP is configured). A scheduled weekly report carries a schedule key (client + reporting week)
with a unique index, so restarts, retries or a second worker never create a duplicate; existing and manually generated reports keep a
NULL key and are untouched. A team decision on a recommendation (reject / defer, with who, when, why and until when) is stored so the
same unresolved issue is not proposed again every week.

Revision ID: 0018
Revises: 0017
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("report_weekday", sa.Integer, nullable=False, server_default="0"))
    op.add_column("clients", sa.Column("report_timezone", sa.String(64), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("target_cost_per_conversion", sa.Float, nullable=True))
    op.add_column("clients", sa.Column("email_weekly_report", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("weekly_reports", sa.Column("schedule_key", sa.String(80), nullable=True))
    op.create_index("ix_weekly_reports_schedule_key", "weekly_reports", ["schedule_key"], unique=True)
    op.add_column("recommendations", sa.Column("decided_by_id", sa.String(32), nullable=True))
    op.add_column("recommendations", sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("recommendations", sa.Column("decision_reason", sa.Text, nullable=False, server_default=""))
    op.add_column("recommendations", sa.Column("defer_until", sa.Date, nullable=True))


def downgrade() -> None:
    for c in ("defer_until", "decision_reason", "decided_at", "decided_by_id"):
        op.drop_column("recommendations", c)
    op.drop_index("ix_weekly_reports_schedule_key", table_name="weekly_reports")
    op.drop_column("weekly_reports", "schedule_key")
    for c in ("email_weekly_report", "target_cost_per_conversion", "report_timezone", "report_weekday"):
        op.drop_column("clients", c)
