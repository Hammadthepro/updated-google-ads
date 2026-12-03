"""Service-to-service token shared with the auth service (never reachable from the internet: internal routes sit outside /api/).

Both services derive it from the same secret they already share for the session cookie, so nothing new has to be configured.
"""
from __future__ import annotations

import hashlib
import hmac

from app.core.errors import Unauthorized
from app.services.auth_bridge import auth_secret

HEADER = "X-Countersign-Internal"
_MESSAGE = b"countersign-internal-v1"


def internal_token() -> str:
    return hmac.new(auth_secret().encode(), _MESSAGE, hashlib.sha256).hexdigest()


def require_internal(presented: str | None) -> None:
    """Constant-time check of the header value; missing or wrong -> 401."""
    if not presented or not hmac.compare_digest(presented.encode(), internal_token().encode()):
        raise Unauthorized("Internal token required")


def headers() -> dict[str, str]:
    return {HEADER: internal_token()}
