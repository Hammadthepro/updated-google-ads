"""Set up a workspace's Google connections from the grant its owner gave at "Continue with Google".

The auth service keeps the Google tokens Better Auth received at sign-in (identity + Ads + Analytics + Search Console, offline). This
module reads them over the internal API and stores each granted product through the same encrypted path the OAuth callback uses, so
the user never sees a second consent. Lazy and idempotent: it runs from the connections status call and is skipped until the grant
changes (`workspace.onboarding["google_signin_grant"]` holds the grant's `updated_at`). It never raises into the caller.
"""
from __future__ import annotations

import logging
import re

import httpx
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core import tenancy
from app.core.config import get_settings
from app.models import User, Workspace
from app.services import auth_service
from app.services import integrations_service as svc
from app.services.saas import google_connect as gc
from app.services.saas.internal_token import headers

log = logging.getLogger("gaa.google_signin_import")
MARKER = "google_signin_grant"
TIMEOUT = 5.0


def _client() -> httpx.Client:
    """The HTTP client for every call this import makes (Google test requests, auth service). Replaced in tests."""
    return httpx.Client(timeout=20)


def fetch_grant(user_id: str) -> dict | None:
    """The user's Google grant from the auth service, or None (no Google account, service unreachable, bad answer)."""
    url = get_settings().AUTH_INTERNAL_URL.rstrip("/") + "/internal/google-grant"
    try:
        r = httpx.get(url, params={"user_id": user_id}, headers=headers(), timeout=TIMEOUT)
        data = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError) as exc:
        log.info("google grant not fetched: %s", type(exc).__name__)
        return None
    return data if data.get("found") else None


def _granted(grant: dict) -> set[str]:
    return set(re.split(r"[\s,]+", grant.get("scope") or "")) - {""}


def import_grant(db: Session, user: User, http: httpx.Client | None = None) -> dict:
    """Import what the sign-in grant covers. Returns {"imported": [providers], "auto_selected": [providers]}; empty when nothing happened."""
    result: dict = {"imported": [], "auto_selected": []}
    try:
        _run(db, user, result, http)
    except Exception as exc:  # noqa: BLE001 - the status call must always answer
        log.warning("google sign-in import failed: %s", type(exc).__name__)
        db.rollback()
        return {"imported": [], "auto_selected": []}
    return result


def _run(db: Session, user: User, result: dict, http: httpx.Client | None) -> None:
    ws = db.get(Workspace, tenancy.effective(db))
    if ws is None or ws.id == tenancy.platform_workspace_id(db) or not auth_service.has_permission(user, "google.connect"):
        return
    grant = fetch_grant(user.id)
    if not grant or (ws.onboarding or {}).get(MARKER) == grant.get("updated_at"):
        return
    own = http is None
    client = http or _client()
    try:
        if grant.get("refresh_token"):
            granted = _granted(grant)
            for provider in gc.PRODUCTS:
                if not set(svc.GOOGLE_SCOPES[provider]) <= granted or _connected(db, provider):
                    continue
                try:
                    _import_product(db, user, provider, grant, client, result)
                except Exception as exc:  # noqa: BLE001 - one product failing must not block the others
                    log.warning("google sign-in import: %s failed: %s", provider, type(exc).__name__)
                    db.rollback()
        ws = db.get(Workspace, ws.id)
        ws.onboarding = {**(ws.onboarding or {}), MARKER: grant.get("updated_at")}
        flag_modified(ws, "onboarding")
        db.commit()
        svc.invalidate()
    finally:
        if own:
            client.close()


def _connected(db: Session, provider: str) -> bool:
    row = svc._row(db, provider)
    return bool(row and svc._secrets(row).get("refresh_token"))


def _import_product(db: Session, user: User, provider: str, grant: dict, http: httpx.Client, result: dict) -> None:
    svc.save(db, provider, settings=None, secrets={"refresh_token": grant["refresh_token"]}, user_id=user.id)
    svc._row(db, provider).scopes = svc.GOOGLE_SCOPES[provider]
    db.commit()
    svc.invalidate()
    result["imported"].append(provider)
    if not gc.activate(db, user, provider, sorted(_granted(grant)), http=http):
        db.commit()
        return
    items = [i for i in gc.options(db, user, provider, http=http).get("items", []) if i["selectable"]]
    if len(items) == 1:  # exactly one choice: no picker needed
        gc.apply_selection(db, user, provider, items[0]["value"], http=http)
        result["auto_selected"].append(provider)
    db.commit()
    svc.invalidate()
