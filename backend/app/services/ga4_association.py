"""GA4 property per Google Ads account: discovered through the Analytics Admin API with GA4's own OAuth consent (analytics.readonly),
suggested only from a verified Google Ads <-> GA4 link (properties/{id}/googleAdsLinks names the Ads customer ID), confirmed by the
team. A property is never guessed from the website domain or a G- measurement ID. GA4 is optional: Ads monitoring never needs it."""
from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationFailed
from app.models import GoogleAdsAccount, User
from app.services import integrations_service as isvc

ADMIN = "https://analyticsadmin.googleapis.com/v1beta"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"


def _credentials(db: Session) -> dict:
    vals = isvc.effective("ga4", isvc._row(db, "ga4"))
    ads = isvc.effective("google_ads", isvc._row(db, "google_ads"))
    vals.setdefault("client_id", ads.get("client_id", ""))  # the OAuth client is shared; the consent (refresh token) is GA4's own
    vals.setdefault("client_secret", ads.get("client_secret", ""))
    return vals


def discover(db: Session, *, http: httpx.Client | None = None) -> dict:
    """{status: not_connected | scope_missing | error | ok, message, properties: [{property, name, account, ads_customer_ids}]}.
    Read-only; nothing is saved."""
    vals = _credentials(db)
    if not vals.get("refresh_token") or not vals.get("client_id") or not vals.get("client_secret"):
        return {"status": "not_connected", "message": "GA4 not connected: connect Google Analytics (its own consent with the "
                "analytics.readonly scope) on the Integrations page. Google Ads monitoring works without it.", "properties": []}
    own = http is None
    client = http or httpx.Client(timeout=20)
    try:
        steps = isvc.Steps()
        token = isvc.refresh_access_token(vals, client, steps)
        if not token:
            f = steps.items[-1]
            return {"status": "not_connected" if steps.auth_expired else "error", "message": f"{f['detail']}. {f.get('hint', '')}".strip(),
                    "properties": []}
        granted = next((i.get("data", {}).get("scope", "") for i in steps.items if i["status"] == "PASSED"), "")
        if granted and SCOPE not in granted.split() and "https://www.googleapis.com/auth/analytics" not in granted.split():
            return {"status": "scope_missing", "message": "The Google consent for GA4 does not include the analytics.readonly scope. "
                    "Reconnect Google Analytics on the Integrations page and allow Analytics access.", "properties": []}
        h = {"Authorization": f"Bearer {token}"}
        try:
            r = client.get(f"{ADMIN}/accountSummaries", headers=h, params={"pageSize": 200})
        except httpx.HTTPError as exc:
            return {"status": "error", "message": f"Could not reach the Analytics Admin API: {type(exc).__name__}", "properties": []}
        if r.status_code == 403 and ("SERVICE_DISABLED" in r.text or "has not been used" in r.text or "is disabled" in r.text):
            return {"status": "api_disabled", "message": "The Google Analytics Admin API is disabled in the Google Cloud project of the OAuth "
                    "client. Enable analyticsadmin.googleapis.com (and analyticsdata.googleapis.com) there, then discover again. "
                    "This is a GA4 integration blocker only: Google Ads research and campaigns do not need GA4.", "properties": []}
        if r.status_code in (401, 403):
            insufficient = "insufficient" in r.text.lower() or "scope" in r.text.lower()
            return {"status": "scope_missing" if insufficient else "error", "message": isvc._http_error(r) + (
                ". Reconnect Google Analytics and allow Analytics access." if insufficient else
                ". Enable analyticsadmin.googleapis.com in the Google Cloud project of the OAuth client."), "properties": []}
        if r.status_code != 200:
            return {"status": "error", "message": isvc._http_error(r), "properties": []}
        props = [{"property": p.get("property", "").split("/")[-1], "name": p.get("displayName", ""), "account": a.get("displayName", ""),
                  "ads_customer_ids": [], "links_checked": False}
                 for a in r.json().get("accountSummaries", []) for p in a.get("propertySummaries", [])]
        for p in props:  # the verified link: GA4 lists the Google Ads customer IDs linked to the property
            try:
                lr = client.get(f"{ADMIN}/properties/{p['property']}/googleAdsLinks", headers=h, params={"pageSize": 200})
            except httpx.HTTPError:
                continue
            if lr.status_code == 200:
                p["ads_customer_ids"] = [str(x.get("customerId", "")).replace("-", "") for x in lr.json().get("googleAdsLinks", [])]
                p["links_checked"] = True
        return {"status": "ok", "message": "", "properties": props}
    finally:
        if own:
            client.close()


def _account(db: Session, customer_id: str) -> GoogleAdsAccount:
    a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == customer_id.replace("-", "").strip()))
    if not a:
        raise NotFound("Google Ads account not found")
    return a


def _current(a: GoogleAdsAccount) -> dict | None:
    if not a.ga4_property_id:
        return None
    return {"property": a.ga4_property_id, "name": a.ga4_property_name, "association": a.ga4_association}


def candidates(db: Session, customer_id: str, *, http: httpx.Client | None = None) -> dict:
    """The GA4 situation of one Ads account. status: confirmed | suggested | ambiguous | no_match | not_connected | scope_missing | error.
    Only properties whose verified Google Ads link names this customer ID are suggested; every other visible property is listed for a
    manual team choice, never auto-selected."""
    a = _account(db, customer_id)
    found = discover(db, http=http)
    base = {"customer_id": a.customer_id, "current": _current(a), "properties": found["properties"]}
    if found["status"] != "ok":
        return {**base, "status": "confirmed" if a.ga4_association == "CONFIRMED" else found["status"], "message": found["message"],
                "suggested": []}
    linked = [p for p in found["properties"] if a.customer_id in p["ads_customer_ids"]]
    if a.ga4_association == "CONFIRMED":
        return {**base, "status": "confirmed", "message": "", "suggested": linked}
    if len(linked) == 1:  # a verified Google Ads link in GA4: associated automatically, once (no manual step)
        p = linked[0]
        a.ga4_property_id, a.ga4_property_name, a.ga4_association = p["property"], p["name"], "VERIFIED_LINK"
        return {**base, "current": _current(a), "status": "linked", "suggested": linked,
                "message": f"GA4 property {p['name']} ({p['property']}) is linked to this Google Ads account in GA4 and was associated automatically."}
    if len(linked) > 1:
        return {**base, "status": "ambiguous", "suggested": linked,
                "message": f"{len(linked)} GA4 properties are linked to this Google Ads account. Choose the one to use."}
    if a.ga4_association in ("SUGGESTED_LINK", "VERIFIED_LINK"):  # the link it came from is gone
        a.ga4_property_id, a.ga4_property_name, a.ga4_association = "", "", ""
    return {**base, "current": _current(a), "status": "no_match", "suggested": [],
            "message": "No matching property: no GA4 property visible to the connected Google user is linked to this Google Ads account. "
                       "Link them in GA4 (Admin → Google Ads links) or choose a property manually."}


def confirm(db: Session, user: User, customer_id: str, property_id: str, *, http: httpx.Client | None = None) -> dict:
    """The team's choice. Only a property the connected Google user can actually see is accepted (no typed-in guesses)."""
    a = _account(db, customer_id)
    pid = (property_id or "").replace("properties/", "").strip()
    if not pid.isdigit():
        raise ValidationFailed("A GA4 property ID is numeric (a G- measurement ID is not a property ID).")
    found = discover(db, http=http)
    if found["status"] != "ok":
        raise ValidationFailed(found["message"])
    p = next((x for x in found["properties"] if x["property"] == pid), None)
    if not p:
        raise ValidationFailed(f"GA4 property {pid} is not visible to the connected Google user.")
    a.ga4_property_id, a.ga4_property_name, a.ga4_association, a.ga4_confirmed_by_id = p["property"], p["name"], "CONFIRMED", user.id
    return {"customer_id": a.customer_id, "current": _current(a), "linked_in_ga4": a.customer_id in p["ads_customer_ids"]}


def clear(db: Session, customer_id: str) -> dict:
    a = _account(db, customer_id)
    a.ga4_property_id, a.ga4_property_name, a.ga4_association, a.ga4_confirmed_by_id = "", "", "", None
    return {"customer_id": a.customer_id, "current": None}


# ------------------------------------------------------------------------------------------------ one discovery for every account
def _eligible_accounts(db: Session) -> list[GoogleAdsAccount]:
    from app.services import account_monitoring
    return [a for a in db.scalars(select(GoogleAdsAccount).where(GoogleAdsAccount.is_manager.is_(False)).order_by(
        GoogleAdsAccount.descriptive_name, GoogleAdsAccount.customer_id)) if account_monitoring.eligibility(a)[0] or a.ga4_property_id]


def discover_all(db: Session, *, http: httpx.Client | None = None) -> dict:
    """Discover every accessible GA4 property and its Google Ads links once; associate each advertiser with a single verified link
    automatically (a team's confirmed choice is never replaced); keep the snapshot for the coverage list. Read-only toward Google."""
    from app.core import clock
    found = discover(db, http=http)
    snap = {"at": clock.now().isoformat(), "status": found["status"], "message": found["message"],
            "properties": [{k: p[k] for k in ("property", "name", "account", "ads_customer_ids", "links_checked")} for p in found["properties"]]}
    row = isvc._row(db, "ga4", create=True)
    row.discovered = {**(row.discovered or {}), "ga4_discovery": snap}
    if found["status"] == "ok":
        for a in _eligible_accounts(db):
            if a.ga4_association == "CONFIRMED":
                continue
            linked = [p for p in found["properties"] if a.customer_id in p["ads_customer_ids"]]
            if len(linked) == 1:
                a.ga4_property_id, a.ga4_property_name, a.ga4_association = linked[0]["property"], linked[0]["name"], "VERIFIED_LINK"
            elif a.ga4_association in ("SUGGESTED_LINK", "VERIFIED_LINK"):
                a.ga4_property_id, a.ga4_property_name, a.ga4_association = "", "", ""
    db.flush()
    return coverage(db)


def coverage(db: Session) -> dict:
    """Per advertiser: associated (verified link or team choice), ambiguous (choose once), no matching property, or GA4 not connected.
    From the stored associations and the last discovery; nothing is called."""
    row = isvc._row(db, "ga4")
    snap = ((row.discovered or {}) if row else {}).get("ga4_discovery") or {}
    connected = bool(_credentials(db).get("refresh_token"))  # GA4's own consent (the same check discovery uses)
    props = snap.get("properties") or []
    rows = []
    for a in _eligible_accounts(db):
        linked = [p for p in props if a.customer_id in (p.get("ads_customer_ids") or [])]
        if a.ga4_property_id:
            state = "confirmed" if a.ga4_association == "CONFIRMED" else "linked"
            why = "chosen by the team" if state == "confirmed" else "verified Google Ads link in GA4"
        elif not connected:
            state, why = "not_connected", "GA4 is not connected"
        elif not snap:
            state, why = "not_discovered", "Run Discover properties once"
        elif snap.get("status") != "ok":
            state, why = snap.get("status") or "error", snap.get("message") or ""
        elif len(linked) > 1:
            state, why = "ambiguous", f"{len(linked)} properties are linked to this account: choose one (once)"
        else:
            state, why = "no_match", ("No property visible to the connected Google user is linked to this account: link them in GA4 "
                                      "(Admin > Google Ads links) or give the user access to the client's property")
        rows.append({"customer_id": a.customer_id, "name": a.descriptive_name, "client_id": a.client_id, "state": state, "reason": why,
                     "property": _current(a), "candidates": linked if state == "ambiguous" else []})
    counts: dict = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {"connected": connected, "discovered_at": snap.get("at"), "discovery_status": snap.get("status"), "discovery_message": snap.get("message"),
            "properties": len(props), "accounts": rows, "counts": counts}


def property_for(db: Session, account: GoogleAdsAccount | None) -> dict:
    """The GA4 property for an advertiser (used when a client is selected), or why there is none. GA4 is optional."""
    if account is None:
        return {"status": "no_account", "property": None, "reason": "No Google Ads account resolved for this client"}
    if account.ga4_property_id:
        return {"status": "confirmed" if account.ga4_association == "CONFIRMED" else "linked", "property": _current(account), "reason": ""}
    cov = next((r for r in coverage(db)["accounts"] if r["customer_id"] == account.customer_id), None)
    return {"status": cov["state"] if cov else "no_match", "property": None, "reason": cov["reason"] if cov else "No GA4 property associated"}
