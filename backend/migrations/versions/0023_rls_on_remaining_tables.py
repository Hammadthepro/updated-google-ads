"""Row Level Security on the tables later migrations created without it (security only; no data or column change).

Migration 0002 enabled RLS on every table and revoked the Supabase Data API roles' grants; each later migration was meant to do
the same for the tables it added. Six tables were left out: ai_role_configs (encrypted AI provider keys), ai_token_ledger,
challenger_resolutions, measurement_audits, onboarding_sessions and retired_tracking_overrides. On Supabase a table without RLS can
be read through the PostgREST Data API when the anon / authenticated roles hold grants on it.

The backend connects as the table owner, which bypasses RLS, so the application is unaffected. On plain PostgreSQL the Supabase
roles do not exist and only ENABLE ROW LEVEL SECURITY runs (harmless). Tables that do not exist are skipped, and enabling RLS twice
is a no-op, so the migration is safe on any database at revision 0022.

Revision ID: 0023
Revises: 0022
"""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

TABLES = ("ai_role_configs", "ai_token_ledger", "challenger_resolutions", "measurement_audits", "onboarding_sessions",
          "retired_tracking_overrides")


def _existing() -> list[str]:
    have = set(sa.inspect(op.get_bind()).get_table_names())
    return [t for t in TABLES if t in have]


def upgrade() -> None:
    for name in _existing():
        op.execute(sa.text(f'ALTER TABLE "{name}" ENABLE ROW LEVEL SECURITY'))
    # The same revoke as 0002, for every table and sequence in public (idempotent; only where the Supabase roles exist).
    op.execute(sa.text("""
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', r);
    END IF;
  END LOOP;
END $$;"""))


def downgrade() -> None:
    for name in _existing():
        op.execute(sa.text(f'ALTER TABLE "{name}" DISABLE ROW LEVEL SECURITY'))
