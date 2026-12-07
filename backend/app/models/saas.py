"""SaaS commerce: plans and entitlements, Creem subscriptions and payments, the central AI model catalogue, and usage metering.

Platform-level tables (no workspace scope): plans, plan_model_access, credit_packs, ai_providers, ai_models, billing_events.
Tenant tables (TenantMixin, filtered by app.core.tenancy): subscriptions, payments, usage_counters, usage_credits.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, TenantMixin, TimestampMixin


# ------------------------------------------------------------------------------------------------ plans
class Plan(TimestampMixin, Base):
    """A subscription tier. Everything here is edited by platform administrators; nothing is hard-coded in the application.

    limits: {"campaigns": int|None, "ai_runs": int|None, "tokens": int|None, "rate_per_minute": int|None}  (None = unlimited)
    features: {"advanced_monitoring": bool, "optimization": bool, "advanced_reporting": bool, "priority_processing": bool, ...}
    """
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    highlights: Mapped[list] = mapped_column(JSONType, default=list)        # marketing bullet points for the pricing page
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)          # can be subscribed to
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)          # listed on the pricing page
    is_free: Mapped[bool] = mapped_column(Boolean, default=False)           # no payment; the plan new workspaces start on
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    price_monthly_cents: Mapped[int] = mapped_column(Integer, default=0)
    price_yearly_cents: Mapped[int] = mapped_column(Integer, default=0)
    creem_product_monthly: Mapped[str] = mapped_column(String(64), default="")
    creem_product_yearly: Mapped[str] = mapped_column(String(64), default="")
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    usage_period: Mapped[str] = mapped_column(String(8), default="month")   # month | year: when usage counters reset
    limits: Mapped[dict] = mapped_column(JSONType, default=dict)
    features: Mapped[dict] = mapped_column(JSONType, default=dict)


class PlanModelAccess(TimestampMixin, Base):
    """Which catalogue models a plan may use, and a per-model campaign allowance (None = the plan's overall limit only)."""
    __tablename__ = "plan_model_access"
    __table_args__ = (UniqueConstraint("plan_id", "model_id", name="uq_plan_model"),)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("ai_models.id", ondelete="CASCADE"), index=True)
    campaign_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_limit: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class CreditPack(TimestampMixin, Base):
    """Additional paid usage: a one-time Creem product that adds `amount` of `metric` to the buyer's current period."""
    __tablename__ = "credit_packs"
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    metric: Mapped[str] = mapped_column(String(20))                         # campaigns | ai_runs | tokens
    amount: Mapped[int] = mapped_column(BigInteger)
    price_cents: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    creem_product_id: Mapped[str] = mapped_column(String(64), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ------------------------------------------------------------------------------------------------ subscriptions & billing
class Subscription(TenantMixin, TimestampMixin, Base):
    """The workspace's current subscription (one row per workspace). Status changes come ONLY from verified Creem webhooks /
    Creem API reads (app.services.billing), or from an administrator; the browser never sets it."""
    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("workspace_id", name="uq_subscription_workspace"),)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # free|trialing|active|past_due|unpaid|paused|scheduled_cancel|canceled|expired
    interval: Mapped[str] = mapped_column(String(8), default="none")   # month | year | none
    provider: Mapped[str] = mapped_column(String(12), default="internal")  # creem | internal (free plan / admin grant)
    creem_subscription_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    creem_customer_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    creem_product_id: Mapped[str] = mapped_column(String(64), default="")
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trial_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pending_checkout_id: Mapped[str] = mapped_column(String(64), default="")
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Payment(TenantMixin, TimestampMixin, Base):
    """Billing history: one row per Creem transaction, recorded from verified webhooks."""
    __tablename__ = "payments"
    creem_transaction_id: Mapped[str] = mapped_column(String(64), unique=True)
    creem_order_id: Mapped[str] = mapped_column(String(64), default="")
    subscription_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="subscription")  # subscription | credit_pack
    description: Mapped[str] = mapped_column(String(300), default="")
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    tax_cents: Mapped[int] = mapped_column(Integer, default=0)
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    status: Mapped[str] = mapped_column(String(20), default="paid")
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BillingEvent(TimestampMixin, Base):
    """Every webhook delivery, keyed by Creem's event id: a retried delivery is recognised and never applied twice."""
    __tablename__ = "billing_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_billing_event"),)
    provider: Mapped[str] = mapped_column(String(12), default="creem")
    event_id: Mapped[str] = mapped_column(String(80))
    event_type: Mapped[str] = mapped_column(String(60), index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED")  # RECEIVED | PROCESSED | IGNORED | FAILED
    error: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ------------------------------------------------------------------------------------------------ central AI catalogue
class AIProvider(TimestampMixin, Base):
    """A company-held LLM API credential (OpenRouter, OpenAI, Anthropic, ...). The key is Fernet-encrypted and never returned."""
    __tablename__ = "ai_providers"
    provider: Mapped[str] = mapped_column(String(20), unique=True)     # app.adapters.ai.providers spec key
    label: Mapped[str] = mapped_column(String(80), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    secrets_ciphertext: Mapped[str] = mapped_column(Text, default="")
    key_fingerprint: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(20), default="NOT_CONFIGURED")  # NOT_CONFIGURED | UNTESTED | CONNECTED | FAILED
    last_error: Mapped[str] = mapped_column(String(500), default="")
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    models_cache: Mapped[list] = mapped_column(JSONType, default=list)
    models_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class AIModel(TimestampMixin, Base):
    """A model clients can choose. Costs and routing are private (admin only); clients see category, description and, only when
    `show_model_name` is on, the real model name."""
    __tablename__ = "ai_models"
    __table_args__ = (UniqueConstraint("provider_id", "model", name="uq_ai_model_provider_model"),
                      Index("ix_ai_models_active_category", "is_active", "category"))
    provider_id: Mapped[str] = mapped_column(ForeignKey("ai_providers.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(String(200))                     # the provider's model id (private routing)
    display_name: Mapped[str] = mapped_column(String(120), default="")  # client-facing name
    category: Mapped[str] = mapped_column(String(20), default="balanced")  # low_cost | balanced | premium
    description: Mapped[str] = mapped_column(Text, default="")
    use_cases: Mapped[list] = mapped_column(JSONType, default=list)
    show_model_name: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_challenger: Mapped[bool] = mapped_column(Boolean, default=False)  # legacy (Challenger AI removed), never read or written
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    input_cost_per_mtok: Mapped[float | None] = mapped_column(Float, nullable=True)   # USD per 1M tokens (internal estimate)
    output_cost_per_mtok: Mapped[float | None] = mapped_column(Float, nullable=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_meta: Mapped[dict] = mapped_column(JSONType, default=dict)


# ------------------------------------------------------------------------------------------------ usage
class UsageCounter(TenantMixin, TimestampMixin, Base):
    """Usage per workspace, metric, period and model ("" = all models). Increments are one atomic conditional UPDATE, so two
    concurrent requests can never both take the last unit of an allowance."""
    __tablename__ = "usage_counters"
    __table_args__ = (UniqueConstraint("workspace_id", "metric", "period_key", "model_id", name="uq_usage_counter"),)
    metric: Mapped[str] = mapped_column(String(20))      # campaigns | ai_runs | tokens
    period_key: Mapped[str] = mapped_column(String(10))  # 2026-12 | 2026
    model_id: Mapped[str] = mapped_column(String(32), default="")
    used: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0)


class UsageCredit(TenantMixin, TimestampMixin, Base):
    """Extra allowance bought as a credit pack (or granted by an admin) for one period."""
    __tablename__ = "usage_credits"
    metric: Mapped[str] = mapped_column(String(20))
    period_key: Mapped[str] = mapped_column(String(10))
    amount: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(20), default="purchase")  # purchase | admin
    reference: Mapped[str] = mapped_column(String(80), unique=True)      # Creem order id / admin grant id: applied once
