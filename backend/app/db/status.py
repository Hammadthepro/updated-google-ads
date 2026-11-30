"""Read-only database status: which database the app is configured for (password masked), whether it answers, the migration
revision it is at against the code's head, pending migrations, and row-level-security coverage. Never changes anything."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text

BACKEND_ROOT = Path(__file__).resolve().parents[2]


# Objects the migrations deliberately keep but the application no longer maps (migration 0010 kept the old tracking overrides and
# check lists as an audit record of past admin decisions). Autogenerate must never propose dropping them: that would delete the record.
RETAINED_TABLES = {"retired_tracking_overrides"}
RETAINED_COLUMNS = {("measurement_audits", "legacy_checks"), ("measurement_audits", "legacy_fix_list")}


def include_object(obj, name, type_, reflected, compare_to):
    """Alembic autogenerate filter (used by migrations/env.py and the schema test)."""
    if type_ == "table" and name in RETAINED_TABLES:
        return False
    if type_ in ("index", "unique_constraint") and getattr(getattr(obj, "table", None), "name", None) in RETAINED_TABLES:
        return False
    if type_ == "column" and (obj.table.name, name) in RETAINED_COLUMNS:
        return False
    return True


def masked_url(url: str) -> str:
    """postgresql+psycopg://user:***@host:port/db — the password never leaves this function."""
    return re.sub(r"(://[^:/@]+):[^@]*@", r"\1:***@", url or "")


def _script():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return ScriptDirectory.from_config(cfg)


@lru_cache(maxsize=1)
def code_head() -> str | None:
    """The migration head of the code that is running (fixed for the life of the process, so read once)."""
    heads = _script().get_heads()
    return heads[0] if len(heads) == 1 else ",".join(sorted(heads)) or None


def schema_status(db) -> dict:
    """{"current", "head", "pending": [revisions], "state": ok | behind | ahead | not_initialised | unknown}."""
    head = code_head()
    has_table = db.execute(text("select to_regclass('public.alembic_version') is not null")).scalar()
    if not has_table:
        return {"current": None, "head": head, "pending": [], "state": "not_initialised"}
    current = db.execute(text("select version_num from alembic_version")).scalar()
    if current == head:
        return {"current": current, "head": head, "pending": [], "state": "ok"}
    script = _script()
    try:
        pending = [r.revision for r in script.walk_revisions(base=current or "base", head="heads")][::-1]
        pending = [r for r in pending if r != current]
        return {"current": current, "head": head, "pending": pending, "state": "behind"}
    except Exception:  # noqa: BLE001 - the database is at a revision this code does not know (newer code was deployed before)
        return {"current": current, "head": head, "pending": [], "state": "ahead" if current else "unknown"}


def rls_gaps(db) -> list[str]:
    """Application tables without row-level security (on Supabase these could be reachable through the Data API)."""
    rows = db.execute(text("""select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                              where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity order by 1"""))
    return [r[0] for r in rows]


def report(db, url: str) -> dict:
    out = {"database": masked_url(url), "reachable": False}
    try:
        db.execute(text("select 1"))
        out["reachable"] = True
        out["server_version"] = db.execute(text("show server_version")).scalar()
        out["schema"] = schema_status(db)
        out["rls_missing"] = rls_gaps(db) if out["schema"]["state"] != "not_initialised" else []
        out["tables"] = db.execute(text("""select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace
                                           where n.nspname = 'public' and c.relkind = 'r'""")).scalar()
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__  # the class only: a driver message can contain the connection string
    return out
