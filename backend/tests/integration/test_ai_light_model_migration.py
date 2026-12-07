"""Migration 0027 (optional light model) is additive: existing ai_role_configs rows survive and get the defaults."""
from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.core import tenancy
from app.db.session import get_engine, session_scope


def _cfg() -> Config:
    here = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "migrations"))
    return cfg


def _cols() -> set[str]:
    return {c["name"] for c in sa.inspect(get_engine()).get_columns("ai_role_configs")}


def test_0027_adds_the_light_model_columns_and_keeps_existing_rows():
    cfg = _cfg()
    with session_scope() as db:
        wid = tenancy.platform_workspace_id(db)
        db.execute(sa.text("DELETE FROM ai_role_configs WHERE workspace_id = :w"), {"w": wid})
    try:
        command.downgrade(cfg, "0026")
        get_engine().dispose()
        assert not {"light_model", "light_model_meta"} & _cols()
        with session_scope() as db:
            db.execute(sa.text("INSERT INTO ai_role_configs (id, workspace_id, role, provider, model, enabled, secrets_ciphertext, key_fingerprint, "
                               "credential_ref, source, status, model_meta, models_cache, models_error, last_test_steps, last_error, last_error_kind, "
                               "pricing, review_policy, caps, created_at, updated_at) VALUES ('mig27row', :w, 'main', 'openrouter', 'a/b', true, 'x', 'f', '', "
                               "'configured', 'UNTESTED', '{}', '[]', '', '[]', '', '', '{}', '{}', '{}', now(), now())"), {"w": wid})
        command.upgrade(cfg, "0027")
        get_engine().dispose()
        assert {"light_model", "light_model_meta"} <= _cols()
        with session_scope() as db:
            row = db.execute(sa.text("SELECT model, enabled, light_model, light_model_meta FROM ai_role_configs WHERE id = 'mig27row'")).one()
        assert (row.model, row.enabled, row.light_model, row.light_model_meta) == ("a/b", True, "", {})
        command.upgrade(cfg, "0027")  # idempotent
    finally:
        command.upgrade(cfg, "head")
        get_engine().dispose()
        with session_scope() as db:
            db.execute(sa.text("DELETE FROM ai_role_configs WHERE id = 'mig27row'"))
