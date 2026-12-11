"""FastAPI application factory."""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import defaultdict

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.adapters.base import AdapterError
from app.adapters.ads_oauth import EncryptionKeyError, encryption_key_problem
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.db.session import session_scope
from app.services.activity import ip_var, request_id_var

log = logging.getLogger("gaa.api")


class RateLimiter:
    """Fixed-window limiter. Uses Redis when reachable, otherwise per-process memory."""

    def __init__(self, limit: int = 300, window: int = 60):
        self.limit, self.window = limit, window
        self.mem: dict[str, list] = defaultdict(lambda: [0, 0.0])
        self.redis = None
        try:
            import redis
            r = redis.Redis.from_url(get_settings().REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
            r.ping()
            self.redis = r
        except Exception:  # noqa: BLE001
            self.redis = None

    def hit(self, key: str, limit: int | None = None) -> bool:
        limit = limit or self.limit
        bucket = int(time.time() // self.window)
        if self.redis is not None:
            try:
                k = f"rl:{key}:{bucket}"
                n = self.redis.incr(k)
                if n == 1:
                    self.redis.expire(k, self.window)
                return n <= limit
            except Exception:  # noqa: BLE001
                pass
        slot = self.mem[key]
        if slot[1] != bucket:
            slot[0], slot[1] = 0, bucket
        slot[0] += 1
        return slot[0] <= limit


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.LOG_LEVEL)
    if (key_problem := encryption_key_problem()):
        log.error("CONFIGURATION: %s", key_problem)
    app = FastAPI(title="Auto Ads Pilot API", version="1.0.0",
                  docs_url="/api/docs" if s.APP_ENV != "production" else None, openapi_url="/api/openapi.json" if s.APP_ENV != "production" else None)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Content-Type"])
    limiter = RateLimiter(limit=s.RATE_LIMIT_PER_MINUTE)
    app.state.limiter = limiter

    @app.middleware("http")
    async def security(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        request_id_var.set(rid)
        ip = request.client.host if request.client else ""
        ip_var.set(ip)
        # sign-in itself is rate limited by the auth service; here the strict limit covers checkout and OAuth starts
        strict = request.method == "POST" and request.url.path.rstrip("/").endswith(("/billing/checkout", "/connect/start"))
        if not limiter.hit(f"{'auth' if strict else 'api'}:{ip}", s.AUTH_RATE_LIMIT_PER_MINUTE if strict else None):
            return JSONResponse({"error": {"code": "rate_limited", "message": "Too many requests"}}, status_code=429)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
        if s.SESSION_COOKIE_SECURE:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, "details": exc.details}}, status_code=exc.status_code)

    _ADAPTER_HTTP = {
        "auth_failure": (424, "authorization_failed", "The external service rejected the saved credentials. Reconnect it on the Integrations page, then retry."),
        "permission_denied": (424, "permission_denied", "The connected account is not allowed to do this. Check access on the Integrations page."),
        "rate_limited": (429, "rate_limited", "The external service is rate limiting requests. Please retry in a few minutes."),
        "timeout": (504, "upstream_timeout", "The external service did not answer in time. Please retry."),
        "outage": (503, "upstream_unavailable", "The external service is temporarily unavailable. Please retry shortly."),
        "not_found": (404, "upstream_not_found", "The external service could not find what was requested."),
        "writes_disabled": (423, "writes_disabled", "Real Google Ads writes are disabled."),
    }

    @app.exception_handler(AdapterError)
    async def adapter_error(_: Request, exc: AdapterError):
        """Safe message for users; the technical detail stays in the backend log. Previously retrieved data is preserved in the database."""
        from app.services import integration_errors as ie
        log.warning("adapter error: %s", ie.scrub(json.dumps(exc.to_dict(), default=str))[:2000])
        status, code, generic = _ADAPTER_HTTP.get(exc.kind, (502, "upstream_error", "The external service returned an error. Please retry; if it persists check the Integrations page."))
        # An adapter message written for people (details.safe_message) says what actually went wrong; before, every failure of a kind got the
        # same generic sentence, which hid the real cause (e.g. "the OAuth client was not found"). Other adapter messages can carry raw vendor
        # text, so they stay in the log and the generic sentence is shown; the category and action below are always safe (fixed vocabulary).
        message = (ie.scrub(exc.message or "") if exc.details.get("safe_message") else "") or generic
        category = ie.describe(ie.for_adapter_error(exc.kind, exc.message or "", exc.details))
        return JSONResponse({"error": {"code": code, "message": message, "details": {"adapter": exc.adapter, "kind": exc.kind, "retryable": exc.retryable,
                                                                                    "category": category["code"], "category_label": category["label"],
                                                                                    "action": category["action"]}}},
                            status_code=status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse({"error": {"code": "invalid_request", "message": "Invalid request",
                                       "details": {"errors": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()][:20]}}},
                            status_code=422)

    from sqlalchemy.exc import InterfaceError as _DBInterfaceError
    from sqlalchemy.exc import OperationalError as _DBOperationalError
    from sqlalchemy.exc import ProgrammingError as _DBProgrammingError

    @app.exception_handler(_DBOperationalError)
    @app.exception_handler(_DBInterfaceError)
    async def database_unavailable(_: Request, exc: Exception):
        """The database cannot be reached or refused the login (wrong DATABASE_URL / password, server down, network). Before, this was a
        bare "Internal error"; the driver message can contain the host and user, so it goes to the log only (password-free)."""
        from app.services.integration_errors import scrub
        log.error("database unavailable: %s", scrub(str(getattr(exc, "orig", exc)))[:500])
        return JSONResponse({"error": {"code": "database_unavailable",
                                       "message": "The application database cannot be reached or refused the connection. Check DATABASE_URL "
                                                  "(COMPOSE_DATABASE_URL in Docker), the database password and that the database server is running; "
                                                  "GET /readyz shows the database check.",
                                       "request_id": request_id_var.get()}}, status_code=503)

    @app.exception_handler(_DBProgrammingError)
    async def database_schema(_: Request, exc: _DBProgrammingError):
        """A missing table or column means the database is behind the code (migrations not applied)."""
        orig = type(getattr(exc, "orig", None)).__name__
        if orig in ("UndefinedTable", "UndefinedColumn"):
            log.error("database schema behind the code: %s", str(getattr(exc, "orig", exc)).splitlines()[0][:300])
            return JSONResponse({"error": {"code": "database_schema_outdated",
                                           "message": "The database schema is older than this version of the application (a table or column is "
                                                      "missing). Run `alembic upgrade head` (the backend container does it on start); "
                                                      "`python -m app.cli db-status` shows the pending migrations.",
                                           "request_id": request_id_var.get()}}, status_code=503)
        log.exception("Unhandled database error")
        return JSONResponse({"error": {"code": "internal_error", "message": "Internal error", "request_id": request_id_var.get()}}, status_code=500)

    @app.exception_handler(EncryptionKeyError)
    async def encryption_key(_: Request, exc: EncryptionKeyError):
        """TOKEN_ENCRYPTION_KEY is unusable (e.g. not a Fernet key): a configuration problem, never a bare 500."""
        log.error("credential encryption unavailable: %s", exc)
        return JSONResponse({"error": {"code": "encryption_key_invalid", "message": str(exc), "request_id": request_id_var.get()}},
                            status_code=503)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("Unhandled error")
        return JSONResponse({"error": {"code": "internal_error", "message": "Internal error", "request_id": request_id_var.get()}},
                            status_code=500)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz():
        from app.db.status import schema_status
        checks, schema_ok = {}, False
        try:
            with session_scope() as db:
                db.execute(text("select 1"))
                checks["database"] = "ok"
                st = schema_status(db)
            schema_ok = st["state"] == "ok"
            checks["schema"] = (f"ok ({st['current']})" if schema_ok else
                                "not initialised: run `alembic upgrade head`" if st["state"] == "not_initialised" else
                                f"{st['state']}: database at {st['current']}, code at {st['head']}"
                                + (f" ({len(st['pending'])} pending migration(s); run `alembic upgrade head`)" if st["pending"] else ""))
        except Exception as exc:  # noqa: BLE001 - the class only: a driver message can contain the connection string
            checks.setdefault("database", f"error: {type(exc).__name__}")
            checks.setdefault("schema", "unknown")
        try:  # Redis is the Celery broker; the API itself keeps working without it (in-memory rate limiting), so it never blocks ready
            checks["redis"] = "ok" if limiter.redis is not None and limiter.redis.ping() else "unavailable (in-memory rate limiting)"
        except Exception:  # noqa: BLE001
            checks["redis"] = "unavailable (in-memory rate limiting)"
        # Reported, not blocking: the app runs, but saving credentials is refused until the key is fixed
        problem = encryption_key_problem()
        checks["encryption_key"] = ("ok" if get_settings().TOKEN_ENCRYPTION_KEY else "derived from APP_SECRET_KEY") if not problem else \
            "invalid: TOKEN_ENCRYPTION_KEY is not a valid Fernet key (saving credentials is refused; run check-env)"
        ok = checks["database"] == "ok" and schema_ok
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503)

    from app.api.routers import (account, admin, agent, ai_config, auth_users, billing, core, google_connect, integrations, internal, mcc, onboarding,
                                 ops, profiles, workflow)
    for r in (auth_users.router, account.router, billing.router, google_connect.router, admin.router, core.router, workflow.router,
              ops.router, integrations.router, profiles.router, mcc.router, agent.router, ai_config.router, onboarding.router):
        app.include_router(r, prefix="/api/v1")
    app.include_router(internal.router)  # service-to-service only: not under /api (nginx never routes it), hidden from the docs
    return app


app = create_app()
