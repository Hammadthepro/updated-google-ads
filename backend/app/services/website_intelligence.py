"""Website intelligence: field-specific extraction of business facts from crawled pages, with evidence.

Stage 1  Page roles: home, about, contact, service, legal, blog, case study, careers, other (URL, title and navigation context).
         Page chrome (navigation, header, footer, asides, forms) is separated from the main content by crawler_service.page_structure.
Stage 2  Structured data as a GRAPH: JSON-LD nodes are indexed by @id; WebSite.publisher / WebPage.publisher|about relationships are
         followed; only organisation/business entities can supply identity. Page-structure types (WebPage, AboutPage, WebSite,
         SiteNavigationElement, BreadcrumbList, ...) never become a business name or category.
Stage 3  Each field from the sources suited to it, every value with {value, source_url, method, evidence, confidence, conflicts}.
         Confidence is the machine's; verification is a separate status (onboarding.py) and a crawler result is never "verified" alone.

Nothing is invented: a field without evidence is returned as unknown. Marketing claims are classified, never promoted to facts.
"""
from __future__ import annotations

import html as htmllib
import re
from collections import Counter, defaultdict
from urllib.parse import urlparse

from app.core.util import normalize_term

# ------------------------------------------------------------------------------------------------ schema.org vocabulary
PAGE_TYPES = {"webpage", "aboutpage", "contactpage", "collectionpage", "itempage", "faqpage", "qapage", "searchresultspage", "profilepage",
              "checkoutpage", "realestatelisting", "medicalwebpage", "website", "sitenavigationelement", "wpheader", "wpfooter", "wpsidebar",
              "breadcrumblist", "listitem", "itemlist", "imageobject", "videoobject", "searchaction", "readaction", "entrypoint", "article",
              "blogposting", "newsarticle", "techarticle", "person", "offer", "aggregateoffer", "review", "aggregaterating", "rating",
              "howto", "faq", "question", "answer", "event", "product", "propertyvalue", "contactpoint", "postaladdress", "place",
              "geocoordinates", "openinghoursspecification", "creativework", "thing", "webcontent", "webpageelement"}
ORG_TYPES = {"organization", "corporation", "localbusiness", "professionalservice", "onlinebusiness", "onlinestore", "ngo", "store",
             "homeandconstructionbusiness", "medicalbusiness", "medicalorganization", "legalservice", "financialservice",
             "automotivebusiness", "foodestablishment", "healthandbeautybusiness", "lodgingbusiness", "sportsactivitylocation",
             "educationalorganization", "governmentorganization", "employmentagency", "realestateagent", "travelagency",
             "entertainmentbusiness", "emergencyservice", "dentist", "physician", "attorney", "plumber", "electrician", "roofingcontractor",
             "hvacbusiness", "generalcontractor", "locksmith", "movingcompany", "housepainter", "autorepair", "accountingservice",
             "insuranceagency", "notary", "veterinarycare", "childcare", "dryCleaningorlaundry".lower(), "selfstorage", "tattooparlor"}
GENERIC_ORG = {"organization", "corporation", "localbusiness", "professionalservice", "onlinebusiness"}

# ------------------------------------------------------------------------------------------------ labels that are never business names / services
CHROME_LABELS = {"home", "about", "about us", "contact", "contact us", "main navigation", "navigation", "menu", "main menu", "primary menu",
                 "site navigation", "footer", "header", "skip to content", "search", "blog", "news", "services", "our services", "company",
                 "portfolio", "our work", "work", "case studies", "case study", "careers", "jobs", "team", "our team", "faq", "faqs",
                 "privacy policy", "privacy", "cookie policy", "cookies", "terms", "terms of service", "terms and conditions", "terms of use",
                 "disclaimer", "sitemap", "accessibility", "login", "log in", "sign in", "sign up", "register", "my account", "cart",
                 "request a proposal", "request proposal", "get a proposal", "get pricing", "pricing", "get a quote", "get quote",
                 "free quote", "book a call", "book now", "schedule a call", "get started", "start now", "learn more", "read more", "view all",
                 "see all", "testimonials", "reviews", "resources", "insights", "events", "press", "media", "partners", "locations",
                 "industries", "who we are", "what we do", "how we work", "our process", "why us", "why choose us", "gallery", "videos",
                 "newsletter", "subscribe", "support", "help", "help center", "documentation", "affiliates", "investors", "legal",
                 "gdpr", "ccpa", "do not sell my personal information", "follow us", "connect", "social", "back to top", "next", "previous",
                 # e-commerce navigation: store chrome, never a product, collection or service
                 "shop", "shop all", "shop now", "store", "quick start", "quick start guide", "account", "my cart", "bag", "my bag", "checkout",
                 "wishlist", "favorites", "track order", "track my order", "order status", "returns", "shipping", "shipping policy",
                 "return policy", "returns policy", "refund policy", "shipping & returns", "shipping and returns", "gift card", "gift cards",
                 "store locator", "find a store", "all products", "products", "collections", "catalog", "frontpage", "search results",
                 "create account", "log out", "logout", "currency", "language", "contact form"}
CTA_RE = re.compile(r"^(get|request|book|schedule|call|contact|start|learn|read|see|view|download|claim|try|let'?s|talk|hire|discover|"
                    r"explore|find out|sign|subscribe|join|apply|click)\b", re.I)
PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PLACEHOLDER_EMAIL = re.compile(r"(^(you|your|name|email|user|username|test|example|someone|john|jane|info@example)@)|"
                               r"@(example|domain|email|yourdomain|yoursite|test|sentry|sentry-next|wixpress|mysite)\.|"
                               r"\.(png|jpe?g|gif|webp|svg|css|js)$", re.I)

PAGE_ROLE_RULES = [
    ("commerce", r"/cart(/|$)|/checkout|/account(/|$)|/login|/register|create-account|/sign-?up|/sign-?in|/my-account|/wishlist|/orders?/"),
    ("policy", r"shipping|deliver(y|ies)-?(policy|info)?|returns?(-policy|-and-|/|$)|refund|exchange-policy|warranty-policy|/policies/"),
    ("product", r"/products?/[^/]+|/p/[^/]+|/item/[^/]+|/shop/[^/]+/[^/]+"),
    ("collection", r"/collections?/|/product-category/|/shop/?$|/shop/[^/]+/?$|/catalog/"),
    ("legal", r"privacy|cookie|terms|disclaimer|gdpr|ccpa|accessibility|legal|refund-policy|imprint"),
    ("case_study", r"case-stud|portfolio|our-work|/work/|success-stor|projects?/|results/|clients/"),
    ("careers", r"career|jobs?/|join-us|hiring|vacanc"),
    ("blog", r"/blog|/news/|/article|/insights/|/\d{4}/\d{2}/|/post/|/tag/|/category/|/author/"),
    ("contact", r"contact|get-in-touch|request-a-proposal|proposal|quote|estimate|book|schedule|consultation"),
    ("about", r"about|who-we-are|our-story|company/?$|team"),
    ("location", r"locations?/|service-areas?|areas-we-serve|cities/"),
    ("service", r"services?/|solutions?/|what-we-do|capabilit|expertise|offerings?/"),
]


BOILERPLATE_RUN, PAGE_TEXT_LIMIT = 8, 900


def strip_shared_boilerplate(texts: list[str]) -> list[str]:
    """Each text with the word runs it shares with at least half of the others removed (site navigation, header, footer repeated on
    every page), whitespace collapsed. A run is 8 consecutive words (case-insensitive). With fewer than 3 texts nothing is removed."""
    words = [t.split() for t in (texts or [])]
    if len(words) < 3:
        return [" ".join(w) for w in words]
    n = BOILERPLATE_RUN
    keys = [[tuple(x.lower() for x in w[i:i + n]) for i in range(len(w) - n + 1)] for w in words]
    seen = Counter(g for ks in keys for g in set(ks))
    need = (len(words) + 1) // 2
    out = []
    for w, ks in zip(words, keys):
        drop = bytearray(len(w))
        for i, g in enumerate(ks):
            if seen[g] >= need:
                drop[i:i + n] = b"" * n
        out.append(" ".join(x for x, d in zip(w, drop) if not d))
    return out


def page_digest(pages: list[dict], *, limit: int = PAGE_TEXT_LIMIT, max_pages: int = 20) -> list[dict]:
    """The pages in the shape EXTRACT_SERVICES reads: url, title, first h1, up to 8 subheadings and the page text. Navigation, header and
    footer text shared across pages is removed BEFORE the text is cut to `limit`, so that room carries each page's own content. Uses the
    fullest text a page record has (main_text, else text_excerpt); nothing is re-crawled."""
    pages = [p for p in pages if isinstance(p, dict)][:max_pages]
    texts = strip_shared_boilerplate([(p.get("main_text") or p.get("text_excerpt") or "") for p in pages])
    return [{"url": p["url"], "title": p.get("title"), "h1": (p.get("h1") or [""])[0],
             "h2": (p.get("main_headings") or p.get("h2") or [])[:8], "text": t[:limit]} for p, t in zip(pages, texts)]


def page_role(page: dict, home: str) -> str:
    u = page["url"]
    if urlparse(u).path.strip("/") == "" or u.rstrip("/") == home.rstrip("/"):
        return "home"
    path = urlparse(u).path.lower() + "/"
    for role, rx in PAGE_ROLE_RULES:
        if re.search(rx, path):
            return role
    return "other"


def _host(u: str) -> str:
    return (urlparse(u if "://" in u else f"https://{u}").hostname or "").lower().removeprefix("www.")


def _norm_label(s: str) -> str:
    return normalize_term(htmllib.unescape(s or "")).strip(" -|:")


def _ev(value, source_url, method: str, evidence: str = "", confidence: float = 0.5, conflicts: list | None = None, **extra) -> dict:
    return {"value": value, "source_url": source_url, "method": method, "evidence": (evidence or "")[:300], "confidence": round(confidence, 2),
            "conflicts": conflicts or [], **extra}


# ------------------------------------------------------------------------------------------------ Stage 2: the JSON-LD graph
def _types(o: dict) -> list[str]:
    t = o.get("@type")
    return [str(x) for x in (t if isinstance(t, list) else [t]) if x]


def is_org(o: dict) -> bool:
    ts = [t.lower() for t in _types(o)]
    return any(t in ORG_TYPES or t.endswith(("business", "service", "contractor", "store", "agency", "organization", "clinic", "company"))
               for t in ts) and not all(t in PAGE_TYPES for t in ts)


def graph(pages: list[dict]) -> tuple[dict, list[tuple[dict, str]]]:
    """(@id index, [(node, page_url)]) of every JSON-LD / microdata node on the crawled pages."""
    index: dict[str, dict] = {}
    nodes: list[tuple[dict, str]] = []

    def walk(o, url):
        if isinstance(o, list):
            for x in o:
                walk(x, url)
            return
        if not isinstance(o, dict):
            return
        if "@graph" in o:
            walk(o["@graph"], url)
        if o.get("@type"):
            nodes.append((o, url))
            if o.get("@id"):
                index.setdefault(str(o["@id"]), o)
        for k, v in o.items():
            if k not in ("@graph",) and isinstance(v, (dict, list)) and k not in ("@context",):
                walk(v, url)
    for p in pages:
        walk(p.get("schema") or [], p["url"])
    return index, nodes


def _ref(x, index):
    if isinstance(x, dict) and set(x) <= {"@id"} and x.get("@id") in index:
        return index[x["@id"]]
    if isinstance(x, str) and x in index:
        return index[x]
    return x if isinstance(x, dict) else None


def organisation(pages: list[dict], website: str) -> dict | None:
    """The business entity: an organisation/business node corroborated by the site's own domain or by the WebSite publisher link."""
    index, nodes = graph(pages)
    host = _host(website)
    cands: dict[int, dict] = {}
    for o, url in nodes:
        if not is_org(o) or not o.get("name"):
            continue
        k = id(o)
        c = cands.setdefault(k, {"node": o, "url": url, "score": 0.0, "why": []})
        if o.get("url") and _host(str(o["url"])) == host:
            c["score"] += 2
            c["why"].append("its url is this website")
        if str(o.get("@id", "")).startswith(("http", "/")) and _host(str(o.get("@id"))) in ("", host):
            c["score"] += 0.5
        if any(t.lower() not in GENERIC_ORG for t in _types(o)):
            c["score"] += 0.5
        if o.get("telephone") or o.get("address") or o.get("email"):
            c["score"] += 0.5
        if o.get("url") and _host(str(o["url"])) not in ("", host):
            c["score"] -= 3  # an organisation of another site (a client in a case study, a partner)
            c["why"].append("its url is another website")
        if url.rstrip("/") == (pages[0]["url"].rstrip("/") if pages else ""):
            c["score"] += 0.5
        brand = host.split(".")[0]
        nm = normalize_term(str(o.get("name"))).replace(" ", "")
        if nm and len(brand) >= 4 and (nm.startswith(brand[:6]) or brand.startswith(nm[:6])):
            c["score"] += 1
            c["why"].append("its name matches the domain")
        site_tels = {re.sub(r"\D", "", t)[-10:] for p in pages for t in p.get("tel_hrefs") or []}
        if o.get("telephone") and re.sub(r"\D", "", str(o["telephone"]))[-10:] in site_tels:
            c["score"] += 0.5
    for o, _url in nodes:  # WebSite.publisher / WebPage.publisher|about -> the organisation
        if any(t.lower() in ("website", "webpage", "aboutpage", "contactpage") for t in _types(o)):
            for rel in ("publisher", "about", "author", "copyrightHolder"):
                tgt = _ref(o.get(rel), index)
                why = f"{_types(o)[0]}.{rel} points to it"
                if tgt is not None and id(tgt) in cands and why not in cands[id(tgt)]["why"]:  # the same tie repeated on every page counts once
                    cands[id(tgt)]["score"] += 1.5 if rel == "publisher" else 1
                    cands[id(tgt)]["why"].append(why)
    if not cands:
        return None
    best = max(cands.values(), key=lambda c: c["score"])
    return best if best["score"] >= 1.5 else None  # an organisation with no tie to this site is not this business


# ------------------------------------------------------------------------------------------------ Stage 3: fields
def _title_parts(title: str) -> list[str]:
    return [p.strip() for p in re.split(r"\s[|\-–—:•·]\s|\s[|–—•·]|[|–—•·]\s", htmllib.unescape(title or "")) if p.strip()]


def is_chrome_label(s: str) -> bool:
    n = _norm_label(s)
    return (not n or n in CHROME_LABELS or n.startswith(("about ", "contact ", "welcome to")) and len(n.split()) <= 3
            or bool(re.fullmatch(r"(page|section|menu|nav|navigation)( \w+)?", n)))


def business_name(pages: list[dict], website: str, org: dict | None) -> dict:
    """Corroborated name: organisation entity, og:site_name, WebSite name and homepage title parts vote; page labels are rejected."""
    home = pages[0] if pages else {}
    votes: Counter = Counter()
    src: dict[str, tuple[str, str, str]] = {}
    host = _host(website)

    def vote(name: str, weight: float, url: str, method: str, why: str):
        name = " ".join(htmllib.unescape(str(name or "")).split()).strip(" -|:")
        if not name or len(name) > 80 or is_chrome_label(name):
            return
        votes[name] += weight
        src.setdefault(name, (url, method, why))
    if org:
        o = org["node"]
        vote(o.get("name"), 3, org["url"], "schema_organization", f"{_types(o)[0]} entity ({', '.join(org['why']) or 'on this site'})")
    index, nodes = graph(pages)
    for n, url in nodes:
        if any(t.lower() == "website" for t in _types(n)) and n.get("name"):
            vote(n["name"], 1.5, url, "schema_website_name", "WebSite.name")
    for p in pages[:3]:
        if p.get("og_site_name"):
            vote(p["og_site_name"], 1.5, p["url"], "og_site_name", "og:site_name")
    parts = _title_parts(home.get("title") or "")
    if parts:
        for part in (parts[-1], parts[0]) if len(parts) > 1 else parts:
            vote(part, 1, home.get("url", website), "homepage_title", f"homepage title “{home.get('title')}”")
    brand_from_host = host.split(".")[0]
    for name in list(votes):  # the domain corroborates a brand name ("napollo.net" <-> "Napollo")
        if normalize_term(name).replace(" ", "") .startswith(brand_from_host[:5]) or brand_from_host.startswith(normalize_term(name).replace(" ", "")[:5]):
            votes[name] += 1
    if not votes:
        return _ev(None, None, "none", "No organisation entity, site name or usable homepage title was found.", 0)
    ranked = votes.most_common()
    name, score = ranked[0]
    agree = [n for n, _ in ranked if normalize_term(n) == normalize_term(name) or normalize_term(name) in normalize_term(n)]
    url, method, why = src[name]
    legal = (org or {}).get("node", {}).get("legalName") if org else None
    conflicts = [n for n, s in ranked[1:4] if normalize_term(n) not in normalize_term(name) and normalize_term(name) not in normalize_term(n) and s >= 1.5]
    return _ev(name, url, method, why + (f"; legal name {legal}" if legal else ""), min(0.95, 0.35 + 0.12 * score), conflicts,
               legal_name=legal, sources=len(agree))


CATEGORY_RULES = [  # (category, words found in services / descriptions)
    ("Software development company", ("software development", "app development", "mobile app", "web development", "custom software", "devops",
                                      "ai development", "saas", "qa testing", "software engineering", "staff augmentation", "dedicated developers")),
    ("Digital marketing agency", ("seo", "search engine optimization", "ppc", "google ads", "social media marketing", "digital marketing",
                                  "content marketing", "email marketing", "conversion rate optimization", "paid media", "branding")),
    ("Web design agency", ("web design", "website design", "ux design", "ui design")),
    ("Plumber", ("plumbing", "drain cleaning", "water heater")), ("Roofing contractor", ("roof repair", "roofing", "roof replacement")),
    ("HVAC contractor", ("hvac", "air conditioning", "furnace", "heating and cooling")), ("Dentist", ("dental", "dentist", "teeth")),
    ("Law firm", ("attorney", "lawyer", "legal services", "injury")), ("Electrician", ("electrical", "electrician")),
]


def category(org: dict | None, services: list[dict], places_category: str | None) -> dict:
    """Business activity, never a page type: a specific schema business type, the services offered, or a Places category."""
    if org:
        specific = [t for t in _types(org["node"]) if t.lower() not in GENERIC_ORG and t.lower() in ORG_TYPES]
        if specific:
            label = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", specific[0]).strip()
            return _ev(label, org["url"], "schema_business_type", f"@type {specific[0]} of the organisation entity", 0.7)
    text = " ".join(normalize_term(s["name"]) for s in services)
    scores = [(c, sum(1 for w in words if w in text)) for c, words in CATEGORY_RULES]
    scores = [x for x in scores if x[1]]
    scores.sort(key=lambda x: -x[1])
    if scores:
        top = [c for c, n in scores if n == scores[0][1]]
        label = " and ".join(top[:2]) if len(top) > 1 else top[0]
        if len(scores) > 1 and scores[1][1] >= max(2, scores[0][1] // 2) and scores[1][0] not in top:
            label = f"{scores[0][0]} ({scores[1][0].lower()} too)"
        return _ev(label, None, "classified_from_services", f"services matched: {', '.join(c for c, _ in scores[:3])}",
                   min(0.8, 0.4 + 0.1 * scores[0][1]))
    if places_category:
        return _ev(places_category, None, "google_places", "Google Places primary category", 0.6)
    return _ev(None, None, "none", "No business type is declared and the services do not identify an activity.", 0)


def phone(pages: list[dict], org: dict | None, roles: dict) -> dict:
    found: dict[str, list[tuple[str, str, float]]] = defaultdict(list)

    def add(raw, url, method, w):
        m = PHONE_RE.search(raw or "")
        if m:
            found["".join(m.groups())].append((url, method, w))
    if org and org["node"].get("telephone"):
        add(str(org["node"]["telephone"]), org["url"], "schema_organization", 3)
    for p in pages:
        w = 2 if roles.get(p["url"]) == "contact" else 1
        for t in p.get("tel_hrefs") or []:
            add(t, p["url"], "tel_link", w + 1)
        for t in p.get("phones") or []:
            add(t, p["url"], "visible_text", w * 0.5)
    if not found:
        return _ev(None, None, "none", "No phone number was found (tel links, contact page or organisation data).", 0)
    ranked = sorted(found.items(), key=lambda kv: -sum(w for *_x, w in kv[1]))
    digits, hits = ranked[0]
    url, method, _w = max(hits, key=lambda h: h[2])
    fmt = f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    others = [f"({d[:3]}) {d[3:6]}-{d[6:]}" for d, _h in ranked[1:3]]
    return _ev(fmt, url, method, f"found {len(hits)} time(s); methods: {', '.join(sorted({h[1] for h in hits}))}",
               min(0.9, 0.4 + 0.1 * sum(h[2] for h in hits)), others)


def email(pages: list[dict], org: dict | None, website: str, roles: dict) -> dict:
    host = _host(website)
    found: dict[str, list[tuple[str, str]]] = defaultdict(list)
    rejected = []
    cands = [(str(org["node"]["email"]).removeprefix("mailto:"), org["url"], "schema_organization")] if org and org["node"].get("email") else []
    for p in pages:
        cands += [(e, p["url"], "mailto_or_contact_link") for e in p.get("contact_emails") or []]
        cands += [(e, p["url"], "visible_text") for e in EMAIL_RE.findall(htmllib.unescape(p.get("main_text") or ""))]
    for e, url, m in cands:
        e = htmllib.unescape(e).strip().strip(".").lower()
        if not EMAIL_RE.fullmatch(e) or PLACEHOLDER_EMAIL.search(e):
            rejected.append(e)
            continue
        found[e].append((url, m))
    if not found:
        return _ev(None, None, "none", "No genuine email address was found" + (f" (placeholders ignored: {', '.join(sorted(set(rejected))[:3])})" if rejected else "") + ".", 0)
    def score(item):
        e, hits = item
        own = e.split("@")[1].endswith(host)
        return (own, any(m != "visible_text" for _u, m in hits), any(roles.get(u) == "contact" for u, _m in hits), len(hits))
    e, hits = max(found.items(), key=score)
    url, method = next(((u, m) for u, m in hits if m != "visible_text"), hits[0])
    own = e.split("@")[1].endswith(host)
    return _ev(e, url, method, "on the business's own domain" if own else "not on the business's own domain", 0.75 if own else 0.45,
               [x for x in found if x != e][:3])


ADDR_RE = re.compile(r"\b(\d{1,6}[A-Za-z]?\s+(?:[NSEW]\.?\s+)?[A-Z][A-Za-z0-9.' -]{1,40}?\s(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|"
                     r"Way|Court|Ct|Place|Pl|Parkway|Pkwy|Highway|Hwy|Suite|Ste|Plaza|Square|Sq|Circle|Cir|Terrace|Broadway)\b[^|]{0,60}?,\s*"
                     r"[A-Z][A-Za-z .'-]+,\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?)")


def address(pages: list[dict], org: dict | None, roles: dict) -> dict:
    """The physical business location (not a service area): postal-address structured data, or a street address on contact/about pages."""
    if org:
        a = org["node"].get("address")
        a = a[0] if isinstance(a, list) and a else a
        if isinstance(a, dict) and (a.get("streetAddress") or a.get("addressLocality")):
            parts = [a.get("streetAddress"), a.get("addressLocality"), " ".join(x for x in (a.get("addressRegion"), a.get("postalCode")) if x)]
            return _ev(", ".join(str(x).strip() for x in parts if x), org["url"], "schema_postal_address", "PostalAddress of the organisation",
                       0.7, city=a.get("addressLocality"), region=a.get("addressRegion"), postal_code=a.get("postalCode"))
        if isinstance(a, str) and a.strip():
            return _ev(a.strip(), org["url"], "schema_address_text", "address of the organisation", 0.6)
    for p in sorted(pages, key=lambda p: {"contact": 0, "about": 1, "home": 2}.get(roles.get(p["url"], ""), 3)):
        for txt in (p.get("main_text") or "", " ".join(x["label"] for x in p.get("footer_links") or [])):
            m = ADDR_RE.search(txt)
            if m:
                return _ev(m.group(1).strip(), p["url"], "street_address_text", f"street address on the {roles.get(p['url'], 'site')} page",
                           0.6 if roles.get(p["url"]) == "contact" else 0.5, region=m.group(2), postal_code=m.group(3))
    return _ev(None, None, "none", "No street address was found on contact/about pages or in structured data.", 0)


FORM_TYPES = {"lead": "Contact / enquiry", "booking": "Booking / appointment", "registration": "Account registration", "login": "Account login",
              "newsletter": "Newsletter subscription", "checkout": "Checkout / cart", "search": "Site search", "comment": "Blog comment",
              "other": "Other"}
CONVERSION_FORMS = ("lead", "booking")  # forms whose submission is a lead conversion (registration / newsletter / checkout are not leads)
REGISTER_RE = re.compile(r"create[-_ ]?(an[-_ ]?)?account|\bregister\b|registration|/account/register|/m/create|new[-_ ]customer", re.I)
CHECKOUT_RE = re.compile(r"/cart(/add|/update|/change)?\b|/checkout|add[-_ ]to[-_ ]cart|add[-_ ]to[-_ ]bag|buy now|add-to-cart|\bcart\b|"
                         r"\bcheckout\b|discount|coupon|promo[-_ ]?code|gift[-_ ]?card", re.I)
BOOKING_RE = re.compile(r"\bbook(ing)?\b|appointment|schedule|reserv|calendly|acuity|\bslot\b", re.I)


def classify_form(f: dict, page_url: str, role: str) -> tuple[str, float]:
    """The form's purpose from its fields, action, button and page. Order matters: a registration form has an email and a name too, so
    it is recognised (password confirmation, account URL or "Create account" button) BEFORE the contact-form rule; cart / checkout forms
    (add to cart, discount codes) before newsletter. Forms are only read, never submitted."""
    flds = f.get("fields") or []
    names = " ".join(x["name"] + " " + x["type"] + " " + x["placeholder"] for x in flds)
    text = " ".join([f.get("id", ""), f.get("class", ""), f.get("submit_text", ""), f.get("action", ""), f.get("role", "")]).lower()
    types = [x["type"] for x in flds]
    where = (urlparse(page_url).path or "").lower() + " " + text
    n_pw = sum(1 for x in flds if x["type"] == "password" or "password" in x["name"])
    has_email, has_phone = "email" in names, any(w in names for w in ("phone", "tel"))
    has_msg = any(w in names for w in ("message", "comment", "details", "project", "inquiry", "enquiry", "description", "budget", "textarea"))
    has_name = "name" in names
    if CHECKOUT_RE.search(text) or re.search(r"\b(quantity|qty|variant|id\[\]|updates\[)", names):
        return "checkout", 0.85
    if REGISTER_RE.search(where) and (n_pw or has_email) and not has_msg:
        return "registration", 0.9 if n_pw else 0.75
    if n_pw >= 2 or (n_pw and re.search(r"first|last|confirm|name", names)):
        return "registration", 0.85
    if n_pw:
        return "login", 0.9
    if f.get("role") == "search" or "search" in types or re.search(r"\b(search|s|q)\b", " ".join(x["name"] for x in flds)) \
            or "search" in text:
        return "search", 0.85
    if "comment" in names and ("wp-comments" in text or "comment" in text):
        return "comment", 0.8
    if (has_email or has_phone) and len(flds) <= 2 and not has_msg and \
            re.search(r"subscri|newsletter|updates|mailchimp|mc4wp|klaviyo|signup|sign up|join|contact\[tags\]", text + " " + names):
        return "newsletter", 0.85
    if (has_email or has_phone) and (any(t in ("date", "time", "datetime-local") for t in types) or BOOKING_RE.search(text + " " + names)):
        return "booking", 0.75 + (0.1 if role == "contact" else 0)
    if (has_email or has_phone) and (has_msg or has_name) and len(flds) >= 2:
        conf = 0.6 + (0.15 if re.search(r"quote|proposal|contact|estimate|consult|send|submit|request|enquir|inquir", text) else 0) + \
            (0.1 if role == "contact" else 0)
        return "lead", min(0.9, conf)
    if (has_email or has_phone) and len(flds) == 1:
        return "newsletter", 0.5
    return "other", 0.3


def lead_form(pages: list[dict], roles: dict) -> dict:
    forms = []
    seen: dict[tuple, dict] = {}
    for p in pages:
        for f in p.get("forms_detail") or []:
            kind, conf = classify_form(f, p["url"], roles.get(p["url"], ""))
            sig = (kind, urlparse(f.get("action") or "").path, tuple(x["name"] for x in f.get("fields") or []))
            if sig in seen:  # the same form repeated on every page (a footer newsletter): listed once, with the pages it is on
                seen[sig]["also_on"] = seen[sig].get("also_on", 0) + 1
                if roles.get(p["url"]) == "contact" and roles.get(seen[sig]["page"]) != "contact":
                    seen[sig].update(page=p["url"], confidence=max(seen[sig]["confidence"], conf))  # cite it on the contact page
                continue
            forms.append({"page": p["url"], "purpose": kind, "type_label": FORM_TYPES.get(kind, kind), "confidence": conf,
                          "is_conversion": kind in CONVERSION_FORMS, "fields": [x["name"] or x["type"] for x in f.get("fields") or []][:8],
                          "submit_text": f.get("submit_text", ""), "redirect": f.get("redirect", "")})
            seen[sig] = forms[-1]
    leads = sorted([f for f in forms if f["purpose"] in CONVERSION_FORMS],
                   key=lambda f: (f["purpose"] != "lead", -f["confidence"], roles.get(f["page"]) != "contact"))
    others = sorted({FORM_TYPES.get(f["purpose"], f["purpose"]).lower() for f in forms if f["purpose"] not in CONVERSION_FORMS})
    if not leads:
        return _ev(None, None, "none", "No enquiry form was found" + (f" (other forms: {', '.join(others)})" if others else "") +
                   ". Forms are never submitted during onboarding.", 0, forms=forms[:10])
    best = leads[0]
    return _ev(best["page"], best["page"], "form_classification", f"{best['type_label'].lower()} form: fields {', '.join(best['fields'])}; button “{best['submit_text']}”. "
               "Not submitted: whether it delivers leads was not tested.", best["confidence"], forms=forms[:10], redirect=best["redirect"])


def thank_you(pages: list[dict], lead: dict) -> dict:
    from urllib.parse import urljoin
    red = urljoin(lead.get("source_url") or "", lead.get("redirect") or "") if lead.get("redirect") else ""
    if red and re.search(r"thank|confirm|success|received", red, re.I):
        return _ev(red, lead["source_url"], "form_redirect", "the enquiry form redirects here after submission", 0.6)
    for p in pages:
        if re.search(r"thank|confirmation|success", urlparse(p["url"]).path, re.I):
            return _ev(p["url"], p["url"], "crawled_page", "page found while crawling linked pages", 0.5)
    for p in pages:
        for u in p.get("internal_links") or []:
            if re.search(r"thank|confirmation", urlparse(u).path, re.I):
                return _ev(u, p["url"], "linked_page", f"linked from {p['url']}", 0.45)
    return _ev(None, None, "none", "No linked thank-you or confirmation page was found. It may appear only after a submission; it was not assumed.", 0)


def tags(pages: list[dict]) -> dict:
    gtm = [(t, p["url"]) for p in pages for t in p.get("gtm_containers") or []]
    gt = [(t, p["url"]) for p in pages for t in p.get("google_tags") or [] if t.startswith(("G-", "AW-"))]
    pick = (gtm or gt or [None])[0]
    if not pick:
        return _ev(None, None, "none", "No Google Tag Manager container or Google tag was found in the page source.", 0)
    all_ids = sorted({t for t, _ in gtm + gt})
    return _ev(pick[0], pick[1], "page_source", "Present in the page HTML: this shows the tag is installed, not that conversion tracking works. "
               f"IDs seen: {', '.join(all_ids)}", 0.9, all_ids=all_ids)


def gbp_candidates(pages: list[dict], org: dict | None) -> dict:
    links = [(u, p["url"]) for p in pages for u in p.get("maps_links") or []]
    same = [s for s in ((org or {}).get("node", {}).get("sameAs") or []) if isinstance(s, str) and re.search(r"google\.[^/]+/maps|g\.page|goo\.gl/maps|maps\.app", s)]
    links += [(s, org["url"]) for s in same]
    if not links:
        return _ev(None, None, "none", "No Google Maps or Business Profile link was found on the website.", 0)
    return _ev(links[0][0], links[0][1], "website_link", "A Google Maps link on the website: a candidate until a provider confirms it is this business.",
               0.4, candidates=sorted({u for u, _ in links})[:5])


# ------------------------------------------------------------------------------------------------ services
SERVICE_ALIASES = {"search engine optimization": "seo", "search engine optimisation": "seo", "pay per click": "ppc", "pay-per-click": "ppc",
                   "google adwords": "google ads", "adwords": "google ads", "cro": "conversion rate optimization", "ui ux design": "ux design",
                   "ui/ux design": "ux design", "user experience design": "ux design", "artificial intelligence": "ai", "smm": "social media marketing"}


def service_key(name: str) -> str:
    n = _norm_label(name).replace("&", " and ")
    n = re.sub(r"\s+(?:in|near|for)\s+[a-z][a-z .,'-]*$", "", n).strip() or n  # "seo services in nyc" -> "seo services"
    n = re.sub(r"\s+(services?|solutions?|agency|company|management)$", "", n).strip() or n
    for a, b in SERVICE_ALIASES.items():
        n = re.sub(rf"\b{re.escape(a)}\b", b, n)
    words = [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in n.split()]
    return " ".join(words)


def _bad_service(label: str) -> str | None:
    n = _norm_label(label)
    if not n or len(n) < 2:
        return "empty"
    if EMAIL_RE.search(label) or "@" in label:
        return "an email address"
    if PHONE_RE.search(label) or re.fullmatch(r"[\d\s()+.-]{7,}", label.strip()):
        return "a phone number"
    if n in CHROME_LABELS or is_chrome_label(label):
        return "a navigation or page label"
    if CTA_RE.match(n) and len(n.split()) <= 8:
        return "a call to action"
    if len(n.split()) > 7:
        return "a sentence, not a service name"
    return None


def services(pages: list[dict], roles: dict, home: str) -> tuple[list[dict], list[dict]]:
    """(services, rejected). Services come from service pages and from navigation items under a services-type parent that link to a page
    of this site; every kept service keeps its source page. Navigation chrome, legal pages, CTAs, phones and emails are rejected."""
    kept: dict[str, dict] = {}
    rejected: list[dict] = []
    by_url = {p["url"].rstrip("/"): p for p in pages}

    def add(name, group, url, method, conf):
        why = _bad_service(name)
        if why:
            rejected.append({"label": name, "reason": why})
            return
        k = service_key(name)
        if not k:
            return
        cur = kept.get(k)
        if cur is None:
            kept[k] = {"name": " ".join(htmllib.unescape(name).split()), "group": group, "source_url": url, "method": method, "confidence": conf,
                       "aliases": []}
        else:
            if name not in cur["aliases"] and name != cur["name"]:
                cur["aliases"].append(name)
            cur["confidence"] = min(0.95, max(cur["confidence"], conf) + 0.05)
            cur["group"] = cur["group"] or group
            if url and not cur["source_url"]:
                cur["source_url"] = url
    seen_nav = False
    for p in pages[:3]:
        for item in p.get("nav_tree") or []:
            parent = _norm_label(item["label"])
            serviceish = bool(re.search(r"service|solution|what we do|expertise|capabilit|offering|marketing|development|design", parent))
            if item.get("children") and serviceish:
                seen_nav = True
                for ch in item["children"]:
                    group = None if parent in ("services", "our services", "solutions", "what we do", "expertise", "capabilities") else item["label"]
                    if ch.get("children"):
                        for g in ch["children"]:
                            target = by_url.get((g.get("href") or "").rstrip("/"))
                            add(g["label"], ch["label"], g.get("href"), "navigation_services_menu", 0.6 + (0.15 if target else 0))
                    else:
                        target = by_url.get((ch.get("href") or "").rstrip("/"))
                        add(ch["label"], group, ch.get("href"), "navigation_services_menu", 0.6 + (0.15 if target else 0))
            elif not item.get("children") and item.get("href") and roles.get(item["href"]) == "service":
                add(item["label"], None, item["href"], "navigation_link_to_service_page", 0.55)
            elif not item.get("children"):
                why = _bad_service(item["label"])
                href = item.get("href") or ""
                if why:
                    rejected.append({"label": item["label"], "reason": why})
                elif href and _host(href) == _host(home) and roles.get(href, "other") in ("other", "service") \
                        and urlparse(href).path.strip("/"):
                    target = by_url.get(href.rstrip("/"))
                    heading = normalize_term(" ".join((target or {}).get("main_headings") or (target or {}).get("h1") or []))
                    confirmed = bool(target) and service_key(item["label"]) and service_key(item["label"]) in service_key(heading)
                    if confirmed or not target:
                        add(item["label"], None, href, "navigation_link" + ("_confirmed_by_page" if confirmed else ""), 0.65 if confirmed else 0.4)
    if not seen_nav and pages:  # no "Services" menu: the top-level menu items may themselves be the service lines
        from app.services.nav_categories import category_menu_services
        for name, line, href in category_menu_services(pages[0].get("nav_tree") or [], home):
            if not _bad_service(name):
                seen_nav = True
                add(name, line, href, "navigation_category_menu", 0.55 + (0.15 if by_url.get((href or "").rstrip("/")) else 0))
    for p in pages:
        if roles.get(p["url"]) == "service" and p["url"].rstrip("/") != home.rstrip("/"):
            h1 = next((h for h in (p.get("main_headings") or p.get("h1") or []) if h), "")
            name = h1 if h1 and len(h1.split()) <= 7 else (_title_parts(p.get("title") or "")[:1] or [""])[0]
            name = re.sub(r"\s+(?:in|near|for|serving)\s+[A-Z][\w .,'-]*$", "", name).strip() or name  # "Roof Repair in Austin" -> "Roof Repair"
            if name and urlparse(p["url"]).path.strip("/").count("/") >= (0 if seen_nav else 0):
                if urlparse(p["url"]).path.strip("/") in ("services", "solutions", "what-we-do"):
                    continue  # the services index page itself
                add(name, None, p["url"], "service_page_heading", 0.7)
    out = sorted(kept.values(), key=lambda s: (s["group"] or "~", -s["confidence"], s["name"]))
    uniq_rej = list({r["label"]: r for r in rejected}.values())
    return out, uniq_rej


# ------------------------------------------------------------------------------------------------ selling points
CLAIM_KINDS = [
    ("case_study_metric", r"\b\d+(\.\d+)?\s*(%|x)\s*(roas|roi|increase|growth|more|lift|return|reduction|decrease)|\b(roas|roi)\b.{0,20}\d|"
                          r"\bincreased?\b.{0,40}\b\d+(\.\d+)?\s*%|\$\s?\d[\d,.]*\s*(m|k|million)?\s+(in )?(revenue|sales)"),
    ("rating", r"\b\d(\.\d)?\s*(/\s*5|out of 5|stars?|-star)\b|\bfive[- ]star\b|\b\d+\+?\s*(five-star\s*)?reviews\b"),
    ("award_certification", r"\b(award|awarded|winner|certified|certification|accredited|partner|premier partner|badge|recognized by|top \d+|clutch|upcity|"
                             r"google partner|meta partner|iso \d+|bbb)\b"),
    ("years_in_business", r"\b(since (19|20)\d{2}|founded in (19|20)\d{2}|established (in )?(19|20)\d{2}|\d+\+?\s*years? (of )?(experience|in business))"),
    ("testimonial", r"[“\"].{20,}[”\"]\s*[-–—]\s*[A-Z]"),
    ("promotional", r"\b(best|#1|number one|leading|top-rated|world[- ]class|premier|unmatched|unbeatable|guaranteed|the only)\b"),
    ("differentiator", r"\b(licensed|insured|bonded|family[- ]owned|locally owned|woman[- ]owned|veteran[- ]owned|warranty|warranties|"
                       r"in[- ]house team|own (team|crew|technicians))\b"),
    ("benefit", r"\b(fast|free|no (contract|fee|obligation)|transparent|dedicated|24/7|same[- ]day|on[- ]time|affordable|flexible|data[- ]driven|"
                r"custom|tailored|in[- ]house|us[- ]based|local|certified team|guarantee)\b"),
]
SENTENCE_SPLIT = re.compile(r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bSt\.)(?<!\bNo\.)(?<=[.!?])\s+")  # "Dr. Walkington" is one sentence
KIND_ORDER = {"differentiator": 0, "benefit": 1, "award_certification": 2, "years_in_business": 3, "rating": 4, "testimonial": 5,
              "case_study_metric": 6, "promotional": 7}


def selling_points(pages: list[dict], roles: dict) -> tuple[list[dict], list[dict]]:
    """(claims, conflicts). Each sentence from the MAIN content is classified; CTAs and headlines are rejected; nothing is verified; metrics,
    ratings, awards and years are marked as claims needing evidence; contradictory year claims are flagged, not resolved."""
    claims: dict[str, dict] = {}
    years: list[tuple[int, str, str]] = []
    for p in pages:
        role = roles.get(p["url"], "")
        if role in ("legal", "blog", "careers"):
            continue
        headings = {normalize_term(h) for h in (p.get("main_headings") or []) + (p.get("h1") or [])}
        for sent in (x for block in (p.get("main_blocks") or [p.get("main_text") or ""]) for x in SENTENCE_SPLIT.split(block)):
            s = " ".join(sent.split()).strip()
            if not (20 <= len(s) <= 180) or CTA_RE.match(s) or s.isupper() or s.count(" ") < 3:
                continue
            if s.endswith("?") or normalize_term(s) in headings:  # FAQ questions and page headings are not claims (found live on a dental site)
                continue
            low = s.lower()
            kind = next((k for k, rx in CLAIM_KINDS if re.search(rx, low)), None)
            if kind is None:
                continue
            if role == "case_study" and kind != "testimonial":
                kind = "case_study_metric" if re.search(r"\d", low) else kind
            if kind in ("benefit",) and re.search(r"\b(we|our)\b", low) and re.search(r"\b(only|unlike|in-house|dedicated|own)\b", low):
                kind = "differentiator"
            k = normalize_term(s)
            if k in claims:
                continue
            claims[k] = {"text": s.rstrip("."), "kind": kind, "source_url": p["url"], "page_role": role or "other",
                         "verification": "unverified_claim" if kind in ("case_study_metric", "rating", "award_certification", "years_in_business",
                                                                         "testimonial", "promotional") else "needs_verification"}
            from app.core import clock
            m = re.search(r"since ((?:19|20)\d{2})|founded in ((?:19|20)\d{2})|established (?:in )?((?:19|20)\d{2})", low)
            if m:
                years.append((int(next(g for g in m.groups() if g)), s, p["url"]))
            m2 = re.search(r"(\d+)\+?\s*years?", low)
            if m2 and kind == "years_in_business" and not m:
                years.append((clock.today().year - int(m2.group(1)), s, p["url"]))
    conflicts = []
    if years and max(y for y, *_ in years) - min(y for y, *_ in years) > 1:
        conflicts.append({"field": "years_in_business", "message": "The website states different founding years / years in business: "
                          + "; ".join(f"“{s[:80]}”" for _y, s, _u in sorted(years)[:4]), "values": sorted({y for y, *_ in years})})
    out = sorted(claims.values(), key=lambda c: (KIND_ORDER.get(c["kind"], 9), len(c["text"])))
    return out, conflicts


def top_differentiators(claims: list[dict], n: int = 6) -> list[dict]:
    """A short, prioritised list for the profile: differentiators and benefits first; promotional superlatives and metrics never."""
    return [c for c in claims if c["kind"] in ("differentiator", "benefit", "award_certification", "years_in_business")][:n]


# ------------------------------------------------------------------------------------------------ geography
STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut",
          "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
          "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
          "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
          "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
          "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
          "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin",
          "WY": "Wyoming", "DC": "District of Columbia"}
STATE_BY_NAME = {v.lower(): k for k, v in STATES.items()}
CITY_ALIASES = {"nyc": ("New York", "NY"), "new york city": ("New York", "NY"), "the big apple": ("New York", "NY"), "la": ("Los Angeles", "CA"),
                "sf": ("San Francisco", "CA"), "philly": ("Philadelphia", "PA"), "dc": ("Washington", "DC"), "washington dc": ("Washington", "DC"),
                "washington, d.c.": ("Washington", "DC"), "nola": ("New Orleans", "LA"), "atl": ("Atlanta", "GA"), "chi-town": ("Chicago", "IL")}
NEIGHBORHOODS = {"manhattan": ("New York", "NY"), "brooklyn": ("New York", "NY"), "queens": ("New York", "NY"), "the bronx": ("New York", "NY"),
                 "bronx": ("New York", "NY"), "staten island": ("New York", "NY"), "harlem": ("New York", "NY"), "soho": ("New York", "NY"),
                 "midtown": ("New York", "NY"), "long island city": ("New York", "NY"), "hollywood": ("Los Angeles", "CA")}
NATIONWIDE_RE = re.compile(r"\b(nationwide|across the (us|u\.s\.|united states|country)|all 50 states|throughout the (us|united states)|"
                           r"across america|national(ly)? (coverage|service))\b", re.I)
WORLD_RE = re.compile(r"\b(worldwide|globally|international(ly)? clients|across the globe|around the world)\b", re.I)
EXPLICIT_AREA_RE = re.compile(r"\b(serving|we serve|proudly serving|service areas?|areas we serve|we cover|covering|located in|based in|"
                              r"offices? in|headquartered in)\b\s*:?\s*([^.]{3,220})", re.I)
CITY_ST_RE = re.compile(r"\b([A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){0,2}),\s*(" + "|".join(STATES) + r")\b(?:\s+(\d{5}))?")
ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
LEAD_IN_RE = re.compile(r"^(?:(?:proudly|now|also|happily)\s+)?(?:serving|servicing|located in|based in|throughout|across|near|in)\s+", re.I)


def canonical_place(raw: str, default_state: str = "") -> dict | None:
    """{label, type, city, state, zip, key} for a place mention; aliases resolve to one key (NYC = New York City = New York, NY)."""
    s = " ".join((raw or "").replace(" ", " ").split()).strip(" ,.;:-")
    s = LEAD_IN_RE.sub("", s)  # "Proudly Serving Scottsdale, AZ" is Scottsdale, AZ
    if not s:
        return None
    low = s.lower()
    if NATIONWIDE_RE.search(low) or low in ("united states", "usa", "us", "u.s.", "united states of america", "america"):
        return {"label": "United States", "type": "country", "city": "", "state": "", "zip": "", "key": "country:us"}
    if re.fullmatch(r"\d{5}(-\d{4})?", s):
        return {"label": s[:5], "type": "zip", "city": "", "state": "", "zip": s[:5], "key": f"zip:{s[:5]}"}
    if low in CITY_ALIASES:
        c, st = CITY_ALIASES[low]
        return {"label": f"{c}, {st}", "type": "city", "city": c, "state": st, "zip": "", "key": f"city:{c.lower()}:{st}", "alias_of": s}
    if low in NEIGHBORHOODS:
        c, st = NEIGHBORHOODS[low]
        return {"label": f"{s.title()} ({c}, {st})", "type": "neighborhood", "city": c, "state": st, "zip": "", "key": f"nbhd:{low}:{st}",
                "parent": f"{c}, {st}"}
    if low in STATE_BY_NAME or s.upper() in STATES and len(s) == 2:
        st = STATE_BY_NAME.get(low) or s.upper()
        return {"label": STATES[st], "type": "state", "city": "", "state": st, "zip": "", "key": f"state:{st}"}
    m = re.fullmatch(r"(.+?),\s*([A-Za-z .]+?)(?:\s+(\d{5}))?", s)
    if m:
        city, st_raw, zp = m.group(1).strip(), m.group(2).strip(), m.group(3) or ""
        st = st_raw.upper() if st_raw.upper() in STATES else STATE_BY_NAME.get(st_raw.lower(), "")
        if st:
            cl = city.lower()
            if cl in CITY_ALIASES:
                city = CITY_ALIASES[cl][0]
            if city.lower() in ("new york city",):
                city = "New York"
            return {"label": f"{city}, {st}", "type": "city", "city": city, "state": st, "zip": zp, "key": f"city:{city.lower()}:{st}"}
    if re.fullmatch(r"[A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){0,2}", s) and default_state:
        return {"label": f"{s}, {default_state}", "type": "city", "city": s, "state": default_state, "zip": "", "key": f"city:{s.lower()}:{default_state}",
                "state_inferred": True}
    return None


AREA_INDEX_RE = re.compile(r"/(service-areas?|areas-we-serve|locations?)/?$", re.I)


def area_index_links(page: dict) -> list[tuple[str, str]]:
    """(place, state or "") for each area page a service-area index links to: /service-area/glendale-az -> ("Glendale", "AZ")."""
    path = (urlparse(page.get("url") or "").path or "").rstrip("/")
    if not AREA_INDEX_RE.search(path + "/"):
        return []
    out = []
    for link in page.get("internal_links") or []:
        m = re.fullmatch(re.escape(path) + r"/([a-z][a-z-]{1,40})/?", urlparse(link).path or "", re.I)
        if not m:
            continue
        words = m.group(1).lower().split("-")
        st = words[-1].upper() if len(words) > 1 and words[-1].upper() in STATES else ""
        name = " ".join(w.capitalize() for w in (words[:-1] if st else words))
        if name and name.lower() not in CHROME_LABELS:
            out.append((f"{name}, {st}" if st else name, st))
    return out


def geography(pages: list[dict], roles: dict, org: dict | None, addr: dict) -> list[dict]:
    """Typed, de-duplicated places, each with its ROLE: business_location, service_area (explicit statement or areaServed), nationwide
    claim, case_study (a place in a case study) or seo_mention (anything else). Only service areas and the business location are proposed
    for targeting, and the team approves the final campaign geography."""
    out: dict[str, dict] = {}
    home_state = (addr.get("region") or "") if addr.get("value") else ""
    brand = htmllib.unescape(str((org or {}).get("node", {}).get("name") or "")).strip()
    brand_re = re.compile(re.escape(brand).replace(r"\&", r"\s*(?:&|and)\s*").replace(r"\ ", r"\s+"), re.I) if len(brand) > 2 else None

    def add(raw, role, url, method, default_state=""):
        place = canonical_place(raw, default_state or home_state)
        if not place:
            return
        k = place["key"]
        prio = {"business_location": 0, "service_area": 1, "nationwide_claim": 2, "case_study": 3, "seo_mention": 4}
        cur = out.get(k)
        rec = {**place, "role": role, "source_url": url, "method": method, "sources": 1}
        if cur is None:
            out[k] = rec
        else:
            cur["sources"] += 1
            if prio[role] < prio[cur["role"]]:
                out[k] = {**rec, "sources": cur["sources"]}
    if addr.get("value"):
        if addr.get("city") and addr.get("region"):
            add(f"{addr['city']}, {addr['region']}", "business_location", addr["source_url"], addr["method"])
        else:
            m = re.search(r",\s*([A-Z][A-Za-z .'-]+),\s*([A-Z]{2})\b", addr["value"])
            if m:
                add(f"{m.group(1)}, {m.group(2)}", "business_location", addr["source_url"], addr["method"])
    if org:
        a = org["node"].get("areaServed")
        for v in (a if isinstance(a, list) else [a] if a else []):
            name = v.get("name") if isinstance(v, dict) else v
            if name:
                add(str(name), "service_area", org["url"], "schema_area_served")
    for p in pages:
        role = roles.get(p["url"], "")
        txt = p.get("main_text") or ""
        if NATIONWIDE_RE.search(txt) and role not in ("case_study", "blog"):
            add("United States", "nationwide_claim", p["url"], "nationwide_statement")
        for m in EXPLICIT_AREA_RE.finditer(txt):
            if role in ("case_study", "blog", "legal", "careers"):
                break
            seg = brand_re.sub(" ", m.group(2)) if brand_re else m.group(2)  # "Parker & Sons serves ..." names no place "Parker"
            hits = list(CITY_ST_RE.finditer(seg))
            for h in hits:
                add(f"{h.group(1)}, {h.group(2)}", "service_area", p["url"], "explicit_service_area_statement")
                if h.group(3):
                    add(h.group(3), "service_area", p["url"], "explicit_service_area_statement")
            if not hits:
                for part in re.split(r",|\band\b|&|/|;", seg):
                    part = part.strip()
                    if ZIP_RE.fullmatch(part) or part.lower() in CITY_ALIASES or part.lower() in NEIGHBORHOODS or part.lower() in STATE_BY_NAME:
                        add(part, "service_area", p["url"], "explicit_service_area_statement")
                    elif re.fullmatch(r"[A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){0,2}", part) and home_state and part.lower() not in CHROME_LABELS:
                        add(part, "service_area", p["url"], "explicit_service_area_statement", home_state)
        for place, st in area_index_links(p):  # a service-area index links one page per area: /service-area/scottsdale
            add(place, "service_area", p["url"], "service_area_page_link", st or home_state)
        mention_role = "case_study" if role == "case_study" else ("service_area" if role == "location" else "seo_mention")
        for h in CITY_ST_RE.finditer(txt):
            add(f"{h.group(1)}, {h.group(2)}", mention_role, p["url"], "place_mention")
        for alias in list(CITY_ALIASES) + list(NEIGHBORHOODS):
            if len(alias) > 2 and re.search(rf"\b{re.escape(alias)}\b", txt, re.I):
                add(alias, mention_role, p["url"], "place_mention")
    return sorted(out.values(), key=lambda x: ({"business_location": 0, "service_area": 1, "nationwide_claim": 2, "case_study": 3,
                                                 "seo_mention": 4}[x["role"]], x["type"], x["label"]))


# ------------------------------------------------------------------------------------------------ everything
# ------------------------------------------------------------------------------------------------ business model and e-commerce
PRICE_RE = re.compile(r"(?:(?P<cur>\$|£|€|USD|CAD|AUD|GBP|EUR)\s?)(?P<amt>\d{1,5}(?:,\d{3})*(?:\.\d{2})?)\b")
CUR_CODE = {"$": "USD", "£": "GBP", "€": "EUR"}
MERCH_LABELS = {"all", "new", "new arrivals", "best sellers", "bestsellers", "sale", "on sale", "featured", "clearance", "deals", "home page",
                "frontpage", "everything", "view all", "shop all", "all products", "products", "collections", "catalog", "gifts"}
SHIP_RE = re.compile(r"\b(?:ship(?:s|ping)?|deliver(?:s|y)?)\s+(?:only\s+)?(?:to|within|across|throughout|in)\s+(?:the\s+)?"
                     r"(?P<r>contiguous (?:united states|us|u\.s\.)|continental (?:united states|us|u\.s\.)|lower 48(?: states)?|united states|"
                     r"usa|u\.s\.a?\.?|us|canada|united kingdom|uk|australia|europe|the eu|worldwide|internationally|all 50 states|"
                     r"most countries|[A-Z][a-z]+(?: [A-Z][a-z]+)?)", re.I)
NO_SHIP_RE = re.compile(r"\b(?:do not|don't|cannot|can't|unable to)\s+ship\s+(?:to\s+)?(?P<r>[^.]{3,80})", re.I)
POLICY_KINDS = [("shipping", r"shipping|delivery"), ("returns", r"return|refund|exchange"), ("pricing", r"pricing|price-match|price"),
                ("warranty", r"warranty|guarantee"), ("terms", r"terms"), ("privacy", r"privacy")]


def _links(pages: list[dict]) -> list[tuple[str, str, str]]:
    """(href, label, found_on) of every internal link, navigation item and footer link on the crawled pages."""
    out = []
    for p in pages:
        for u in p.get("internal_links") or []:
            out.append((u, "", p["url"]))
        for x in p.get("footer_links") or []:
            out.append((x.get("href") or "", x.get("label") or "", p["url"]))
        stack = list(p.get("nav_tree") or [])
        while stack:
            it = stack.pop()
            out.append((it.get("href") or "", it.get("label") or "", p["url"]))
            stack += it.get("children") or []
    return [x for x in out if x[0]]


def _offers(node: dict) -> tuple[float | None, str]:
    off = node.get("offers")
    for o in (off if isinstance(off, list) else [off]):
        if isinstance(o, dict):
            v = o.get("price") or o.get("lowPrice")
            try:
                return (float(str(v).replace(",", "")) if v not in (None, "") else None), str(o.get("priceCurrency") or "")
            except ValueError:
                continue
    return None, ""


def catalogue(pages: list[dict], roles: dict) -> tuple[list[dict], list[dict]]:
    """(products, collections) with evidence. Products come from Product structured data, then from product pages (/products/…) by their
    heading; collections from collection pages and links to them. Store navigation (Shop, Cart, Account, Quick Start…) and merchandising
    labels (Sale, New arrivals) are never products or categories. Nothing is bought, added to a cart or submitted."""
    _, nodes = graph(pages)
    prods: dict[str, dict] = {}
    for node, url in nodes:
        if "product" not in [t.lower() for t in _types(node)] or not isinstance(node.get("name"), str):
            continue
        name = " ".join(htmllib.unescape(node["name"]).split())
        if _bad_service(name) or _norm_label(name) in MERCH_LABELS:
            continue
        price, cur = _offers(node)
        cat = node.get("category")
        prods.setdefault(service_key(name), {
            "name": name, "url": node.get("url") if isinstance(node.get("url"), str) else url, "source_url": url, "method": "schema_product",
            "price": price, "currency": cur, "description": " ".join(str(node.get("description") or "").split())[:240],
            "category": cat if isinstance(cat, str) else "", "brand": ((node.get("brand") or {}).get("name") if isinstance(node.get("brand"), dict)
                                                                       else node.get("brand") if isinstance(node.get("brand"), str) else ""),
            "confidence": 0.9, "evidence": f"Product structured data on {url}"})
    for p in pages:
        if roles.get(p["url"]) != "product":
            continue
        h = next((x for x in (p.get("main_headings") or p.get("h1") or []) if x), "") or (_title_parts(p.get("title") or "")[:1] or [""])[0]
        if not h or _bad_service(h) or service_key(h) in prods:
            continue
        m = PRICE_RE.search(p.get("main_text") or "")
        prods[service_key(h)] = {"name": h, "url": p["url"], "source_url": p["url"], "method": "product_page_heading",
                                 "price": float(m.group("amt").replace(",", "")) if m else None,
                                 "currency": CUR_CODE.get(m.group("cur"), m.group("cur")) if m else "",
                                 "description": (p.get("meta_description") or "")[:240], "category": "", "brand": "", "confidence": 0.65,
                                 "evidence": "Heading of a product page" + (f"; price {m.group(0)} shown on the page" if m else "")}
    cols: dict[str, dict] = {}
    crawled = {p["url"].rstrip("/"): p for p in pages}
    for href, label, on in _links(pages):
        if page_role({"url": href}, pages[0]["url"] if pages else href) != "collection" or not label:
            continue
        n = _norm_label(label)
        if n in MERCH_LABELS or _bad_service(label):
            continue
        page = crawled.get(href.rstrip("/"))
        cols.setdefault(service_key(label), {"name": " ".join(label.split()), "url": href, "source_url": on,
                                             "method": "collection_link" + ("_crawled" if page else ""), "confidence": 0.7 if page else 0.55,
                                             "evidence": f"Link to a product collection on {on}"})
    for p in pages:
        if roles.get(p["url"]) == "collection":
            h = next((x for x in (p.get("main_headings") or p.get("h1") or []) if x), "")
            if h and not _bad_service(h) and _norm_label(h) not in MERCH_LABELS and service_key(h) not in cols:
                cols[service_key(h)] = {"name": h, "url": p["url"], "source_url": p["url"], "method": "collection_page_heading",
                                        "confidence": 0.7, "evidence": "Heading of a collection page"}
    return list(prods.values())[:60], list(cols.values())[:30]


def commerce(pages: list[dict], roles: dict, forms: list[dict]) -> dict:
    """Cart, checkout and account paths, store policies and shipping regions — from links and page text only (never visited for a
    purchase, never submitted)."""
    paths: dict[str, dict] = {}
    policies: dict[str, dict] = {}
    for href, label, on in _links(pages):
        path = urlparse(href).path.lower()
        for kind, rx in (("cart", r"/cart/?$"), ("checkout", r"/checkout"), ("registration", r"create-account|/register|/account/register|/signup"),
                         ("account", r"/account/?$|/my-account|/login|/account/login")):
            if re.search(rx, path) and kind not in paths:
                paths[kind] = {"url": href, "found_on": on, "label": label}
        r = page_role({"url": href}, href)
        if r in ("policy", "legal") or re.search(r"shipping|return|refund|warranty|pricing", (label or "").lower()):
            for kind, rx in POLICY_KINDS:
                if re.search(rx, path + " " + (label or "").lower()) and kind not in policies:
                    policies[kind] = {"kind": kind, "url": href, "label": label, "found_on": on, "read": False, "summary": ""}
                    break
    by_url = {p["url"].rstrip("/"): p for p in pages}
    for pol in policies.values():
        p = by_url.get(pol["url"].rstrip("/"))
        if p:
            pol["read"] = True
            txt = p.get("main_text") or ""
            sent = [s.strip() for s in re.split(r"(?<=[.!?])\s+", txt) if re.search(r"\d|free|within|days|ship|return|refund", s, re.I)]
            pol["summary"] = " ".join(sent[:3])[:400]
    regions: dict[str, dict] = {}
    for p in pages:
        txt = p.get("main_text") or ""
        for m in SHIP_RE.finditer(txt):
            reg = m.group("r").strip()
            if reg.lower() in ("the", "our", "your", "you", "all"):
                continue
            key = reg.lower().replace(".", "")
            key = {"us": "united states", "usa": "united states", "u s": "united states", "uk": "united kingdom"}.get(key, key)
            regions.setdefault(key, {"region": reg, "statement": txt[max(0, m.start() - 60): m.end() + 60].strip(), "source_url": p["url"],
                                     "excluded": False})
        for m in NO_SHIP_RE.finditer(txt):
            regions.setdefault("not:" + m.group("r").lower(), {"region": m.group("r").strip(), "statement": m.group(0), "source_url": p["url"],
                                                              "excluded": True})
    prices = [(m.group(0), p["url"]) for p in pages if roles.get(p["url"]) in ("product", "collection", "home")
              for m in PRICE_RE.finditer(p.get("main_text") or "")]
    add_to_cart = [f for f in forms if f["purpose"] == "checkout"]
    text_cart = [p["url"] for p in pages if re.search(r"\badd to (cart|bag)\b|\bbuy now\b", p.get("main_text") or "", re.I)]
    return {"paths": paths, "policies": list(policies.values()), "shipping_regions": list(regions.values())[:10],
            "prices_seen": len(prices), "price_examples": [x for x, _ in prices[:5]],
            "add_to_cart_pages": sorted({f["page"] for f in add_to_cart} | set(text_cart))[:10]}


MODEL_LABELS = {"ecommerce": "E-commerce (physical products)", "local_service": "Local service business", "b2b_lead_gen": "B2B / lead generation",
                "saas": "SaaS / software subscription", "hybrid": "Hybrid"}
PRIMARY_CONVERSION = {"ecommerce": ("purchase", ["add to cart", "begin checkout", "account registration", "newsletter sign-up"]),
                      "local_service": ("phone call or enquiry/booking form", ["directions", "newsletter sign-up"]),
                      "b2b_lead_gen": ("enquiry / proposal form", ["phone call", "newsletter sign-up"]),
                      "saas": ("trial or demo sign-up", ["account registration", "contact form"])}


def business_model(pages: list[dict], roles: dict, org: dict | None, svc: list[dict], products: list[dict], collections: list[dict],
                   shop: dict, forms: list[dict], addr: dict, geo: list[dict]) -> dict:
    """The business model from observable signals, each with where it was seen. Scores decide; a close second makes it hybrid."""
    sig: dict[str, list[dict]] = defaultdict(list)
    score: Counter = Counter()

    def hit(model: str, pts: int, signal: str, url: str | None = None):
        score[model] += pts
        sig[model].append({"signal": signal, "url": url, "weight": pts})
    _, nodes = graph(pages)
    types = {t.lower() for n, _ in nodes for t in _types(n)}
    schema_products = [p for p in products if p["method"] == "schema_product"]
    if schema_products:
        hit("ecommerce", 3, f"{len(schema_products)} product(s) in Product structured data", schema_products[0]["source_url"])
    prod_pages = [u for u, r in roles.items() if r == "product"]
    if prod_pages:
        hit("ecommerce", 2, f"{len(prod_pages)} product page URL(s) (/products/…)", prod_pages[0])
    if collections:
        hit("ecommerce", 1, f"{len(collections)} product collection(s)", collections[0]["url"])
    if "cart" in shop["paths"] or "checkout" in shop["paths"]:
        k = "cart" if "cart" in shop["paths"] else "checkout"
        hit("ecommerce", 2, f"{k} link", shop["paths"][k]["url"])
    if shop["add_to_cart_pages"]:
        hit("ecommerce", 2, "add-to-cart / buy button", shop["add_to_cart_pages"][0])
    if types & {"onlinestore", "store", "offercatalog"}:
        hit("ecommerce", 2, "store structured data (" + ", ".join(sorted(types & {"onlinestore", "store", "offercatalog"})) + ")")
    if shop["prices_seen"] >= 2:
        hit("ecommerce", 1, f"{shop['prices_seen']} prices on home / product / collection pages")
    if any(s["kind"] in ("shipping", "returns") for s in shop["policies"]):
        hit("ecommerce", 1, "shipping or returns policy", next(s["url"] for s in shop["policies"] if s["kind"] in ("shipping", "returns")))
    if org:
        local = [t for t in _types(org["node"]) if t.lower() not in GENERIC_ORG and t.lower() in ORG_TYPES and t.lower() not in ("onlinestore", "store")]
        if local:
            hit("local_service", 2, f"business type {local[0]} in structured data", org["url"])
    if addr.get("value"):
        hit("local_service", 1, "street address", addr.get("source_url"))  # B2B firms list an office address too: a weak signal
    if any(p.get("tel_hrefs") for p in pages):
        hit("local_service", 1, "click-to-call phone link", next(p["url"] for p in pages if p.get("tel_hrefs")))
    areas = [g for g in geo if g["role"] == "service_area"]
    if areas:
        hit("local_service", 2, f"{len(areas)} stated service area(s)", areas[0].get("source_url"))
    if any(f["purpose"] == "booking" for f in forms):
        hit("local_service", 1, "booking form", next(f["page"] for f in forms if f["purpose"] == "booking"))
    if svc:
        hit("local_service", 1, f"{len(svc)} service(s)")
        hit("b2b_lead_gen", 1, f"{len(svc)} service(s)")
    corpus = " ".join((p.get("main_text") or "")[:3000] + " " + " ".join(p.get("main_headings") or []) for p in pages).lower()
    if any(f["purpose"] == "lead" for f in forms):
        hit("b2b_lead_gen", 1, "enquiry form", next(f["page"] for f in forms if f["purpose"] == "lead"))
    if re.search(r"request a (proposal|quote)|get a proposal|free consultation|schedule a (call|demo)|book a (call|demo)", corpus):
        hit("b2b_lead_gen", 2, "proposal / consultation call to action")
    if any(r == "case_study" for r in roles.values()) or re.search(r"\bcase stud(y|ies)\b|\bour clients\b", corpus):
        hit("b2b_lead_gen", 1, "case studies or client portfolio")
    if re.search(r"\b(agency|b2b|enterprise|for businesses|for teams)\b", corpus):
        hit("b2b_lead_gen", 1, "business-to-business wording")
    if types & {"softwareapplication", "webapplication", "mobileapplication"}:
        hit("saas", 3, "software application structured data")
    if re.search(r"(free trial|start (your )?trial|try (it )?free|per (user|seat)|/user/mo|/mo\b|per month|billed (annually|monthly))", corpus):
        hit("saas", 2, "trial or subscription pricing wording")
    if re.search(r"\b(sign in|log in) to (the )?app\b|app\.[a-z0-9-]+\.[a-z]+", corpus):
        hit("saas", 1, "a web-app sign-in")
    if not score:
        return {"model": None, "label": "Not determined", "confidence": 0, "scores": {}, "signals": {}, "components": [],
                "primary_conversion": None, "secondary_conversions": [], "status": "not_found",
                "evidence": "Too little was read from the website to tell the business model."}
    ranked = score.most_common()
    top, top_s = ranked[0]
    second = ranked[1] if len(ranked) > 1 else (None, 0)
    hybrid = second[0] is not None and second[1] >= 3 and second[1] >= 0.6 * top_s and {top, second[0]} != {"local_service", "b2b_lead_gen"}
    model = "hybrid" if hybrid else top
    comps = [top, second[0]] if hybrid else [top]
    conf = round(min(0.95, top_s / (sum(score.values()) or 1) + (0.1 if top_s >= 5 else 0)), 2)
    prim, sec = PRIMARY_CONVERSION[top]
    return {"model": model, "label": MODEL_LABELS[model] + (" (" + " + ".join(MODEL_LABELS[c] for c in comps) + ")" if hybrid else ""),
            "components": comps, "confidence": conf, "scores": dict(score), "signals": {k: v for k, v in sig.items()},
            "primary_conversion": prim, "secondary_conversions": sec, "status": "inferred",
            "evidence": "; ".join(s["signal"] for s in sig[top][:4])}


PROVENANCE = {"website_states": "The website states this", "independently_verified": "Independently verified",
              "inferred": "Inference (AI or rules), not stated", "not_found": "Not found"}


def review_summary(a: dict) -> list[dict]:
    """A short, human-review summary of what onboarding found, what is inferred and what is missing. Every line is a plain statement with
    its provenance; nothing is presented as verified that was only read from the website."""
    out = []
    bm = a.get("business_model") or {}
    out.append({"topic": "Business model", "provenance": "inferred" if bm.get("model") else "not_found",
                "text": (f"{bm['label']} (confidence {round(bm['confidence'] * 100)}%): {bm['evidence']}. Primary conversion: "
                         f"{bm['primary_conversion']}." if bm.get("model") else bm.get("evidence", "Not determined."))})
    prods, cols = a.get("products") or [], a.get("collections") or []
    if prods or cols:
        priced = [p for p in prods if p.get("price") is not None]
        out.append({"topic": "Products", "provenance": "website_states",
                    "text": f"{len(prods)} product(s) ({len(priced)} with a price) and {len(cols)} collection(s): "
                            + ", ".join([c["name"] for c in cols[:5]] + [p["name"] for p in prods[:5]])[:300]})
    svc = a.get("services") or []
    if svc:
        out.append({"topic": "Services", "provenance": "website_states", "text": f"{len(svc)} offering(s): " + ", ".join(s["name"] for s in svc[:8])})
    elif not (prods or cols):
        out.append({"topic": "Services", "provenance": "not_found", "text": "No services, products or collections were found; add them by hand."})
    shop = a.get("commerce") or {}
    if shop.get("paths"):
        out.append({"topic": "Store paths", "provenance": "website_states",
                    "text": ", ".join(f"{k}: {urlparse(v['url']).path}" for k, v in shop["paths"].items()) + ". Read only: nothing was bought or submitted."})
    if shop.get("policies"):
        out.append({"topic": "Policies", "provenance": "website_states",
                    "text": ", ".join(f"{p['kind']} ({'read' if p['read'] else 'linked, not read'})" for p in shop["policies"])})
    regions = [r for r in shop.get("shipping_regions") or [] if not r["excluded"]]
    if bm.get("model") in ("ecommerce", "hybrid") or regions:
        out.append({"topic": "Shipping regions", "provenance": "website_states" if regions else "not_found",
                    "text": ("Ships to: " + ", ".join(r["region"] for r in regions)) if regions else
                            "No shipping region is stated on the pages read; confirm where the store ships before choosing campaign locations."})
    forms = a.get("lead_form", {}).get("forms") or []
    if forms:
        c = Counter(FORM_TYPES.get(f["purpose"], f["purpose"]) for f in forms)
        out.append({"topic": "Forms", "provenance": "website_states",
                    "text": "; ".join(f"{k} ×{v}" for k, v in c.items()) + ". Registration, newsletter and checkout forms are not lead forms. "
                            "No form was submitted."})
    lead = a.get("lead_form") or {}
    out.append({"topic": "Conversion form", "provenance": "website_states" if lead.get("value") else "not_found",
                "text": (f"{lead['value']}: {lead.get('evidence', '')}" if lead.get("value") else lead.get("evidence", "No enquiry form found."))[:300]})
    claims = a.get("claims") or []
    if claims:
        out.append({"topic": "Claims", "provenance": "website_states",
                    "text": f"{len(claims)} marketing claim(s) are as written on the website, none independently verified."})
    return out


def analyse(pages: list[dict], website: str) -> dict:
    home = pages[0]["url"] if pages else website
    roles = {p["url"]: page_role(p, home) for p in pages}
    for p in pages:  # nav links point to pages that may not have been crawled: classify their URLs too
        for item in p.get("nav_tree") or []:
            for x in [item, *item.get("children", [])]:
                if x.get("href"):
                    roles.setdefault(x["href"], page_role({"url": x["href"]}, home))
    org = organisation(pages, website)
    name = business_name(pages, website, org)
    svc, rejected = services(pages, roles, home)
    addr = address(pages, org, roles)
    lead = lead_form(pages, roles)
    claims, conflicts = selling_points(pages, roles)
    geo = geography(pages, roles, org, addr)
    products, collections = catalogue(pages, roles)
    shop = commerce(pages, roles, lead.get("forms") or [])
    model = business_model(pages, roles, org, svc, products, collections, shop, lead.get("forms") or [], addr, geo)
    if "ecommerce" in model.get("components", []):
        # a store's offerings are its product categories (then its products); weak navigation-only guesses are dropped
        svc = [s_ for s_ in svc if s_["confidence"] >= 0.55]
        have = {service_key(s_["name"]) for s_ in svc}
        for c in (collections or [{**p_, "method": "product"} for p_ in products[:20]]):
            if service_key(c["name"]) not in have:
                have.add(service_key(c["name"]))
                svc.append({"name": c["name"], "group": "Product categories" if collections else "Products", "source_url": c["url"],
                            "method": "store_" + c["method"], "confidence": c["confidence"], "aliases": []})
    cat = category(org, svc, None)
    if cat["value"] is None and "ecommerce" in model.get("components", []):
        cat = _ev("Online store", None, "classified_from_business_model", f"inferred from the business model: {model['evidence']}", 0.5)
    out = {"page_roles": roles, "organisation": ({"name": org["node"].get("name"), "types": _types(org["node"]), "url": org["url"], "why": org["why"]}
                                                  if org else None),
            "name": name, "category": cat, "phone": phone(pages, org, roles), "email": email(pages, org, website, roles),
            "address": addr, "lead_form": lead, "thank_you": thank_you(pages, lead), "tags": tags(pages), "gbp": gbp_candidates(pages, org),
            "services": svc, "rejected_services": rejected, "claims": claims, "top_claims": top_differentiators(claims), "conflicts": conflicts,
            "geography": geo, "business_model": model, "products": products, "collections": collections, "commerce": shop}
    out["review_summary"] = review_summary(out)
    return out


# ------------------------------------------------------------------------------------------------ live-site acceptance checks
BAD_NAME = re.compile(r"^(about|contact|home|main navigation|site navigation|navigation|menu|footer|header|services|blog)\b|"
                      r"\b(page|navigation element|site navigation|webpage)$", re.I)


def acceptance_checks(fields: dict, log: dict, *, expect_name: str = "") -> list[dict]:
    """The reported extraction failures as checks on one onboarding result (used by `cli website-preview --check` on a live site).
    Each: {check, ok, detail}. Reads the result only."""
    out: list[dict] = []

    def add(check: str, ok: bool, detail: str = ""):
        out.append({"check": check, "ok": bool(ok), "detail": detail})
    intel = log.get("intelligence") or {}
    pages = log.get("pages_read") or []
    add("pages were read", len(pages) > 0, f"{len(pages)} page(s)")
    name = (fields.get("name") or {}).get("value") or ""
    add("business name found", bool(name), name or "empty")
    add("business name is not a page or navigation label", bool(name) and not BAD_NAME.search(name.strip()), name)
    if expect_name:
        squash = lambda v: re.sub(r"[^a-z0-9]", "", v.lower())  # noqa: E731  ("SoftwareDevelopersPro" == "Software Developers Pro")
        add("business name matches the expected name", squash(name) == squash(expect_name), f"{name!r} vs {expect_name!r}")
    cat = (fields.get("category") or {}).get("value") or ""
    add("category is not a page/navigation schema type", not cat or (_norm_label(cat).replace(" ", "") not in PAGE_TYPES
                                                                   and "navigation" not in cat.lower() and "page" not in cat.lower()), cat or "empty")
    services = [i["value"] for i in (fields.get("services") or {}).get("items", [])]
    add("services found", len(services) > 0, f"{len(services)} service(s)")
    bad = [f"{s} ({_bad_service(s)})" for s in services if _bad_service(s)]
    add("no navigation, CTA, phone or email item is a service", not bad, ", ".join(bad) or "none")
    keys = [service_key(s) for s in services]
    add("services are not duplicated", len(keys) == len(set(keys)), ", ".join(sorted({s for s in services if keys.count(service_key(s)) > 1})) or "none")
    sp = (fields.get("selling_points") or {}).get("items", [])
    add("no selling point is presented as verified", all(i.get("status") != "verified" for i in sp), f"{len(sp)} selling point(s)")
    add("promotional claims are classified", all(c.get("kind") for c in intel.get("claims", [])), f"{len(intel.get('claims', []))} claim(s)")
    areas = [i["value"] for i in (fields.get("service_areas") or {}).get("items", [])]
    akeys = [(canonical_place(a) or {}).get("key", a.lower()) for a in areas]
    add("service areas are not duplicated", len(akeys) == len(set(akeys)), ", ".join(areas) or "none")
    geo = {g["label"]: g for g in intel.get("geography", [])}
    mixed = [a for a in areas if (geo.get(a) or {}).get("role") in ("nationwide_claim", "case_study", "seo_mention")]
    add("service areas exclude case-study, SEO and nationwide mentions", not mixed, ", ".join(mixed) or "none")
    add("every field carries its evidence", all((fields.get(k) or {}).get("status") for k in fields), "")
    bm = intel.get("business_model") or {}
    add("business model detected", bool(bm.get("model")), f"{bm.get('label', 'not determined')} — {bm.get('evidence', '')}"[:200])
    lead_url = (fields.get("lead_form_url") or {}).get("value") or ""
    bad_lead = [f for f in intel.get("forms", []) if f.get("page") == lead_url and f.get("purpose") not in CONVERSION_FORMS
                and not any(g.get("page") == lead_url and g.get("purpose") in CONVERSION_FORMS for g in intel.get("forms", []))]
    add("the lead form is not a registration, newsletter, login or checkout form", not bad_lead,
        ", ".join(sorted({f["type_label"] for f in bad_lead})) or (lead_url or "no lead form"))
    if "ecommerce" in (bm.get("components") or []):
        add("store: products or collections found", bool(intel.get("products") or intel.get("collections")),
            f"{len(intel.get('products') or [])} product(s), {len(intel.get('collections') or [])} collection(s)")
        chrome = [s_ for s_ in services if _norm_label(s_) in CHROME_LABELS or _norm_label(s_) in MERCH_LABELS]
        add("store navigation (Shop, Cart, Account, Quick Start…) is not an offering", not chrome, ", ".join(chrome) or "none")
        add("store policies found", bool((intel.get("commerce") or {}).get("policies")),
            ", ".join(p["kind"] for p in (intel.get("commerce") or {}).get("policies", [])) or "none")
    add("nothing is presented as independently verified without a second source",
        all((fields.get(k) or {}).get("provenance") != "independently_verified" or "Google Places" in ((fields.get(k) or {}).get("source") or "")
            for k in fields), "")
    return out
