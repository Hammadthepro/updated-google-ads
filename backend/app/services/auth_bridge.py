"""Authenticate API requests with the Better Auth session (the Node service in /auth issues it; this module only verifies it).

The browser holds one cookie, `gaa.session_token` (`__Secure-gaa.session_token` over HTTPS), set by Better Auth:
    urlencode(<token> "." base64(HMAC-SHA256(secret, <token>)))
We check the signature with the shared secret, then the token against auth_sessions (expiry) and the user (active, workspace not
suspended). Every request reads the database, so a sign-out, suspension or password reset takes effect immediately.

CSRF: Better Auth's cookies are SameSite=Lax, and state-changing API requests must come from a trusted Origin (checked here).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tenancy
from app.core.config import get_settings
from app.core.errors import Forbidden, Unauthorized
from app.models import AuthSession, User, Workspace

COOKIE_NAMES = ("__Secure-gaa.session_token", "gaa.session_token")
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def auth_secret() -> str:
    s = get_settings()
    return s.BETTER_AUTH_SECRET or s.APP_SECRET_KEY


def sign(token: str, secret: str | None = None) -> str:
    """The cookie value Better Auth sets for `token` (used by tests and the CLI; the browser always gets it from Better Auth)."""
    mac = hmac.new((secret or auth_secret()).encode(), token.encode(), hashlib.sha256).digest()
    return f"{token}.{base64.b64encode(mac).decode()}"


def verify_cookie(raw: str | None, secret: str | None = None) -> str | None:
    """The session token if the cookie's signature is valid, else None."""
    if not raw:
        return None
    value = unquote(raw)
    token, sep, signature = value.rpartition(".")
    if not sep or not token or not signature:
        return None
    expected = sign(token, secret).rpartition(".")[2]
    return token if hmac.compare_digest(expected, signature) else None


def session_cookie(cookies: dict[str, str]) -> str | None:
    return next((cookies[n] for n in COOKIE_NAMES if cookies.get(n)), None)


def resolve(db: Session, raw_cookie: str | None) -> tuple[User, AuthSession]:
    """(user, session) for a valid, unexpired session of an active user, else Unauthorized / Forbidden."""
    token = verify_cookie(raw_cookie)
    if not token:
        raise Unauthorized("Not signed in")
    now = datetime.now(timezone.utc)
    with tenancy.unscoped():  # the user's workspace is what we are about to find out
        row = db.execute(select(AuthSession, User).join(User, User.id == AuthSession.user_id)
                         .where(AuthSession.token == token)).first()
        if row is None:
            raise Unauthorized("Session expired")
        sess, user = row
        if sess.expires_at.replace(tzinfo=sess.expires_at.tzinfo or timezone.utc) <= now:
            raise Unauthorized("Session expired")
        if not user.is_active:
            raise Unauthorized("This account is suspended" + (f": {user.suspended_reason}" if user.suspended_reason else ""))
        if user.workspace_id:
            ws = db.get(Workspace, user.workspace_id)
            if ws is not None and ws.status == "SUSPENDED":
                raise Forbidden("This workspace is suspended" + (f": {ws.suspended_reason}" if ws.suspended_reason else ""),
                                details={"reason": "workspace_suspended"})
        if user.last_login_at is None or user.last_login_at < sess.created_at:
            user.last_login_at = sess.created_at
            db.commit()
    return user, sess


def _origin(value: str | None) -> str | None:
    if not value:
        return None
    p = urlsplit(value)
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else None


def trusted_origins() -> set[str]:
    s = get_settings()
    return {o.rstrip("/") for o in [*s.cors_origins, s.APP_URL] if o}


def check_origin(method: str, headers) -> None:
    """Reject cross-site state-changing requests. Browsers send Origin on every non-GET fetch; when it is missing (a non-browser
    client), Sec-Fetch-Site must not say cross-site."""
    if method not in UNSAFE_METHODS:
        return
    origin = _origin(headers.get("origin")) or _origin(headers.get("referer"))
    if origin is None:
        if (headers.get("sec-fetch-site") or "same-origin") not in ("same-origin", "none"):
            raise Forbidden("Cross-site request refused")
        return
    if origin.rstrip("/") not in trusted_origins():
        raise Forbidden("Request origin is not trusted")


def revoke_user_sessions(db: Session, user_id: str) -> int:
    """Sign a user out everywhere (suspension, role removal)."""
    with tenancy.unscoped():
        rows = list(db.scalars(select(AuthSession).where(AuthSession.user_id == user_id)))
        for r in rows:
            db.delete(r)
    return len(rows)
