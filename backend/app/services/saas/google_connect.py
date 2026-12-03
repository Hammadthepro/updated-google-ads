"""A customer workspace connects ITS OWN Google Ads, GA4 and Search Console (each optional, each its own consent and scope).

Separate from signing in with Google: sign-in asks only for openid/email/profile (Better Auth). Here each product is a separate
OAuth consent through the company's OAuth client; the refresh token is stored encrypted on the workspace's own integration row.
The callback URL is the existing /api/v1/integrations/google/callback; `oauth_states.provider` marks these flows with "ws:".
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ads_oauth import encrypt_token, new_pkce
from app.core import tenancy
from app.core.errors import NotFound, ValidationFailed
from app.models import OAuthState, User, Workspace
from app.services import activity, auth_service, mcc_service
from app.services import integrations_service as svc

PRODUCTS = {
    "google_ads": {"label": "Google Ads", "select": "account", "help": "Choose the manager (MCC) or advertiser account to work with."},
    "ga4": {"label": "Google Analytics 4", "select": "property", "help": "Choose the GA4 property of the website."},
    "search_console": {"label": "Google Search Console", "select": "site", "help": "Choose the verified Search Console site."},
}
STATE_PREFIX = "ws:"
RETURN_PATH = "/integrations/google"


def _product(name: str) -> str:
    if name not in PRODUCTS:
        raise NotFound("Unknown Google product")
    return name


def _selection(db: Session, provider: str) -> str:
    vals = svc.effective(provider, svc._row(db, provider))
    if provider == "google_ads":
        return mcc_service.effective_manager(db)["customer_id"] or ""
    return str(vals.get("property_id" if provider == "ga4" else "site_url") or "")


def status(db: Session, user: User) -> dict:
    """Per product: connected (refresh token stored), selection, last test result and its error (if any)."""
    auth_service.require(user, "google.connect")
    client_ready = bool(svc._platform_google_client().get("client_id"))
    out = []
    for name, spec in PRODUCTS.items():
        row = svc._row(db, name)
        connected = bool(svc._secrets(row).get("refresh_token")) if row else False
        state = ("not_connected" if not connected else "error" if row.last_test_ok is False else
                 "needs_selection" if not _selection(db, name) else "connected")
        out.append({"provider": name, "label": spec["label"], "selects": spec["select"], "help": spec["help"], "state": state,
                    "connected": connected, "selected": _selection(db, name) if connected else "",
                    "error": (row.last_error or "") if row and row.last_test_ok is False else "",
                    "reauthorize": bool(row and row.status == "AUTHORIZATION_EXPIRED"),
                    "last_checked_at": row.last_test_at.isoformat() if row and row.last_test_at else None,
                    "scopes": svc.GOOGLE_SCOPES[name]})
    return {"oauth_client_configured": client_ready, "products": out}


def start(db: Session, user: User, provider: str, origin: str = "") -> dict:
    auth_service.require(user, "google.connect")
    _product(provider)
    client = svc._platform_google_client()
    if not client.get("client_id") or not client.get("client_secret"):
        raise ValidationFailed("Google connections are not available yet: the platform's Google OAuth client is not configured. Contact support.")
    scopes = sorted(set(svc.GOOGLE_SCOPES[provider]) | {"openid", "email"})
    redirect_uri, _ = svc.oauth_redirect_uri(origin)
    verifier, challenge = new_pkce()
    state = secrets.token_urlsafe(32)
    url = svc.build_authorization_url(client_id=client["client_id"], redirect_uri=redirect_uri, scopes=scopes, state=state,
                                      code_challenge=challenge)
    db.add(OAuthState(state_hash=hashlib.sha256(state.encode()).hexdigest(), provider=STATE_PREFIX + provider,
                      verifier_ciphertext=encrypt_token(verifier), user_id=user.id, redirect_uri=redirect_uri,
                      expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
    activity.log(db, "google.connect_started", actor=user, entity="integration", entity_id=provider)
    db.commit()
    return {"authorization_url": url}


def is_workspace_state(db: Session, state: str) -> bool:
    row = db.scalar(select(OAuthState.provider).where(OAuthState.state_hash == hashlib.sha256((state or "").encode()).hexdigest()))
    return bool(row and row.startswith(STATE_PREFIX))


def callback(db: Session, user: User, state: str, code: str) -> str:
    """Exchange the code (single-use state, PKCE, same user) and store the token on the workspace in scope. Returns the provider."""
    auth_service.require(user, "google.connect")
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == hashlib.sha256(state.encode()).hexdigest()))
    provider = row.provider[len(STATE_PREFIX):] if row and row.provider.startswith(STATE_PREFIX) else ""
    _product(provider)
    row.provider = provider  # the shared exchange (state checks, PKCE, granted-scope check, encrypted save) runs unchanged
    out = svc.oauth_callback(db, state, code, user.id)
    if provider not in out["saved"]:
        raise ValidationFailed(f"The {PRODUCTS[provider]['label']} permission was not granted")
    svc.set_enabled(db, provider, True, user.id)
    activity.log(db, "google.connected", actor=user, entity="integration", entity_id=provider, details={"scopes": out["granted_scopes"]})
    _mark_onboarding(db, provider, "done")
    db.commit()
    svc.invalidate()
    return provider


def options(db: Session, user: User, provider: str) -> dict:
    """What can be selected, read live from Google with the workspace's token."""
    auth_service.require(user, "google.connect")
    _product(provider)
    if provider == "google_ads":
        items = mcc_service.manager_candidates(db)["candidates"]
        return {"provider": provider, "items": [
            {"value": i["customer_id"], "label": f"{i.get('descriptive_name') or 'Account'} ({i['customer_id_display']})",
             "kind": "manager" if i.get("is_manager") else "advertiser", "selectable": i["status"] == "ENABLED" and not i["error"],
             "note": i["note"]} for i in items]}
    found = svc.options(db, provider)
    if provider == "ga4":
        items = [{"value": p["property"], "label": f"{p['name']} ({p['property']})", "kind": p.get("account", ""), "selectable": True}
                 for p in found["properties"]]
    else:
        items = [{"value": s["site"], "label": s["site"], "kind": s["permission"], "selectable": True} for s in found["sites"]]
    return {"provider": provider, "items": items, "error": found.get("error")}


def choose(db: Session, user: User, provider: str, value: str) -> dict:
    auth_service.require(user, "google.connect")
    _product(provider)
    value = (value or "").strip()
    if not value or not any(i["value"] == value and i["selectable"] for i in options(db, user, provider)["items"]):
        raise ValidationFailed("Choose one of the listed items (it must be accessible to the connected Google user)")
    if provider == "google_ads":
        ws = mcc_service.default_workspace(db)
        info = next(i for i in mcc_service.manager_candidates(db)["candidates"] if i["customer_id"] == value)
        ws.google_ads_manager_customer_id, ws.google_ads_manager_name = value, info.get("descriptive_name") or ""
        ws.discovery_status, ws.discovery_message = "NEVER_RUN", ""
        db.flush()
        svc.invalidate()
        mcc_service.discover(db, None)  # the accounts under it (or just this advertiser account) become this workspace's accounts
    else:
        svc.save(db, provider, settings={"property_id" if provider == "ga4" else "site_url": value}, secrets=None, user_id=user.id)
    svc.test_connection(db, provider, user_id=user.id)
    activity.log(db, "google.selected", actor=user, entity="integration", entity_id=provider, details={"value": value})
    db.commit()
    svc.invalidate()
    return status(db, user)


def disconnect(db: Session, user: User, provider: str) -> dict:
    """Forget the workspace's token for this product (other products stay connected). Access can also be removed in the Google account."""
    auth_service.require(user, "google.connect")
    _product(provider)
    svc.disconnect(db, provider, user.id)
    _mark_onboarding(db, provider, "pending")
    activity.log(db, "google.disconnected", actor=user, entity="integration", entity_id=provider)
    db.commit()
    svc.invalidate()
    return status(db, user)


def _mark_onboarding(db: Session, provider: str, state: str) -> None:
    ws = db.get(Workspace, tenancy.effective(db))
    if ws is None:
        return
    from sqlalchemy.orm.attributes import flag_modified
    ws.onboarding = {**(ws.onboarding or {}), provider: state}
    flag_modified(ws, "onboarding")
