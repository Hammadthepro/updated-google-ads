"""Website-first onboarding: one mandatory field (the website URL); the agent researches the rest, the team reviews and confirms.

Research uses only what the app can verify:
  * the website itself (crawler_service: pages, schema.org data, tel:/mailto: links, forms, Google tags, links to Google Maps),
  * Google Places, only when that integration is configured and the place's website is the SAME host (otherwise it is someone else),
  * the Main AI, only to read services / selling points / areas out of the crawled pages (labelled as AI extraction, never "verified").

Every field gets a status:
  verified            – two independent sources agree (e.g. website + Google Places), or the value is read directly from the page source
                        (a tag ID present in the HTML),
  needs_verification  – found in one source; a person should check it,
  not_found           – nothing reliable was found. Nothing is guessed: no lead form, thank-you page, tag or tracking is assumed just
                        because the business has a website.

The team then edits, adds, removes and confirms. Confirming creates the client through the existing client-profile validation (the same
rules as the manual form) and stores every field's source and verification on the business (Business.field_provenance), so later audits,
research, campaigns and monitoring reuse the verified profile.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters import registry
from app.core import clock, tenancy
from app.adapters.base import AdapterError
from app.core.errors import AppError, Conflict, IntegrationNotConfigured, NotFound, ValidationFailed
from app.core.util import normalize_term
from app.models import Business, Client, OnboardingSession, User
from app.services import activity, auth_service, client_profile

log = logging.getLogger(__name__)

SCALAR = ("name", "category", "phone", "email", "lead_form_url", "thank_you_url", "gtm_id", "gbp_url", "address")
LISTS = ("services", "selling_points", "service_areas")
FIELDS = ("website", *SCALAR, *LISTS)
LABELS = {"website": "Website", "name": "Business name", "category": "Business category", "phone": "Business phone", "email": "Business email",
          "lead_form_url": "Lead form page", "thank_you_url": "Thank-you / conversion page", "gtm_id": "Google tag / GTM ID",
          "gbp_url": "Google Business Profile", "address": "Business address", "services": "Services and products",
          "selling_points": "Key selling points", "service_areas": "Service areas (cities and ZIP codes)"}
VERIFIED, NEEDS, NOT_FOUND = "verified", "needs_verification", "not_found"
GENERIC_TYPES = {"localbusiness", "organization", "thing", "website", "webpage", "corporation", "professionalservice", "place"}
NON_SERVICE_NAV = {"home", "contact", "contact us", "about", "about us", "blog", "news", "reviews", "testimonials", "careers", "jobs", "faq",
                   "faqs", "privacy", "terms", "gallery", "team", "our team", "locations", "service areas", "book now", "get a quote", "financing",
                   "coupons", "specials", "login", "sitemap"}
LEAD_WORDS = ("contact", "quote", "estimate", "book", "schedule", "appointment", "consult", "request", "get-started", "free")
CLAIM_WORDS = ("licensed", "insured", "bonded", "certified", "family owned", "family-owned", "since 19", "since 20", "years of experience",
               "warranty", "guarantee", "free estimate", "free consultation", "same-day", "same day", "24/7", "24 hour", "no fee unless",
               "award", "accredited", "upfront pricing", "satisfaction")
US_STATES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN "
             "TX UT VT VA WA WV WI WY DC").split()
CITY_ST_RE = re.compile(r"\b([A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){0,2}),\s*(" + "|".join(US_STATES) + r")\b(?:\s+(\d{5}))?")
SERVING_RE = re.compile(r"\b(?:serving|we serve|service areas?:?|proudly serving)\s+([A-Z][^.]{3,200})", re.I)
CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


# ------------------------------------------------------------------------------------------------ field records
def _rec(value=None, status: str = NOT_FOUND, source: str = "", source_url: str | None = None, note: str = "", source_type: str = "") -> dict:
    return {"value": value if value not in (None, "") else None, "status": status if value not in (None, "", []) else NOT_FOUND,
            "source": source if value not in (None, "", []) else "", "source_type": source_type if value not in (None, "", []) else "",
            "source_url": source_url if value not in (None, "", []) else None, "retrieved_at": clock.now().isoformat(), "note": note,
            "edited": False}


def _item(value: str, status: str, source: str, source_url: str | None = None, source_type: str = "", **extra) -> dict:
    return {"value": value, "status": status, "source": source, "source_url": source_url, "source_type": source_type, **extra}


def _list(items: list[dict], note: str = "") -> dict:
    return {"items": items, "status": (VERIFIED if items and all(i["status"] == VERIFIED for i in items) else NEEDS if items else NOT_FOUND),
            "retrieved_at": clock.now().isoformat(), "note": note, "edited": False}


def _host(u: str) -> str:
    return (urlparse(u if "://" in u else f"https://{u}").hostname or "").lower().removeprefix("www.")


def _digits(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    return d[-10:]


# ------------------------------------------------------------------------------------------------ extraction (website_intelligence)
METHOD_LABEL = {"schema_organization": "Website structured data (organisation)", "schema_website_name": "Website structured data (WebSite name)",
                "og_site_name": "Website site name (og:site_name)", "homepage_title": "Website home page title",
                "classified_from_services": "Classified from the services on the website", "schema_business_type": "Website structured data (business type)",
                "tel_link": "Website (phone link)", "visible_text": "Website text", "mailto_or_contact_link": "Website (email link)",
                "schema_postal_address": "Website structured data (postal address)", "schema_address_text": "Website structured data (address)",
                "street_address_text": "Website text (street address)", "form_classification": "Website (enquiry form found on this page)",
                "form_redirect": "Website (form redirect)", "crawled_page": "Website (page found while crawling)", "linked_page": "Website (linked page)",
                "page_source": "Website page source", "website_link": "Website (link to Google Maps)", "google_places": "Google Places",
                "store_collection_link": "Website (product collection link)", "store_collection_link_crawled": "Website (product collection page)",
                "store_collection_page_heading": "Website (collection page heading)", "store_product": "Website (product)",
                "classified_from_business_model": "Inferred from the business model"}
INFERRED_METHODS = ("classified_from_services", "classified_from_business_model", "ai_classified")


def provenance_of(r: dict) -> str:
    """website_states | independently_verified | inferred | entered_by_team | not_found. Only a second, independent source (Google
    Places for the same website) makes a value independently verified; a crawler reading alone never does, and an inference never does."""
    if r.get("value") in (None, "") and not r.get("items"):
        return "not_found"
    if r.get("source_type") == "team":
        return "entered_by_team"
    if r.get("status") == VERIFIED and ("Google Places" in (r.get("source") or "") or r.get("source_type") == "google_places"):
        return "independently_verified"
    if (r.get("method") or "").split("+")[0] in INFERRED_METHODS or r.get("source_type") == "ai_extraction":
        return "inferred"
    return "website_states"


def stamp_provenance(f: dict) -> None:
    for k, r in f.items():
        if not isinstance(r, dict):
            continue
        if "items" in r:
            for i in r["items"]:
                i["provenance"] = provenance_of(i)
            r["provenance"] = "not_found" if not r["items"] else ("independently_verified" if all(i["provenance"] == "independently_verified"
                                                                                                  for i in r["items"]) else "mixed")
        else:
            r["provenance"] = provenance_of(r)


def _from_ev(ev: dict, note_if_missing: str = "") -> dict:
    """A field record from website_intelligence evidence. Website evidence is never 'verified' on its own."""
    if ev.get("value") in (None, ""):
        r = _rec(note=ev.get("evidence") or note_if_missing)
        r.update(confidence=0, method="none", evidence=ev.get("evidence", ""), conflicts=[])
        return r
    r = _rec(ev["value"], NEEDS, METHOD_LABEL.get(ev["method"], ev["method"]), ev.get("source_url"), ev.get("evidence", ""),
             source_type="website_schema" if ev["method"].startswith("schema") else "website_page")
    r.update(confidence=ev.get("confidence", 0.5), method=ev["method"], evidence=ev.get("evidence", ""), conflicts=ev.get("conflicts") or [])
    if ev.get("conflicts"):
        r["note"] = (r["note"] + " Other values found: " + ", ".join(map(str, ev["conflicts"][:3])) + ".").strip()
    return r


TARGET_TYPES = ("city", "zip", "neighborhood")


def _area_value(g: dict) -> str:
    if g["type"] == "neighborhood":
        return f"{g['label'].split(' (')[0]}, {g['state']}"
    return g["label"]


def extract(pages: list[dict], website: str) -> tuple[dict, dict]:
    """Field records for the review screen, from the field-specific pipeline (website_intelligence.analyse)."""
    from app.services import website_intelligence as wi
    a = wi.analyse(pages, website)
    f: dict = {"name": _from_ev(a["name"]), "category": _from_ev(a["category"]), "phone": _from_ev(a["phone"]), "email": _from_ev(a["email"]),
               "address": _from_ev(a["address"]), "lead_form_url": _from_ev(a["lead_form"]), "thank_you_url": _from_ev(a["thank_you"]),
               "gtm_id": _from_ev(a["tags"]), "gbp_url": _from_ev(a["gbp"])}
    if f["name"]["value"] is None and pages and pages[0].get("title"):  # last resort: the title, clearly marked
        t = wi._title_parts(pages[0]["title"])
        if t and not wi.is_chrome_label(t[0]):
            f["name"] = _rec(t[0], NEEDS, "Website home page title", pages[0]["url"], "Read from the page title only; check the exact name.",
                             source_type="website_page")
            f["name"].update(confidence=0.25, method="homepage_title", evidence=pages[0]["title"], conflicts=[])
    if f["gbp_url"]["value"]:
        f["gbp_url"]["note"] = "A Google Maps link on the website; it stays a candidate until a provider confirms it is this business."
    f["services"] = _list([_item(s["name"], NEEDS, METHOD_LABEL.get(s["method"], "Website " + s["method"].replace("_", " ")), s["source_url"],
                                 "website_page", landing_page=s["source_url"] or "", group=s["group"], confidence=round(s["confidence"], 2),
                                 aliases=s["aliases"], method=s["method"]) for s in a["services"]],
                          "" if a["services"] else "No services were found on service pages or in a services menu.")
    f["selling_points"] = _list([_item(c["text"], NEEDS, f"Website text ({c['kind'].replace('_', ' ')})", c["source_url"], "website_page",
                                       kind=c["kind"], verification=c["verification"]) for c in a["top_claims"]],
                                "Claims as written on the website: none is independently verified." +
                                (" " + " ".join(c["message"] for c in a["conflicts"]) if a["conflicts"] else ""))
    areas = [g for g in a["geography"] if g["role"] in ("business_location", "service_area") and g["type"] in TARGET_TYPES]
    f["service_areas"] = _list([_item(_area_value(g), NEEDS, ("Business location" if g["role"] == "business_location" else "Service area")
                                      + f" ({g['method'].replace('_', ' ')})", g["source_url"], "website_page", type=g["type"], role=g["role"],
                                      **({"state_inferred": True} if g.get("state_inferred") else {})) for g in areas][:40],
                               "Only explicit service areas and the business location are proposed. Places mentioned elsewhere (SEO text, case "
                               "studies, nationwide claims) are listed separately; you approve the final campaign geography.")
    intel = {"organisation": a["organisation"], "page_roles": a["page_roles"], "rejected_services": a["rejected_services"][:40],
             "service_groups": sorted({s["group"] for s in a["services"] if s["group"]}),
             "claims": a["claims"][:40], "conflicts": a["conflicts"], "forms": a["lead_form"].get("forms", []),
             "geography": a["geography"][:80], "business_model": a["business_model"], "products": a["products"][:60],
             "collections": a["collections"][:30], "commerce": a["commerce"], "review_summary": a["review_summary"]}
    stamp_provenance(f)
    return f, {"intelligence": intel, "address": a["address"]}


# ------------------------------------------------------------------------------------------------ cross-checks
def _places_check(f: dict, facts: dict, website: str, notes: list[str]) -> None:
    """Google Places, only for the place whose website is this same host. Agreement upgrades to verified; a value only Places has is
    verified when the place is the business (host match); disagreement keeps the website value and says so."""
    places = registry.optional("places")
    if places is None:
        notes.append("Google Places is not configured: nothing was cross-checked with Google.")
        return
    q = (f["name"]["value"] or _host(website))
    try:
        cands = places.text_search(q)
        match = next((c for c in cands if _host(c.get("website") or "") == _host(website)), None)
        if not match:
            notes.append(f"Google Places: no listing with the website {_host(website)} was found for “{q}”.")
            return
        d = places.place_details(match["place_id"])
    except (AdapterError, IntegrationNotConfigured) as exc:
        notes.append(f"Google Places could not be read: {getattr(exc, 'message', str(exc))[:200]}")
        return
    src = "Google Places listing (same website)"
    maps_url = d.get("maps_url") or d.get("google_maps_uri") or f"https://www.google.com/maps/place/?q=place_id:{d['place_id']}"

    def check(key: str, theirs, same) -> None:
        r = f[key]
        if not theirs:
            return
        if r["value"] and same(r["value"], theirs):
            r.update(status=VERIFIED, source=f"{r['source']} + {src}", note=(r["note"] + " Confirmed by the Google Places listing.").strip())
        elif not r["value"]:
            f[key] = _rec(theirs, VERIFIED, src, maps_url, source_type="google_places")
        else:
            r["note"] = (r["note"] + f" Google Places shows “{theirs}”; check which is right.").strip()
    check("name", d.get("name"), lambda a, b: normalize_term(a) == normalize_term(b))
    check("phone", client_profile.normalize_phone(d.get("phone") or "") or d.get("phone"), lambda a, b: _digits(a) == _digits(b))
    check("category", d.get("primary_category"), lambda a, b: normalize_term(a) == normalize_term(b) or normalize_term(b) in normalize_term(a))
    check("address", d.get("address"), lambda a, b: bool(set(normalize_term(b).split()) & set(normalize_term(a).split()) - {"st", "ave", "rd"}))
    if not f["gbp_url"]["value"] or f["gbp_url"]["status"] != VERIFIED:
        f["gbp_url"] = _rec(maps_url, VERIFIED, src, maps_url, "The Google Places listing whose website is this business's website.",
                            source_type="google_places")
    city = next((p.strip() for p in (d.get("address") or "").split(",")[-2:-1]), "")
    st = (d.get("address") or "").split(",")[-1].strip()[:2]
    a = client_profile.parse_area(f"{city}, {st}") if city else None
    if a:
        items = f["service_areas"]["items"]
        hit = next((i for i in items if normalize_term(i["value"]) == normalize_term(a["label"])), None)
        if hit:
            hit.update(status=VERIFIED, source=f"{hit['source']} + {src}")
        else:
            items.insert(0, _item(a["label"], VERIFIED, f"{src} (business location)", maps_url, "google_places"))
        f["service_areas"] = _list(items, f["service_areas"]["note"])
    notes.append("Google Places: matched the listing with the same website.")


def _ai_reading(f: dict, pages: list[dict], name: str, notes: list[str]) -> bool:
    """The Main AI may only CONFIRM services that are present in the page content (a page heading or the main text): it reconciles and
    classifies evidence, it never adds a service, claim or area that the pages do not contain."""
    from app.db.session import session_scope
    from app.services import ai_service
    from app.services import website_intelligence as wi
    failed = None
    with session_scope() as db:  # the error is caught INSIDE the session, so the failed AI runs are committed (audit) instead of rolled back
        try:
            ex, _ = ai_service.generate(db, "EXTRACT_SERVICES", {
                "business_name": name, "known_services": [i["value"] for i in f["services"]["items"]],
                "pages": [{"url": p["url"], "title": p["title"], "h1": (p.get("h1") or [""])[0], "h2": (p.get("main_headings") or p.get("h2") or [])[:8],
                           "text": (p.get("main_text") or p.get("text_excerpt") or "")[:900]} for p in pages[:15]]})
        except (IntegrationNotConfigured, AppError) as exc:
            failed = exc
    if failed is not None:
        notes.append(f"The Main AI did not review the pages ({getattr(failed, 'message', str(failed))[:160]}); services come from service pages and menus only.")
        return False
    corpus = {p["url"]: normalize_term(" ".join([*(p.get("main_headings") or []), p.get("main_text") or ""])) for p in pages}
    known = {wi.service_key(i["value"]): i for i in f["services"]["items"]}
    for s_ in ex.services:
        n = getattr(s_, "name", "") or ""
        k = wi.service_key(n)
        if not n or wi._bad_service(n) or not k:
            continue
        if k in known:
            known[k]["confidence"] = min(0.95, (known[k].get("confidence") or 0.5) + 0.1)
            known[k]["method"] = (known[k].get("method") or "") + "+ai_confirmed"
            continue
        where = next((u for u, t in corpus.items() if normalize_term(n) in t), None)
        if where:
            item = _item(n, NEEDS, "AI reading of the website, found on the page", where, "ai_extraction", landing_page=getattr(s_, "page_url", "") or "",
                         group=None, confidence=0.45, aliases=[], method="ai_classified")
            f["services"]["items"].append(item)
            known[k] = item
    f["services"] = _list(f["services"]["items"], f["services"]["note"])
    return True


def _after_ai_services(f: dict, facts: dict) -> None:
    """Services the AI found in the page text: the field note, the review summary and the business category must agree with them
    (found live: the summary said "no services found" above five listed services, and a dental practice had no category)."""
    from app.services import website_intelligence as wi
    items = f["services"]["items"]
    if not items:
        return
    if f["services"]["note"].startswith("No services were found"):
        f["services"]["note"] = "There are no service pages or services menu: these were read from the page text by the Main AI."
    summary = ((facts.get("intelligence") or {}).get("review_summary")) or []
    for row in summary:
        if row.get("topic") == "Services" and row.get("provenance") == "not_found":
            row.update(provenance="inferred", text=f"{len(items)} offering(s) read from the page text: " + ", ".join(i["value"] for i in items[:8]))
    if f["category"]["value"] is None:
        cat = wi.category(None, [{"name": i["value"]} for i in items], None)
        if cat.get("value"):
            f["category"] = _from_ev(cat)


def research(website: str) -> tuple[dict, dict]:
    """(fields, research log) for a website. Never raises for an unreachable site: the fields then say not found."""
    from app.services import crawler_service
    notes: list[str] = []
    try:
        crawl = crawler_service.crawl(website, max_pages=12, max_depth=2)
    except (AdapterError, AppError) as exc:
        crawl = {"pages": [], "errors": [{"url": website, "error": getattr(exc, "message", str(exc))}]}
    pages = crawl.get("pages") or []
    host = urlparse(website).hostname or ""
    if not pages and host and not host.startswith("www."):  # "business.com" typed without www: try the www host as a browser would
        alt = website.replace(f"//{host}", f"//www.{host}", 1)
        try:
            crawl2 = crawler_service.crawl(alt, max_pages=12, max_depth=2)
        except (AdapterError, AppError):
            crawl2 = {"pages": []}
        if crawl2.get("pages"):
            crawl, pages, website = crawl2, crawl2["pages"], alt
            notes.append(f"The site answered at {alt}.")
    if not pages:
        notes.append("The website could not be read, so no details were extracted from it. Fill in the fields below.")
    f, facts = extract(pages, website)
    f["website"] = _rec(website, VERIFIED if pages else NEEDS, "Entered by the team" + (" and read successfully" if pages else ""), website,
                        source_type="team")
    f["website"].update(confidence=1.0 if pages else 0.5, method="entered", evidence="", conflicts=[])
    if pages and _ai_reading(f, pages, f["name"]["value"] or _host(website), notes):
        _after_ai_services(f, facts)
    _places_check(f, facts, website, notes)
    stamp_provenance(f)
    log_ = {"pages_read": [p["url"] for p in pages], "page_errors": crawl.get("errors", [])[:10], "notes": notes,
            "intelligence": facts.get("intelligence"),
            "crawler": crawl.get("adapter"), "source_type": crawl.get("source"), "finished_at": clock.now().isoformat(),
            "website_read": website if pages else None}
    return f, log_


# ------------------------------------------------------------------------------------------------ sessions
def serialize(s: OnboardingSession) -> dict:
    f = s.fields or {}
    counts = Counter((f.get(k) or {}).get("status", NOT_FOUND) for k in FIELDS)
    return {"id": s.id, "website_url": s.website_url, "status": s.status, "fields": f, "labels": LABELS, "order": list(FIELDS),
            "research": s.research or {}, "error": s.error, "client_id": s.client_id, "business_id": s.business_id,
            "confirmed_at": s.confirmed_at.isoformat() if s.confirmed_at else None, "created_at": s.created_at.isoformat(),
            "summary": {"verified": counts.get(VERIFIED, 0), "needs_verification": counts.get(NEEDS, 0), "not_found": counts.get(NOT_FOUND, 0)}}


def start(db: Session, user: User, website: str) -> OnboardingSession:
    auth_service.require(user, "clients.create")
    url = client_profile.normalize_url(website or "")
    if not (website or "").strip():
        raise ValidationFailed("Enter the client's website", details={"fields": {"website": "Website is required"}})
    if url is None:
        raise ValidationFailed("Enter a valid website, e.g. business.com", details={"fields": {"website": "Enter a valid website"}})
    for b in db.scalars(select(Business).where(Business.website_url.ilike(f"%{client_profile.host_of(url)}%"))):
        if client_profile.host_of(b.website_url) == client_profile.host_of(url):
            code = db.get(Client, b.client_id).client_code
            raise Conflict(f"This website already belongs to client {code} ({b.name}). Open that client instead.",
                           details={"client_id": b.client_id})
    s = OnboardingSession(website_url=url, status="RESEARCHING", created_by_id=user.id, fields={}, research={})
    db.add(s)
    db.flush()
    activity.log(db, "onboarding.started", actor=user, entity="onboarding", entity_id=s.id, details={"website": url})
    return s


def run(session_id: str) -> None:
    """Research a session's website and store the result for review (runs in a background thread, or inline with sync)."""
    from app.db.session import session_scope
    with session_scope() as db:
        s = db.get(OnboardingSession, session_id)
        if s is None or s.status != "RESEARCHING":
            return
        website = s.website_url
    try:
        fields, log_ = research(website)
        status, err = "READY_FOR_REVIEW", ""
    except Exception as exc:  # noqa: BLE001 - recorded on the session; the team can still fill the fields in by hand
        log.exception("onboarding research failed")
        fields, _ = extract([], website)
        fields["website"] = _rec(website, NEEDS, "Entered by the team", website, source_type="team")
        log_, status, err = {"notes": ["Research failed; fill in the fields below."]}, "READY_FOR_REVIEW", f"{type(exc).__name__}: {str(exc)[:300]}"
    with session_scope() as db:
        s = db.get(OnboardingSession, session_id)
        s.fields, s.research, s.status, s.error = fields, log_, status, err


def launch(db: Session, s: OnboardingSession, *, sync: bool = False) -> None:
    db.commit()
    if sync:
        run(s.id)
        db.expire_all()
        return
    tenancy.spawn(run, s.id)


def get(db: Session, user: User, session_id: str) -> OnboardingSession:
    s = db.get(OnboardingSession, session_id)
    if s is None or (s.created_by_id != user.id and not auth_service.has_permission(user, "users.manage")):
        raise NotFound("Onboarding not found")
    return s


def edit(db: Session, user: User, session_id: str, changes: dict) -> OnboardingSession:
    """The team's corrections. A changed value is marked edited (with the researched value kept as `original`); lists are replaced by the
    submitted items (removed items are recorded as removed)."""
    s = get(db, user, session_id)
    if s.status not in ("READY_FOR_REVIEW",):
        raise Conflict(f"This onboarding is {s.status.lower().replace('_', ' ')}; it can no longer be edited.")
    f = {k: dict(v) for k, v in (s.fields or {}).items()}
    for k, v in (changes or {}).items():
        if k not in FIELDS or k == "website":
            continue
        if k in LISTS:
            vals = [str(x).strip() for x in (v or []) if str(x).strip()]
            old = {normalize_term(i["value"]): i for i in (f.get(k) or {}).get("items", [])}
            items = [old.get(normalize_term(x)) or _item(x, VERIFIED, "Added by the team", None, "team") for x in vals]
            removed = [i["value"] for n, i in old.items() if n not in {normalize_term(x) for x in vals}]
            f[k] = {**_list(items, (f.get(k) or {}).get("note", "")), "edited": True,
                    "removed": sorted({*(f.get(k) or {}).get("removed", []), *removed})}
        else:
            val = (str(v).strip() if v is not None else "") or None
            cur = f.get(k) or _rec()
            if val == cur.get("value"):
                continue
            f[k] = {**cur, "value": val, "status": VERIFIED if val else NOT_FOUND, "source": "Entered by the team" if val else "",
                    "source_type": "team" if val else "", "edited": True, "original": cur.get("original", cur.get("value")),
                    "original_source": cur.get("original_source", cur.get("source"))}
    stamp_provenance(f)
    s.fields = f
    activity.log(db, "onboarding.edited", actor=user, entity="onboarding", entity_id=s.id, details={"fields": sorted(changes or {})})
    return s


def profile_payload(f: dict, extra: dict | None = None) -> dict:
    """The client-profile form payload from the reviewed fields (validated by client_profile like the manual form)."""
    v = lambda k: (f.get(k) or {}).get("value") or ""  # noqa: E731
    items = lambda k: [i["value"] for i in (f.get(k) or {}).get("items", [])]  # noqa: E731
    extra = extra or {}
    return {"name": v("name"), "category": v("category"), "phone": v("phone"), "email": v("email"), "website": v("website"),
            "lead_form_url": v("lead_form_url"), "thank_you_url": v("thank_you_url"), "gtm_id": v("gtm_id"),
            "has_gbp": bool(v("gbp_url")), "gbp_url": v("gbp_url"), "services": items("services"), "selling_points": items("selling_points"),
            "service_areas": items("service_areas"), "states": [], "targeting_mode": extra.get("targeting_mode") or "AREAS",
            "radius_miles": extra.get("radius_miles") or 20, "monthly_budget": extra.get("monthly_budget"),
            "weekly_conversion_target": extra.get("weekly_conversion_target"), "competitors": [], "notes": extra.get("notes") or ""}


def confirm(db: Session, user: User, session_id: str, extra: dict | None = None) -> tuple[Client, Business]:
    """Create the client from the reviewed profile and keep each field's provenance. The team's confirmation is recorded per field."""
    s = get(db, user, session_id)
    if s.status == "CONFIRMED":
        raise Conflict("This onboarding was already confirmed", details={"client_id": s.client_id})
    if s.status != "READY_FOR_REVIEW":
        raise Conflict("The research is not finished yet")
    f = s.fields or {}
    client, biz = client_profile.create(db, user, profile_payload(f, extra))
    if (f.get("address") or {}).get("value"):
        biz.address = f["address"]["value"]  # the confirmed street address (the manual form stores the first area as the anchor)
    land = {normalize_term(i["value"]): i.get("landing_page") for i in (f.get("services") or {}).get("items", []) if i.get("landing_page")}
    for svc in biz.services:
        if not svc.landing_page_url and land.get(normalize_term(svc.name)):
            svc.landing_page_url = land[normalize_term(svc.name)]
    now = clock.now().isoformat()
    prov = {}
    for k in FIELDS:
        r = f.get(k) or {}
        base = {"label": LABELS[k], "confirmed_by_id": user.id, "confirmed_at": now, "edited": bool(r.get("edited")),
                "onboarding_id": s.id, "retrieved_at": r.get("retrieved_at")}
        if k in LISTS:
            prov[k] = {**base, "items": [{"value": i["value"], "source": i["source"], "source_url": i.get("source_url"),
                                          "verification": i["status"]} for i in r.get("items", [])], "removed": r.get("removed", [])}
        else:
            prov[k] = {**base, "value": r.get("value"), "source": r.get("source", ""), "source_url": r.get("source_url"),
                       "verification": r.get("status", NOT_FOUND), "note": r.get("note", ""),
                       **({"original": r.get("original"), "original_source": r.get("original_source")} if r.get("edited") else {})}
    biz.field_provenance = prov
    s.status, s.client_id, s.business_id = "CONFIRMED", client.id, biz.id
    s.confirmed_by_id, s.confirmed_at = user.id, clock.now()
    activity.log(db, "onboarding.confirmed", actor=user, entity="client", entity_id=client.id, client_id=client.id,
                 details={"onboarding_id": s.id, "verified": sum(1 for p in prov.values() if p.get("verification") == VERIFIED)})
    return client, biz
