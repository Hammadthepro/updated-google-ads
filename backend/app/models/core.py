"""Identity, clients, businesses, Google Ads mirror, settings and audit logs."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, JSONType, TimestampMixin, utcnow, TenantMixin


# ---------------------------------------------------------------- identity
class User(TenantMixin, TimestampMixin, Base):
    """The identity row Better Auth reads and writes (its `user` model, mapped to this table; see auth/src/auth.ts).
    Better Auth owns email, name, email_verified and image; the application owns role, workspace and activation.
    workspace_id is empty until the first signed-in request provisions the user's workspace (saas.provisioning)."""
    __tablename__ = "users"
    workspace_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("workspaces.id"), nullable=True, index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    image: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    role: Mapped[str] = mapped_column(String(32), default="ADMIN", server_default="ADMIN")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    is_bootstrap_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    suspended_reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class UserClientAssignment(TenantMixin, IdMixin, Base):
    __tablename__ = "user_client_assignments"
    __table_args__ = (UniqueConstraint("user_id", "client_id"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))


# ---------------------------------------------------------------- clients
class Client(TenantMixin, TimestampMixin, Base):
    __tablename__ = "clients"
    name: Mapped[str] = mapped_column(String(200))
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    backup_owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    owner_contact: Mapped[str] = mapped_column(String(300), default="")
    backup_contact: Mapped[str] = mapped_column(String(300), default="")
    tag_access_contact: Mapped[str] = mapped_column(String(300), default="")
    automation_frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    flag_reason: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    client_code: Mapped[str] = mapped_column(String(16), unique=True, index=True, default="")  # human-readable unique ID, e.g. CL-000007
    # client-level weekly lead target (all campaigns combined) and agreed monthly ad budget
    weekly_conversion_target: Mapped[float] = mapped_column(Float, default=0)
    # the agreed monthly budget, in `budget_currency` (the column keeps its historical name; it is NOT always USD)
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=0)
    budget_currency: Mapped[str] = mapped_column(String(3), default="USD")
    # weekly reporting preferences (0 = Monday; empty timezone = the linked account's timezone, else America/New_York)
    report_weekday: Mapped[int] = mapped_column(Integer, default=0)
    report_timezone: Mapped[str] = mapped_column(String(64), default="")
    target_cost_per_conversion: Mapped[float | None] = mapped_column(Float, nullable=True)
    email_weekly_report: Mapped[bool] = mapped_column(Boolean, default=False)
    businesses: Mapped[list["Business"]] = relationship(back_populates="client", cascade="all, delete-orphan")


class Business(TenantMixin, TimestampMixin, Base):
    __tablename__ = "businesses"
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    business_type: Mapped[str] = mapped_column(String(80), default="home_services")
    website_url: Mapped[str] = mapped_column(String(500), default="")
    gbp_url: Mapped[str] = mapped_column(String(500), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    address: Mapped[str] = mapped_column(String(400), default="")
    lead_form_url: Mapped[str] = mapped_column(String(500), default="")
    thank_you_url: Mapped[str] = mapped_column(String(500), default="")
    default_radius_miles: Mapped[float] = mapped_column(Float, default=20)
    zip_codes: Mapped[list] = mapped_column(JSONType, default=list)
    business_hours: Mapped[dict] = mapped_column(JSONType, default=dict)
    verified_claims: Mapped[list] = mapped_column(JSONType, default=list)
    brand_rules: Mapped[list] = mapped_column(JSONType, default=list)
    competitor_ads_text: Mapped[str] = mapped_column(Text, default="")
    # --- intake form (V2.1)
    category: Mapped[str] = mapped_column(String(120), default="")          # free text, e.g. "plumber"
    email: Mapped[str] = mapped_column(String(320), default="")             # form leads land here
    gtm_id: Mapped[str] = mapped_column(String(40), default="")             # GTM-XXXX / G-XXXX / AW-XXXX
    has_gbp: Mapped[bool | None] = mapped_column(Boolean, nullable=True)    # None = not answered
    service_areas: Mapped[list] = mapped_column(JSONType, default=list)     # [{"label","city","state","zip"}]
    states: Mapped[list] = mapped_column(JSONType, default=list)            # ["TX"]; empty = nationwide
    targeting_mode: Mapped[str] = mapped_column(String(12), default="AREAS")  # AREAS | RADIUS
    # per profile field: {"value", "source", "source_url", "verification", "retrieved_at", "confirmed_by_id", ...} (website onboarding)
    field_provenance: Mapped[dict] = mapped_column(JSONType, default=dict)
    research_customer_id: Mapped[str] = mapped_column(String(20), default="")  # Keyword Planner advertiser for this business ("" = automatic)
    # monthly budget in `budget_currency` (historical column name). It follows the linked account's currency; a mismatch is
    # converted only when a person confirms it (services/currency.py).
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=0)
    budget_currency: Mapped[str] = mapped_column(String(3), default="USD")
    notes: Mapped[str] = mapped_column(Text, default="")
    google_ads_account_id: Mapped[str | None] = mapped_column(ForeignKey("google_ads_accounts.id"), nullable=True)
    client: Mapped[Client] = relationship(back_populates="businesses")
    services: Mapped[list["BusinessService"]] = relationship(cascade="all, delete-orphan")
    competitors: Mapped[list["Competitor"]] = relationship(cascade="all, delete-orphan")


class BusinessService(TenantMixin, IdMixin, Base):
    __tablename__ = "business_services"
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    landing_page_url: Mapped[str] = mapped_column(String(500), default="")
    is_excluded: Mapped[bool] = mapped_column(Boolean, default=False)


class Competitor(TenantMixin, IdMixin, Base):
    __tablename__ = "competitors"
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    website_url: Mapped[str] = mapped_column(String(500), default="")
    place_id: Mapped[str] = mapped_column(String(200), default="")
    maps_url: Mapped[str] = mapped_column(String(500), default="")


# ---------------------------------------------------------------- workspaces (teams) and Google Ads accounts
class Workspace(TimestampMixin, Base):
    """A tenant (customer organisation). Owns its clients, Google connections, Google Ads accounts, subscription and usage.
    The platform's own workspace has slug "default" (app.core.tenancy.PLATFORM_SLUG)."""

    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", server_default="ACTIVE")  # ACTIVE / SUSPENDED
    suspended_reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    selected_model_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # the client-chosen catalogue model (ai_models.id)
    onboarding: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"completed_at", "skipped": [...], "steps": {...}}
    feature_overrides: Mapped[dict] = mapped_column(JSONType, default=dict)  # admin grants/revocations on top of the plan
    google_ads_manager_customer_id: Mapped[str] = mapped_column(String(20), default="")  # the selected MCC (digits only)
    google_ads_manager_name: Mapped[str] = mapped_column(String(200), default="")
    accounts_discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discovery_status: Mapped[str] = mapped_column(String(20), default="NEVER_RUN")  # NEVER_RUN / OK / NO_CLIENTS / PARTIAL / FAILED
    discovery_message: Mapped[str] = mapped_column(String(500), default="")


class UserAccountSelection(TimestampMixin, Base):
    """The Google Ads account a user is currently working in, per workspace (switching never touches .env)."""

    __tablename__ = "user_account_selections"
    __table_args__ = (UniqueConstraint("user_id", "workspace_id"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[str] = mapped_column(String(20))  # Google Ads API format: 10 digits, no dashes


class GoogleAdsAccount(TenantMixin, TimestampMixin, Base):
    __tablename__ = "google_ads_accounts"
    status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # ENABLED / CANCELED / SUSPENDED / CLOSED / UNKNOWN
    level: Mapped[int] = mapped_column(Integer, default=0)  # depth below the selected manager (0 = the manager itself)
    is_test_account: Mapped[bool] = mapped_column(Boolean, default=False)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    discovery_state: Mapped[str] = mapped_column(String(12), default="ACTIVE")  # ACTIVE / NOT_SEEN (absent from the last discovery; kept)
    discovery_error: Mapped[str] = mapped_column(String(64), default="")  # Google error code if this branch could not be read
    last_discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id"), nullable=True, index=True)
    customer_id: Mapped[str] = mapped_column(String(20), unique=True)
    login_customer_id: Mapped[str] = mapped_column(String(20), default="")
    descriptive_name: Mapped[str] = mapped_column(String(200), default="")
    currency_code: Mapped[str] = mapped_column(String(3), default="USD")
    time_zone: Mapped[str] = mapped_column(String(64), default="America/New_York")
    is_manager: Mapped[bool] = mapped_column(Boolean, default=False)
    parent_customer_id: Mapped[str] = mapped_column(String(20), default="")
    permission_status: Mapped[str] = mapped_column(String(32), default="OK")
    writes_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_tagging_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    integration_mode: Mapped[str] = mapped_column(String(8), default="REAL")
    access_level: Mapped[str] = mapped_column(String(16), default="READ_ONLY")  # READ_ONLY / STANDARD (app-side)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # read-only monitoring of this account (independent of any internal client link)
    sync_status: Mapped[str] = mapped_column(String(16), default="NEVER")  # NEVER / OK / NO_DATA / FAILED / AUTH_FAILED / ACCESS_DENIED / SKIPPED
    sync_error: Mapped[str] = mapped_column(Text, default="")
    sync_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    monitoring_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # optional GA4 property for this advertiser (never guessed): confirmed by a person, or suggested from a verified Ads-GA4 link
    ga4_property_id: Mapped[str] = mapped_column(String(32), default="")
    ga4_property_name: Mapped[str] = mapped_column(String(200), default="")
    ga4_association: Mapped[str] = mapped_column(String(24), default="")  # "" / CONFIRMED / SUGGESTED_LINK
    ga4_confirmed_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Campaign(TenantMixin, TimestampMixin, Base):
    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("google_ads_account_id", "external_id"),)
    google_ads_account_id: Mapped[str] = mapped_column(ForeignKey("google_ads_accounts.id"), index=True)
    business_id: Mapped[str | None] = mapped_column(ForeignKey("businesses.id"), nullable=True, index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id"), nullable=True, index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    external_resource_name: Mapped[str] = mapped_column(String(200), default="")
    name: Mapped[str] = mapped_column(String(255))
    goal: Mapped[str] = mapped_column(String(32), default="LEADS")
    campaign_type: Mapped[str] = mapped_column(String(32), default="SEARCH")
    status: Mapped[str] = mapped_column(String(16), default="PAUSED")
    is_read_only: Mapped[bool] = mapped_column(Boolean, default=False)
    daily_budget_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    monthly_budget_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    weekly_conversion_target: Mapped[float] = mapped_column(Float, default=0)
    bidding_strategy: Mapped[str] = mapped_column(String(40), default="MAXIMIZE_CONVERSIONS")
    bidding_system_status: Mapped[str] = mapped_column(String(40), default="")
    landing_page_url: Mapped[str] = mapped_column(String(500), default="")
    services_covered: Mapped[list] = mapped_column(JSONType, default=list)
    locations: Mapped[list] = mapped_column(JSONType, default=list)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_app: Mapped[bool] = mapped_column(Boolean, default=False)
    integration_mode: Mapped[str] = mapped_column(String(8), default="REAL")
    source_type: Mapped[str] = mapped_column(String(8), default="NONE")


class AdGroup(TenantMixin, TimestampMixin, Base):
    __tablename__ = "ad_groups"
    __table_args__ = (UniqueConstraint("campaign_id", "external_id"),)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    external_resource_name: Mapped[str] = mapped_column(String(200), default="")
    name: Mapped[str] = mapped_column(String(255))
    service: Mapped[str] = mapped_column(String(200), default="")
    landing_page_url: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default="PAUSED")
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Ad(TenantMixin, TimestampMixin, Base):
    __tablename__ = "ads"
    __table_args__ = (UniqueConstraint("ad_group_id", "external_id"),)
    ad_group_id: Mapped[str] = mapped_column(ForeignKey("ad_groups.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    external_resource_name: Mapped[str] = mapped_column(String(200), default="")
    ad_type: Mapped[str] = mapped_column(String(40), default="RESPONSIVE_SEARCH_AD")
    headlines: Mapped[list] = mapped_column(JSONType, default=list)
    descriptions: Mapped[list] = mapped_column(JSONType, default=list)
    path1: Mapped[str] = mapped_column(String(15), default="")
    path2: Mapped[str] = mapped_column(String(15), default="")
    final_url: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default="PAUSED")
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Keyword(TenantMixin, TimestampMixin, Base):
    __tablename__ = "keywords"
    __table_args__ = (UniqueConstraint("ad_group_id", "external_id"),)
    ad_group_id: Mapped[str] = mapped_column(ForeignKey("ad_groups.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    external_resource_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    text: Mapped[str] = mapped_column(String(200))
    match_type: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(16), default="PAUSED")
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class NegativeKeyword(TenantMixin, TimestampMixin, Base):
    __tablename__ = "negative_keywords"
    google_ads_account_id: Mapped[str] = mapped_column(ForeignKey("google_ads_accounts.id"), index=True)
    level: Mapped[str] = mapped_column(String(16))  # CAMPAIGN / AD_GROUP / SHARED_LIST
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=True)
    ad_group_id: Mapped[str | None] = mapped_column(ForeignKey("ad_groups.id", ondelete="CASCADE"), nullable=True)
    shared_list_name: Mapped[str] = mapped_column(String(200), default="")
    external_id: Mapped[str] = mapped_column(String(40), default="")
    text: Mapped[str] = mapped_column(String(200))
    match_type: Mapped[str] = mapped_column(String(10))
    origin: Mapped[str] = mapped_column(String(16), default="SYNCED")  # SYNCED / AUTO / APPROVED
    applied_operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ConversionAction(TenantMixin, TimestampMixin, Base):
    __tablename__ = "conversion_actions"
    __table_args__ = (UniqueConstraint("google_ads_account_id", "external_id"),)
    google_ads_account_id: Mapped[str] = mapped_column(ForeignKey("google_ads_accounts.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(40), default="WEBSITE")
    category: Mapped[str] = mapped_column(String(40), default="SUBMIT_LEAD_FORM")
    primary_for_goal: Mapped[bool] = mapped_column(Boolean, default=True)
    counting_type: Mapped[str] = mapped_column(String(32), default="ONE_PER_CLICK")
    call_min_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ENABLED")
    business_id: Mapped[str | None] = mapped_column(ForeignKey("businesses.id"), nullable=True)


# ---------------------------------------------------------------- settings & logs
class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONType)
    updated_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KillSwitch(TimestampMixin, Base):
    __tablename__ = "kill_switches"
    __table_args__ = (UniqueConstraint("scope", "scope_id"),)
    scope: Mapped[str] = mapped_column(String(16))  # GLOBAL / CLIENT / ACCOUNT
    scope_id: Mapped[str] = mapped_column(String(32), default="")
    is_on: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    set_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ActivityLog(TenantMixin, IdMixin, Base):
    __tablename__ = "activity_logs"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    actor_email: Mapped[str] = mapped_column(String(320), default="system")
    client_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    entity: Mapped[str] = mapped_column(String(60), default="")
    entity_id: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[dict] = mapped_column(JSONType, default=dict)
    integration_mode: Mapped[str] = mapped_column(String(8), default="")
    request_id: Mapped[str] = mapped_column(String(40), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")



from sqlalchemy import event, text  # noqa: E402


@event.listens_for(Client, "before_insert")
def _assign_client_code(mapper, connection, target: Client) -> None:
    """Every client gets a unique, human-readable ID (CL-000001, CL-000002, …). The DB unique index is the final guard."""
    if target.client_code:
        return
    last = connection.execute(text("SELECT COALESCE(MAX(CAST(SUBSTRING(client_code FROM 4) AS INTEGER)), 0) "
                                   "FROM clients WHERE client_code ~ '^CL-[0-9]+$'")).scalar() or 0
    target.client_code = f"CL-{last + 1:06d}"


class OnboardingSession(TenantMixin, TimestampMixin, Base):
    """Website-first onboarding: the research result for one website URL, reviewed and confirmed by the team before a client profile is
    created. `fields` = {field: {value, source, source_url, verification, confidence, retrieved_at, note, edited}}."""

    __tablename__ = "onboarding_sessions"
    website_url: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(24), default="RESEARCHING")  # RESEARCHING | READY_FOR_REVIEW | CONFIRMED | FAILED
    fields: Mapped[dict] = mapped_column(JSONType, default=dict)
    research: Mapped[dict] = mapped_column(JSONType, default=dict)  # what was read: pages, sources tried, failures (never secrets)
    error: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    client_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    business_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confirmed_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
