"""Central configuration. Real integrations are NEVER inferred from credential presence."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


REPO_ROOT = Path(__file__).resolve().parents[3]


def env_files() -> tuple[str, ...]:
    """Where .env is looked up. Later files override earlier ones; real environment variables override all files.

    1. <repo root>/.env   (what the docs, create-env.sh and Codespaces create — works wherever the backend is started from)
    2. ./.env             (the current directory, e.g. backend/.env)
    GAA_ENV_FILE=<path> uses only that file; GAA_ENV_FILE=none loads no file (the test suite does this).
    """
    override = os.environ.get("GAA_ENV_FILE")
    if override is not None:
        return () if override.strip().lower() in ("", "none") else (override,)
    return (str(REPO_ROOT / ".env"), ".env")


_ID_FIELDS = ("GOOGLE_ADS_LOGIN_CUSTOMER_ID",)


class Settings(BaseSettings):
    # blank values (e.g. "GOOGLE_ADS_MODE=" in .env.example) mean "use the default"
    model_config = SettingsConfigDict(env_file=env_files(), env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True)

    APP_ENV: Literal["development", "test", "staging", "production"] = "development"
    LOG_LEVEL: str = "INFO"

    # Safety
    GOOGLE_ADS_WRITES_ENABLED: bool = False
    AUTO_NEGATIVES_MODE: Literal["shadow", "active"] = "shadow"
    AUTO_NEGATIVES_DAILY_LIMIT: int = 25
    EMERGENCY_BRAKE_WRITE_MODE: Literal["simulate", "disabled", "real"] = "simulate"

    # Public address of the application (the browser's origin). Used for links in emails, Creem redirects and OAuth callbacks.
    APP_URL: str = "http://localhost:5173"

    # Infrastructure
    DATABASE_URL: str = "postgresql+psycopg://app:app@localhost:5432/google_ads_agent"
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_TASK_ALWAYS_EAGER: bool = False
    APP_SECRET_KEY: str = "dev-insecure-secret-change-me"
    TOKEN_ENCRYPTION_KEY: str = ""
    CORS_ORIGINS: str = "http://localhost:5173"
    SESSION_COOKIE_SECURE: bool = False
    SESSION_TTL_HOURS: int = 168
    # Better Auth signs its session cookie with this secret; the backend verifies the same signature. Blank = APP_SECRET_KEY.
    BETTER_AUTH_SECRET: str = ""
    # Where the backend reaches the auth service for its internal API (the Google sign-in grant). Never exposed publicly.
    AUTH_INTERNAL_URL: str = "http://auth:3001"
    RATE_LIMIT_PER_MINUTE: int = 300
    AUTH_RATE_LIMIT_PER_MINUTE: int = 30

    # Login (Better Auth). BOOTSTRAP_ADMIN_EMAIL: the first account with this email becomes the platform Super Admin.
    BOOTSTRAP_ADMIN_EMAIL: str = ""
    ALLOWED_LOGIN_DOMAINS: str = ""
    # Fallback for the platform Google OAuth client (normally saved on the admin Integrations page); it powers sign-in AND the connections.
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    # Payments (Creem). Test keys (creem_test_...) use the sandbox API; live keys the production API.
    CREEM_API_KEY: str = ""
    CREEM_WEBHOOK_SECRET: str = ""
    CREEM_API_BASE: str = ""  # blank = chosen from the key (test-api.creem.io for creem_test_ keys, api.creem.io otherwise)
    SALES_CONTACT: str = ""  # email or https link of the "Contact sales" pricing card; blank = card shows without a button

    # Google Ads
    GOOGLE_ADS_CLIENT_ID: str = ""
    GOOGLE_ADS_CLIENT_SECRET: str = ""
    GOOGLE_ADS_REDIRECT_URI: str = ""
    GOOGLE_ADS_REFRESH_TOKEN: str = ""
    GOOGLE_ADS_LOGIN_CUSTOMER_ID: str = ""

    GOOGLE_PLACES_API_KEY: str = ""
    PAGESPEED_API_KEY: str = ""
    TAVILY_API_KEY: str = ""
    SERPAPI_API_KEY: str = ""
    BRAVE_SEARCH_API_KEY: str = ""
    GEOAPIFY_API_KEY: str = ""

    # AI
    # The Main AI is OpenRouter only; its key and model are entered on the AI settings page (encrypted in the database), never in .env.
    # AI token budgets: output budgets are max_tokens per request; they include the reasoning tokens of reasoning models.
    AI_DRAFT_MAX_OUTPUT_TOKENS: int = 6000      # one-request campaign draft
    AI_STAGE_MAX_OUTPUT_TOKENS: int = 4000      # one stage of a staged draft
    AI_REASONING_EFFORT: str = "low"            # reasoning models: low | medium | high | off | default (OpenRouter's own default)
    AI_REASONING_MAX_TOKENS: int = 1024         # hard cap on hidden reasoning tokens per request (0 = use the effort level instead)
    AI_DRAFT_MODE: str = "staged"               # "staged": structure, then one request per ad group; "auto": one request when it fits
    AI_DRAFT_MAX_REQUESTS: int = 40             # hard cap on AI requests for one campaign draft (stages + retries)
    AI_DRAFT_MAX_OUTPUT_TOTAL: int = 120000     # hard cap on output tokens spent on one campaign draft
    AI_OUTPUT_TOKENS_BASE: int = 1500           # campaign-level fields + reasoning, per request
    AI_OUTPUT_TOKENS_PER_AD_GROUP: int = 800    # keywords, negatives and one responsive search ad
    AI_EXTRACT_MAX_OUTPUT_TOKENS: int = 3000    # answer budget of a services extraction (reasoning room is added on top)
    AI_LABEL_TOKENS_PER_KEYWORD: int = 70       # answer budget per keyword of a keyword-labelling request (+ AI_LABEL_BASE_TOKENS)
    AI_LABEL_BASE_TOKENS: int = 400
    AI_CHARS_PER_TOKEN: float = 3.3             # conservative: measured 3.4-3.9 chars/token for these prompts
    AI_TOKEN_SAFETY_MARGIN: float = 0.08        # keep this share of a per-minute limit unused

    # Email alerts (sent only when SMTP_HOST is set)
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "alerts@localhost"

    # Crawler
    CRAWLER_MAX_PAGES: int = 40
    CRAWLER_MAX_DEPTH: int = 2
    CRAWLER_TIMEOUT_SECONDS: float = 10.0
    # Quality-first research: read a few authoritative pages instead of many weak ones, and stop when the questions are answered
    RESEARCH_CLIENT_MAX_PAGES: int = 12       # client website pages per research run (about 5-12)
    RESEARCH_CLIENT_MIN_PAGES: int = 6        # never stop before this many client pages
    RESEARCH_MAX_COMPETITORS: int = 5         # competitors researched in depth (3-5)
    RESEARCH_COMPETITOR_MAX_PAGES: int = 3    # pages per competitor website (1-3)

    @field_validator("*", mode="before")
    @classmethod
    def _clean_strings(cls, v):
        """Trim whitespace and a single pair of wrapping quotes: `KEY = "abc" ` must behave like `KEY=abc`."""
        if isinstance(v, str):
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1].strip()
        return v

    @field_validator(*_ID_FIELDS, mode="after")
    @classmethod
    def _customer_ids(cls, v: str) -> str:
        """Google Ads customer IDs are 10 digits; `123-456-7890` and `1234567890` are the same ID. Invalid values are kept
        as typed (so `check-env` can name them) but never half-cleaned."""
        digits = re.sub(r"[\s-]", "", v or "")
        return digits if digits.isdigit() else v

    @field_validator("BOOTSTRAP_ADMIN_EMAIL", mode="after")
    @classmethod
    def _lower_email(cls, v: str) -> str:
        return v.lower()

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.APP_ENV == "production":
            problems = []
            if self.APP_SECRET_KEY.startswith("dev-") or len(self.APP_SECRET_KEY) < 32:
                problems.append("APP_SECRET_KEY must be a strong secret in production")
            if self.BETTER_AUTH_SECRET and (len(self.BETTER_AUTH_SECRET) < 32 or self.BETTER_AUTH_SECRET.startswith("dev-")):
                problems.append("BETTER_AUTH_SECRET must be a strong secret of at least 32 characters")
            if not self.SESSION_COOKIE_SECURE:
                problems.append("SESSION_COOKIE_SECURE must be true in production (HTTPS-only session cookie)")
            app_url = urlparse(self.APP_URL)
            if app_url.scheme != "https" or not app_url.hostname or app_url.hostname in ("localhost", "127.0.0.1", "::1"):
                problems.append("APP_URL must be the public https:// address of the app in production (it builds OAuth callbacks, email links and payment redirects)")
            if not self.TOKEN_ENCRYPTION_KEY:
                problems.append("TOKEN_ENCRYPTION_KEY (a Fernet key) is required in production: it encrypts the saved Google, OpenRouter and other credentials")
            else:
                try:
                    from cryptography.fernet import Fernet
                    Fernet(self.TOKEN_ENCRYPTION_KEY.encode())
                except Exception:  # noqa: BLE001 - never echo the key
                    problems.append("TOKEN_ENCRYPTION_KEY is not a valid Fernet key")
            origins = self.cors_origins
            if not origins or all(urlparse(o).hostname in ("localhost", "127.0.0.1", "::1") for o in origins):
                problems.append("CORS_ORIGINS must list the app's public origin in production (not only localhost)")
            db_host = urlparse(self.DATABASE_URL.replace("+psycopg", "")).hostname or ""
            if db_host in ("localhost", "127.0.0.1", "::1") or ":app@" in self.DATABASE_URL:
                problems.append("DATABASE_URL still points at the local development database (app:app / localhost); set the production database URL")
            if self.CELERY_TASK_ALWAYS_EAGER:
                problems.append("CELERY_TASK_ALWAYS_EAGER must be false in production (tasks belong on the Celery worker)")
            if problems:
                raise ValueError("; ".join(problems))
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def allowed_login_domains(self) -> list[str]:
        return [d.strip().lower() for d in self.ALLOWED_LOGIN_DOMAINS.split(",") if d.strip()]

    def public_summary(self) -> dict:
        """Safe, secret-free view of the configuration."""
        return {
            "app_env": self.APP_ENV,
            "google_ads_writes_enabled": self.GOOGLE_ADS_WRITES_ENABLED,
            "auto_negatives_mode": self.AUTO_NEGATIVES_MODE,
            "emergency_brake_write_mode": self.EMERGENCY_BRAKE_WRITE_MODE,
            "google_sign_in": bool(self.GOOGLE_CLIENT_ID and self.GOOGLE_CLIENT_SECRET),
            "payments_configured": bool(self.CREEM_API_KEY and self.CREEM_WEBHOOK_SECRET),
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings_override: dict = {}


def reset_settings_cache() -> None:
    get_settings.cache_clear()
    try:  # resolved integration credentials may embed environment fallbacks
        from app.services import integrations_service
        integrations_service._cache.clear()
    except Exception:  # noqa: BLE001 - not importable during early bootstrap
        pass

