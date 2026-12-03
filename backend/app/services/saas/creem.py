"""Creem (creem.io) API client and webhook signature check. No mock mode: without CREEM_API_KEY every call raises PaymentsNotConfigured.

Test keys (creem_test_...) talk to the sandbox (test-api.creem.io), live keys to api.creem.io; CREEM_API_BASE overrides both.
Webhooks are signed: header `creem-signature` = hex HMAC-SHA256(raw body, CREEM_WEBHOOK_SECRET).
"""
from __future__ import annotations

import hashlib
import hmac
import logging

import httpx

from app.core.config import get_settings
from app.core.errors import AppError

log = logging.getLogger("gaa.creem")
LIVE_BASE = "https://api.creem.io/v1"
TEST_BASE = "https://test-api.creem.io/v1"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class PaymentsNotConfigured(AppError):
    status_code = 503
    code = "payments_not_configured"


class CreemError(AppError):
    status_code = 502
    code = "payment_provider_error"


def configured() -> bool:
    s = get_settings()
    return bool(s.CREEM_API_KEY and s.CREEM_WEBHOOK_SECRET)


def mode() -> str:
    key = get_settings().CREEM_API_KEY
    return "not_configured" if not key else ("test" if key.startswith("creem_test_") else "live")


def base_url() -> str:
    s = get_settings()
    return (s.CREEM_API_BASE or (TEST_BASE if s.CREEM_API_KEY.startswith("creem_test_") else LIVE_BASE)).rstrip("/")


def _request(method: str, path: str, *, json: dict | None = None, params: dict | None = None) -> dict:
    key = get_settings().CREEM_API_KEY
    if not key:
        raise PaymentsNotConfigured("Payments are not configured yet (CREEM_API_KEY). Contact support.")
    try:
        r = httpx.request(method, f"{base_url()}{path}", json=json, params=params, timeout=TIMEOUT,
                          headers={"x-api-key": key, "Accept": "application/json"})
    except httpx.HTTPError as exc:
        log.warning("creem %s %s failed: %s", method, path, type(exc).__name__)
        raise CreemError("The payment provider could not be reached. Please retry in a moment.") from exc
    if r.status_code >= 400:
        try:
            body = r.json()
        except ValueError:
            body = {}
        msg = body.get("message") if isinstance(body, dict) else None
        if isinstance(msg, list):
            msg = "; ".join(str(m) for m in msg)
        log.warning("creem %s %s -> %s %s", method, path, r.status_code, str(msg)[:200])
        raise CreemError(f"The payment provider refused the request ({r.status_code}){': ' + str(msg)[:200] if msg else ''}",
                         details={"status": r.status_code})
    return r.json() if r.content else {}


# ------------------------------------------------------------------------------------------------ API
def create_checkout(*, product_id: str, request_id: str, success_url: str, email: str, metadata: dict) -> dict:
    return _request("POST", "/checkouts", json={"product_id": product_id, "request_id": request_id, "success_url": success_url,
                                                "customer": {"email": email}, "metadata": metadata})


def get_checkout(checkout_id: str) -> dict:
    return _request("GET", "/checkouts", params={"checkout_id": checkout_id})


def get_subscription(subscription_id: str) -> dict:
    return _request("GET", "/subscriptions", params={"subscription_id": subscription_id})


def cancel_subscription(subscription_id: str, *, immediate: bool = False) -> dict:
    return _request("POST", f"/subscriptions/{subscription_id}/cancel", json={"mode": "immediate" if immediate else "scheduled"})


def resume_subscription(subscription_id: str) -> dict:
    return _request("POST", f"/subscriptions/{subscription_id}/resume", json={})


def upgrade_subscription(subscription_id: str, product_id: str) -> dict:
    return _request("POST", f"/subscriptions/{subscription_id}/upgrade",
                    json={"product_id": product_id, "update_behavior": "proration-charge-immediately"})


def customer_portal(customer_id: str) -> str:
    out = _request("POST", "/customers/billing", json={"customer_id": customer_id})
    link = out.get("customer_portal_link")
    if not link:
        raise CreemError("The payment provider returned no customer portal link")
    return link


# ------------------------------------------------------------------------------------------------ webhooks
def verify_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = get_settings().CREEM_WEBHOOK_SECRET
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())
