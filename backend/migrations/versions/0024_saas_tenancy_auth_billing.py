"""SaaS foundation: workspace isolation on every tenant table, Better Auth tables, plans / subscriptions / payments, the central AI
model catalogue and usage metering.

Data safety (additive except the retired `sessions` table):
- Every existing row is assigned to the platform workspace (slug "default", created if missing): nothing is moved or deleted.
- Existing users keep their id, email, role and all relationships; Better Auth uses the same `users` table, so they sign in with
  "Forgot password" (email + password) or Google. `email_verified` starts false; verification happens on first sign-in.
- `sessions` (the pre-Better-Auth login sessions) holds only short-lived session hashes, no user data. It is dropped: everyone signs
  in again once. The downgrade recreates it empty.

Revision ID: 0024
Revises: 0023
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "activity_logs", "ad_groups", "ads", "agent_conversations", "agent_messages", "agent_runs", "ai_runs", "alerts", "approval_events",
    "approvals", "audit_reports", "audits", "business_services", "businesses", "call_records", "campaign_plans", "campaigns",
    "challenger_resolutions", "change_events", "clients", "competitors", "conversion_actions", "emergency_events", "experiments",
    "feasibility_results", "fix_tracker_items", "intelligence_runs", "keywords", "measurement_audits", "negative_keywords",
    "onboarding_sessions", "operations", "performance_snapshots", "predictions", "recommendations", "research_events", "search_terms",
    "tasks", "user_client_assignments", "validation_runs", "weekly_reports",
)
NEW_TABLES = ("auth_sessions", "auth_accounts", "auth_verifications", "auth_rate_limits", "plans", "ai_providers", "ai_models",
              "plan_model_access", "credit_packs", "subscriptions", "payments", "billing_events", "usage_counters", "usage_credits")
JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _stamps() -> list[sa.Column]:
    return [sa.Column("id", sa.String(32), primary_key=True), _ts("created_at"), _ts("updated_at")]


def _tenant() -> sa.Column:
    return sa.Column("workspace_id", sa.String(32), sa.ForeignKey("workspaces.id"), nullable=False)


def _platform_workspace_id(bind) -> str:
    wid = bind.execute(sa.text("SELECT id FROM workspaces WHERE slug = 'default'")).scalar()
    if wid:
        return wid
    bind.execute(sa.text("INSERT INTO workspaces (id, name, slug, google_ads_manager_customer_id, google_ads_manager_name, discovery_status, "
                         "discovery_message, created_at, updated_at) VALUES (md5(random()::text), 'Platform', 'default', '', '', 'NEVER_RUN', '', "
                         "now(), now())"))
    return bind.execute(sa.text("SELECT id FROM workspaces WHERE slug = 'default'")).scalar()


def _add_workspace_column(table: str, wid: str, existing: bool = False) -> None:
    if not existing:
        op.add_column(table, sa.Column("workspace_id", sa.String(32), nullable=True))
    op.execute(sa.text(f'UPDATE "{table}" SET workspace_id = :w WHERE workspace_id IS NULL').bindparams(w=wid))
    op.alter_column(table, "workspace_id", nullable=False)
    if not existing:
        op.create_foreign_key(f"fk_{table}_workspace_id", table, "workspaces", ["workspace_id"], ["id"])
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])


def upgrade() -> None:
    bind = op.get_bind()
    wid = _platform_workspace_id(bind)

    # ---- workspaces become tenants
    op.add_column("workspaces", sa.Column("owner_user_id", sa.String(32), nullable=True))
    op.add_column("workspaces", sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE"))
    op.add_column("workspaces", sa.Column("suspended_reason", sa.String(300), nullable=False, server_default=""))
    op.add_column("workspaces", sa.Column("selected_model_id", sa.String(32), nullable=True))
    op.add_column("workspaces", sa.Column("onboarding", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("workspaces", sa.Column("feature_overrides", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_index("ix_workspaces_owner_user_id", "workspaces", ["owner_user_id"])

    # ---- users: Better Auth's user model + tenant membership
    op.add_column("users", sa.Column("workspace_id", sa.String(32), sa.ForeignKey("workspaces.id", name="fk_users_workspace_id"), nullable=True))
    op.create_index("ix_users_workspace_id", "users", ["workspace_id"])
    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("image", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("suspended_reason", sa.String(300), nullable=False, server_default=""))
    op.alter_column("users", "role", server_default="ADMIN")
    op.alter_column("users", "is_active", server_default=sa.true())
    op.alter_column("users", "is_bootstrap_admin", server_default=sa.false())
    op.alter_column("users", "name", server_default="")
    op.execute(sa.text("UPDATE users SET workspace_id = :w WHERE workspace_id IS NULL").bindparams(w=wid))

    # ---- every tenant table gets its workspace (existing rows: the platform workspace)
    for table in TENANT_TABLES:
        _add_workspace_column(table, wid)
    _add_workspace_column("google_ads_accounts", wid, existing=True)

    # ---- Better Auth (snake_case mapping configured in auth/src/auth.ts)
    op.create_table("auth_sessions",
                    sa.Column("id", sa.String(64), primary_key=True),
                    sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("token", sa.String(255), nullable=False, unique=True),
                    _ts("expires_at"), sa.Column("ip_address", sa.Text()), sa.Column("user_agent", sa.Text()),
                    _ts("created_at"), _ts("updated_at"))
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_table("auth_accounts",
                    sa.Column("id", sa.String(64), primary_key=True),
                    sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("account_id", sa.Text(), nullable=False), sa.Column("provider_id", sa.String(64), nullable=False),
                    sa.Column("access_token", sa.Text()), sa.Column("refresh_token", sa.Text()), sa.Column("id_token", sa.Text()),
                    _ts("access_token_expires_at", True), _ts("refresh_token_expires_at", True), sa.Column("scope", sa.Text()),
                    sa.Column("password", sa.Text()), _ts("created_at"), _ts("updated_at"))
    op.create_index("ix_auth_accounts_user_id", "auth_accounts", ["user_id"])
    op.create_table("auth_verifications",
                    sa.Column("id", sa.String(64), primary_key=True), sa.Column("identifier", sa.Text(), nullable=False),
                    sa.Column("value", sa.Text(), nullable=False), _ts("expires_at"), _ts("created_at"), _ts("updated_at"))
    op.create_index("ix_auth_verifications_identifier", "auth_verifications", ["identifier"])
    op.create_table("auth_rate_limits",
                    sa.Column("id", sa.String(64), primary_key=True), sa.Column("key", sa.Text(), nullable=False, unique=True),
                    sa.Column("count", sa.Integer(), nullable=False), sa.Column("last_request", sa.BigInteger(), nullable=False))
    op.drop_table("sessions")

    # ---- plans, AI catalogue
    op.create_table("plans", *_stamps(),
                    sa.Column("code", sa.String(40), nullable=False, unique=True), sa.Column("name", sa.String(80), nullable=False),
                    sa.Column("description", sa.Text(), nullable=False), sa.Column("highlights", JSONB, nullable=False),
                    sa.Column("is_active", sa.Boolean(), nullable=False), sa.Column("is_public", sa.Boolean(), nullable=False),
                    sa.Column("is_free", sa.Boolean(), nullable=False), sa.Column("sort_order", sa.Integer(), nullable=False),
                    sa.Column("currency", sa.String(3), nullable=False), sa.Column("price_monthly_cents", sa.Integer(), nullable=False),
                    sa.Column("price_yearly_cents", sa.Integer(), nullable=False),
                    sa.Column("creem_product_monthly", sa.String(64), nullable=False), sa.Column("creem_product_yearly", sa.String(64), nullable=False),
                    sa.Column("trial_days", sa.Integer(), nullable=False), sa.Column("usage_period", sa.String(8), nullable=False),
                    sa.Column("limits", JSONB, nullable=False), sa.Column("features", JSONB, nullable=False))
    op.create_table("ai_providers", *_stamps(),
                    sa.Column("provider", sa.String(20), nullable=False, unique=True), sa.Column("label", sa.String(80), nullable=False),
                    sa.Column("enabled", sa.Boolean(), nullable=False), sa.Column("secrets_ciphertext", sa.Text(), nullable=False),
                    sa.Column("key_fingerprint", sa.String(32), nullable=False), sa.Column("status", sa.String(20), nullable=False),
                    sa.Column("last_error", sa.String(500), nullable=False), _ts("last_test_at", True),
                    sa.Column("models_cache", JSONB, nullable=False), _ts("models_fetched_at", True),
                    sa.Column("updated_by_id", sa.String(32)))
    op.create_table("ai_models", *_stamps(),
                    sa.Column("provider_id", sa.String(32), sa.ForeignKey("ai_providers.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("model", sa.String(200), nullable=False), sa.Column("display_name", sa.String(120), nullable=False),
                    sa.Column("category", sa.String(20), nullable=False), sa.Column("description", sa.Text(), nullable=False),
                    sa.Column("use_cases", JSONB, nullable=False), sa.Column("show_model_name", sa.Boolean(), nullable=False),
                    sa.Column("is_active", sa.Boolean(), nullable=False), sa.Column("is_challenger", sa.Boolean(), nullable=False),
                    sa.Column("sort_order", sa.Integer(), nullable=False),
                    sa.Column("input_cost_per_mtok", sa.Float()), sa.Column("output_cost_per_mtok", sa.Float()),
                    sa.Column("context_window", sa.Integer()), sa.Column("max_output_tokens", sa.Integer()),
                    sa.Column("model_meta", JSONB, nullable=False),
                    sa.UniqueConstraint("provider_id", "model", name="uq_ai_model_provider_model"))
    op.create_index("ix_ai_models_provider_id", "ai_models", ["provider_id"])
    op.create_index("ix_ai_models_active_category", "ai_models", ["is_active", "category"])
    op.create_table("plan_model_access", *_stamps(),
                    sa.Column("plan_id", sa.String(32), sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("model_id", sa.String(32), sa.ForeignKey("ai_models.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("campaign_limit", sa.Integer()), sa.Column("token_limit", sa.BigInteger()),
                    sa.UniqueConstraint("plan_id", "model_id", name="uq_plan_model"))
    op.create_index("ix_plan_model_access_plan_id", "plan_model_access", ["plan_id"])
    op.create_index("ix_plan_model_access_model_id", "plan_model_access", ["model_id"])
    op.create_table("credit_packs", *_stamps(),
                    sa.Column("code", sa.String(40), nullable=False, unique=True), sa.Column("name", sa.String(80), nullable=False),
                    sa.Column("metric", sa.String(20), nullable=False), sa.Column("amount", sa.BigInteger(), nullable=False),
                    sa.Column("price_cents", sa.Integer(), nullable=False), sa.Column("currency", sa.String(3), nullable=False),
                    sa.Column("creem_product_id", sa.String(64), nullable=False), sa.Column("is_active", sa.Boolean(), nullable=False))

    # ---- billing (tenant)
    op.create_table("subscriptions", *_stamps(), _tenant(),
                    sa.Column("plan_id", sa.String(32), sa.ForeignKey("plans.id"), nullable=False),
                    sa.Column("status", sa.String(20), nullable=False), sa.Column("interval", sa.String(8), nullable=False),
                    sa.Column("provider", sa.String(12), nullable=False),
                    sa.Column("creem_subscription_id", sa.String(64), unique=True),
                    sa.Column("creem_customer_id", sa.String(64), nullable=False), sa.Column("creem_product_id", sa.String(64), nullable=False),
                    _ts("current_period_start", True), _ts("current_period_end", True), _ts("trial_end", True),
                    sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False), _ts("canceled_at", True),
                    sa.Column("pending_checkout_id", sa.String(64), nullable=False), _ts("last_event_at", True),
                    sa.Column("granted_by_id", sa.String(32)),
                    sa.UniqueConstraint("workspace_id", name="uq_subscription_workspace"))
    op.create_index("ix_subscriptions_workspace_id", "subscriptions", ["workspace_id"])
    op.create_index("ix_subscriptions_plan_id", "subscriptions", ["plan_id"])
    op.create_index("ix_subscriptions_creem_customer_id", "subscriptions", ["creem_customer_id"])
    op.create_table("payments", *_stamps(), _tenant(),
                    sa.Column("creem_transaction_id", sa.String(64), nullable=False, unique=True),
                    sa.Column("creem_order_id", sa.String(64), nullable=False), sa.Column("subscription_id", sa.String(32)),
                    sa.Column("kind", sa.String(16), nullable=False), sa.Column("description", sa.String(300), nullable=False),
                    sa.Column("amount_cents", sa.Integer(), nullable=False), sa.Column("tax_cents", sa.Integer(), nullable=False),
                    sa.Column("refunded_cents", sa.Integer(), nullable=False), sa.Column("currency", sa.String(3), nullable=False),
                    sa.Column("status", sa.String(20), nullable=False), _ts("period_start", True), _ts("period_end", True),
                    _ts("paid_at", True))
    op.create_index("ix_payments_workspace_id", "payments", ["workspace_id"])
    op.create_table("billing_events", *_stamps(),
                    sa.Column("provider", sa.String(12), nullable=False), sa.Column("event_id", sa.String(80), nullable=False),
                    sa.Column("event_type", sa.String(60), nullable=False), sa.Column("workspace_id", sa.String(32)),
                    sa.Column("status", sa.String(16), nullable=False), sa.Column("error", sa.Text(), nullable=False),
                    sa.Column("payload", JSONB, nullable=False), _ts("processed_at", True),
                    sa.UniqueConstraint("provider", "event_id", name="uq_billing_event"))
    op.create_index("ix_billing_events_event_type", "billing_events", ["event_type"])
    op.create_index("ix_billing_events_workspace_id", "billing_events", ["workspace_id"])
    op.create_table("usage_counters", *_stamps(), _tenant(),
                    sa.Column("metric", sa.String(20), nullable=False), sa.Column("period_key", sa.String(10), nullable=False),
                    sa.Column("model_id", sa.String(32), nullable=False), sa.Column("used", sa.BigInteger(), nullable=False),
                    sa.Column("cost_usd", sa.Float(), nullable=False),
                    sa.UniqueConstraint("workspace_id", "metric", "period_key", "model_id", name="uq_usage_counter"))
    op.create_index("ix_usage_counters_workspace_id", "usage_counters", ["workspace_id"])
    op.create_table("usage_credits", *_stamps(), _tenant(),
                    sa.Column("metric", sa.String(20), nullable=False), sa.Column("period_key", sa.String(10), nullable=False),
                    sa.Column("amount", sa.BigInteger(), nullable=False), sa.Column("source", sa.String(20), nullable=False),
                    sa.Column("reference", sa.String(80), nullable=False, unique=True))
    op.create_index("ix_usage_credits_workspace_id", "usage_credits", ["workspace_id"])

    # ---- same protection as 0002/0023 for every new table (Supabase Data API roles get no access; no-op on plain PostgreSQL)
    for name in NEW_TABLES:
        op.execute(sa.text(f'ALTER TABLE "{name}" ENABLE ROW LEVEL SECURITY'))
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
    for name in ("usage_credits", "usage_counters", "billing_events", "payments", "subscriptions", "credit_packs", "plan_model_access",
                 "ai_models", "ai_providers", "plans", "auth_rate_limits", "auth_verifications", "auth_accounts", "auth_sessions"):
        op.drop_table(name)
    op.create_table("sessions",
                    sa.Column("id", sa.String(32), primary_key=True), _ts("created_at"), _ts("updated_at"),
                    sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("session_hash", sa.String(64), nullable=False, unique=True),
                    sa.Column("csrf_token_hash", sa.String(64), nullable=False), _ts("expires_at"), _ts("revoked_at", True),
                    sa.Column("ip", sa.String(64), nullable=False), sa.Column("user_agent", sa.String(300), nullable=False))
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_session_hash", "sessions", ["session_hash"], unique=True)
    op.alter_column("google_ads_accounts", "workspace_id", nullable=True)
    for table in TENANT_TABLES:
        op.drop_index(f"ix_{table}_workspace_id", table_name=table)
        op.drop_constraint(f"fk_{table}_workspace_id", table, type_="foreignkey")
        op.drop_column(table, "workspace_id")
    op.drop_index("ix_users_workspace_id", table_name="users")
    op.drop_constraint("fk_users_workspace_id", "users", type_="foreignkey")
    for col in ("workspace_id", "email_verified", "image", "suspended_reason"):
        op.drop_column("users", col)
    op.drop_index("ix_workspaces_owner_user_id", table_name="workspaces")
    for col in ("owner_user_id", "status", "suspended_reason", "selected_model_id", "onboarding", "feature_overrides"):
        op.drop_column("workspaces", col)
