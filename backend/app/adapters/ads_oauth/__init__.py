"""Token encryption (Fernet) and PKCE helpers used by the integrations service.

Secrets are encrypted at rest; only fingerprints are ever displayed.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import secrets

from cryptography.fernet import Fernet

from app.core.config import get_settings



GENERATE_HINT = 'python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"'


class EncryptionKeyError(RuntimeError):
    """TOKEN_ENCRYPTION_KEY cannot be used. The message is safe to show: it never contains the key."""


def encryption_key_problem() -> str | None:
    """Why credentials cannot be encrypted with the configured key, or None. Never falls back to another key when one is set:
    a set-but-invalid key has encrypted nothing, and silently using a different key would hide the misconfiguration."""
    s = get_settings()
    key = s.TOKEN_ENCRYPTION_KEY
    if not key:
        return "TOKEN_ENCRYPTION_KEY is required in production." if s.APP_ENV == "production" else None
    try:
        Fernet(key.encode())
    except (ValueError, TypeError, binascii.Error):
        return ("TOKEN_ENCRYPTION_KEY is set but is not a valid Fernet key: it must be 32 random bytes in URL-safe base64 "
                f"(44 characters, ending in '='). A hex string or a session secret does not work. Generate one with: {GENERATE_HINT} "
                "Put it in .env and restart the backend, worker and beat (bash scripts/create-env.sh repairs an invalid key).")
    return None


def _fernet() -> Fernet:
    s = get_settings()
    problem = encryption_key_problem()
    if problem:
        raise EncryptionKeyError(problem)
    key = s.TOKEN_ENCRYPTION_KEY or base64.urlsafe_b64encode(hashlib.sha256(("token-key|" + s.APP_SECRET_KEY).encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_token(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    return _fernet().decrypt(ciphertext.encode()).decode()


def new_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge
