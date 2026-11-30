"""Competitor verification records: one record per competitor domain, from every research source, with the evidence that supports
(or rejects) it. A crawled page, a search result or an AI suggestion is never a verified competitor on its own.

Categories (`status` holds the label):
  Verified Competitor      — its website shows one of the client's services AND there is market-overlap evidence (it appears in Google
                             results for the client's service searches, or is listed in the client's area)
  SERP Overlap             — appears in Google results / ads for the client's service searches; its offerings are not confirmed
  Client Provided          — named by the client; not (yet) confirmed by offering and market evidence
  Unverified Candidate     — found by one source, or its website was opened without showing the client's services
  Directory / Aggregator   — directories, review and listing sites, marketplaces: shown for context, never a competitor
  Unrelated                — publishers, job platforms, social networks, search engines, reference sites, the client itself
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

from app.core.util import normalize_term

VERIFIED_COMPETITOR, SERP_OVERLAP, CLIENT_PROVIDED, CANDIDATE, DIRECTORY, UNRELATED = (
    "Verified Competitor", "SERP Overlap", "Client Provided", "Unverified Candidate", "Directory / Aggregator", "Unrelated")
STATUSES = (VERIFIED_COMPETITOR, SERP_OVERLAP, CLIENT_PROVIDED, CANDIDATE, DIRECTORY, UNRELATED)
VERIFIED = (VERIFIED_COMPETITOR,)
REJECTED = (DIRECTORY, UNRELATED)

# Not a business competing for the client's customers. kind -> (category, patterns)
EXCLUDED = {
    "search engine": (UNRELATED, ("google.", "bing.com", "yahoo.", "duckduckgo.com", "ask.com", "aol.com", "baidu.com", "yandex.", "ecosia.org",
                                  "brave.com")),
    "directory / review site": (DIRECTORY, ("yelp.", "angi.", "angieslist", "yellowpages", "bbb.org", "thumbtack", "homeadvisor", "nextdoor",
                                            "tripadvisor", "mapquest", "porch.com", "houzz.", "expertise.com", "threebestrated", "manta.com",
                                            "chamberofcommerce", "superpages", "bark.com", "networx", "trustpilot", "buildzoom", "fixr.com",
                                            "homeguide", "citysearch", "local.com", "merchantcircle", "birdeye", "zocdoc", "healthgrades", "avvo.com",
                                            "findlaw", "justia", "lawyers.com", "martindale", "clutch.co", "upcity", "designrush", "goodfirms",
                                            "g2.com", "capterra", "softwareadvice", "getapp.", "trustradius", "sortlist", "themanifest", "techbehemoths",
                                            "appfutura", "topdevelopers", "softwareworld", "selectedfirms", "itfirms", "topagencies")),
    "marketplace / retailer": (DIRECTORY, ("amazon.", "ebay.", "etsy.", "walmart.", "homedepot.", "lowes.", "craigslist.", "taskrabbit", "fiverr.",
                                           "upwork.", "toptal.", "freelancer.", "guru.com", "alibaba.", "costco.", "target.com", "bestbuy.")),
    "job platform": (UNRELATED, ("indeed.", "glassdoor", "ziprecruiter", "monster.", "simplyhired", "careerbuilder", "wellfound", "angel.co",
                                 "builtin.com", "dice.com", "jobs.", "careers.", "workable.com", "lever.co", "greenhouse.io")),
    "publisher / media": (UNRELATED, ("forbes.", "businessinsider", "nytimes.", "wsj.", "cnbc.", "techcrunch", "wired.", "entrepreneur.com",
                                      "inc.com", "fastcompany", "theverge", "zdnet", "cnet.", "hbr.org", "investopedia", "hubspot.com",
                                      "searchenginejournal", "searchengineland", "neilpatel.com", "semrush.com", "ahrefs.com", "moz.com",
                                      "wordstream.com", "statista", "gartner")),
    "social network / video": (UNRELATED, ("facebook.", "instagram.", "linkedin.", "x.com", "twitter.", "tiktok.", "youtube.", "pinterest.",
                                           "reddit.", "quora.com", "medium.com", "threads.net", "snapchat.")),
    "education / training": (UNRELATED, ("coursera.", "udemy.", "edx.org", "udacity.", "datacamp.", "codecademy.", "khanacademy.",
                                         "simplilearn.", "geeksforgeeks.", "w3schools.", "tutorialspoint.", "kaggle.com", "deeplearning.ai",
                                         "fast.ai", "pluralsight.", "skillshare.", "bootcamp", "ac.uk")),
    "conference / event": (UNRELATED, ("eventbrite.", "meetup.", "odsc.com", "ai4.io", "reworkevents",
                                       "lu.ma", "10times.", "allconferences")),
    "publisher / blog": (UNRELATED, ("towardsdatascience", "analyticsvidhya", "kdnuggets", "machinelearningmastery", "builtin.com",
                                     "techtarget", "venturebeat", "thenextweb", "readwrite", "dev.to", "hackernoon", "freecodecamp",
                                     "stackoverflow", "github.com", "substack.com")),
    "reference / maps": (UNRELATED, ("wikipedia.", "apple.com", "waze.com", "gov", "edu")),
}


def domain(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    h = urlparse(u if "//" in u else f"https://{u}").hostname or ""
    return h.lower().removeprefix("www.")


def excluded(d: str) -> tuple[str, str] | None:
    """(category, reason) for a domain that is not a business competitor, else None."""
    d = (d or "").lower()
    if not d:
        return None
    for kind, (category, pats) in EXCLUDED.items():
        for p in pats:
            if p in ("gov", "edu"):
                hit = d.endswith("." + p)
            elif p.endswith("."):            # a brand on any TLD or subdomain: google.com, maps.google.co.uk
                hit = d.startswith(p) or f".{p}" in f".{d}"
            elif "." in p:                   # one exact domain (and its subdomains)
                hit = d == p or d.endswith("." + p)
            else:                            # a brand name inside the domain: thumbtack, homeadvisor
                hit = p in d
            if hit:
                return category, (f"{kind} ({d}): a public institution, not a business competitor" if p in ("gov", "edu")
                                  else f"{kind} ({d}): not a business competing for the client's customers")
    return None


NON_PROVIDER_TITLE = (("conference", "conference / event"), ("summit", "conference / event"), ("expo", "conference / event"),
                      ("university", "education / training"), ("college", "education / training"), ("online course", "education / training"),
                      ("courses", "education / training"), ("certification", "education / training"), ("bootcamp", "education / training"),
                      ("tutorial", "education / training"), ("jobs", "job platform"), ("careers", "job platform"),
                      ("directory", "directory / review site"), ("top 10", "publisher / list"), ("best companies", "publisher / list"),
                      ("magazine", "publisher / media"), ("news", "publisher / media"))


def excluded_by_title(title: str | None) -> tuple[str, str] | None:
    """A result whose title shows it is an event, school, job board, list or publisher is not a comparable provider."""
    t = f" {normalize_term(title or '')} "
    for w, kind in NON_PROVIDER_TITLE:
        if f" {w} " in t:
            return (DIRECTORY if kind.startswith("directory") else UNRELATED), f"{kind}: the title “{(title or '')[:80]}” is not a comparable provider"
    return None


def excluded_reason(d: str) -> str | None:
    hit = excluded(d)
    return hit[1] if hit else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build(ctx: dict, result: dict) -> dict:
    """Records for every competitor domain the competitor research saw. `result` is competitor_audit's output."""
    own = domain(ctx.get("website_url") or "")
    services = [s for s in ctx.get("service_names") or []]
    svc_n = [normalize_term(s) for s in services]
    geo = ctx.get("geo") or {}
    places = [normalize_term(p) for p in [ctx.get("city") or "", geo.get("state_name") or "",
                                          *[((a.get("city") or a.get("label")) if isinstance(a, dict) else str(a)) or ""
                                            for a in ctx.get("service_areas") or []]]
              if p and len(normalize_term(p)) > 2 and p != "your area"]
    recs: dict[str, dict] = {}

    def rec(url: str, name: str, source: str, classification: str) -> dict | None:
        d = domain(url)
        if not d:
            return None
        r = recs.get(d)
        if r is None:
            r = recs[d] = {"domain": d, "name": name or d, "url": url if "//" in (url or "") else f"https://{d}",
                           "classification": classification, "discovery_sources": [], "queries": [], "locations": [], "serp_evidence": [],
                           "services_found": [], "service_evidence": [], "website_accessible": None, "geo_overlap_evidence": [],
                           "dataforseo": None, "status": CANDIDATE, "verified": False, "verification_reasons": [], "rejection_reason": None,
                           "evidence_note": "", "timestamp": None}
        if classification == "client_provided":
            r["classification"] = "client_provided"
            r["name"] = name or r["name"]
        if source not in r["discovery_sources"]:
            r["discovery_sources"].append(source)
        return r

    for c in ctx.get("competitors") or []:
        rec(c.get("website_url") or "", c.get("name") or "", "client profile", "client_provided")
    for c in result.get("competitors") or []:  # client competitors whose websites were crawled
        r = rec(c.get("website_url") or "", c.get("name") or "", "client profile", "client_provided")
        if r is None:
            continue
        r["website_accessible"] = bool(c.get("crawl_source")) and c.get("services") is not None
        found = c.get("services") or []
        r["services_found"] = found
        match = [s for s in services if any(normalize_term(s) in normalize_term(f) or normalize_term(f) in normalize_term(s) for f in found)]
        if match:
            r["service_evidence"].append({"source": "website crawl", "detail": f"service pages for {', '.join(match[:4])}"})
    for c in result.get("web_candidates") or []:
        ev = c.get("evidence") or {}
        src = (ev.get("provider") or "web search") if isinstance(ev, dict) else "web search"
        r = rec(c.get("website_url") or "", c.get("name") or "", f"web research ({src})" if "serpapi" != src else "Google results (SerpApi)",
                "discovered")
        if r is None:
            continue
        page = c.get("page") or {}
        if page:
            r["website_accessible"] = bool(page.get("ok"))
            text = normalize_term(" ".join([page.get("title") or "", *(page.get("h1") or [])]))
            match = [s for s, n in zip(services, svc_n) if n and n in text]
            if match:
                r["service_evidence"].append({"source": "website opened", "detail": f"page title/heading names {', '.join(match[:3])}"})
        if isinstance(ev, dict) and ev.get("provider") == "serpapi" and ev.get("query"):
            r["serp_evidence"].append({"provider": "serpapi", "query": ev.get("query"), "location": ev.get("location"),
                                       "position": ev.get("position"), "ad_title": ev.get("ad_title"), "retrieved_at": ev.get("retrieved_at")})
    serp = result.get("serp") or {}
    for o in serp.get("organic_competitors") or []:
        r = rec(f"https://{o['domain']}", o.get("title") or o["domain"], "Google results (SerpApi)", "discovered")
        if r is None:
            continue
        for a in o.get("appearances") or []:
            r["serp_evidence"].append({"provider": "serpapi", "query": a.get("query"), "location": a.get("location"), "position": a.get("position"),
                                       "retrieved_at": a.get("retrieved_at")})
    for ad in serp.get("sponsored_ads") or []:
        if not ad.get("domain") or ad.get("is_client"):
            continue
        r = rec(f"https://{ad['domain']}", ad["domain"], "Google ads (SerpApi)", "discovered")
        if r is not None:
            r["serp_evidence"].append({"provider": "serpapi", "query": ad.get("query"), "location": ad.get("location"), "ad_title": ad.get("title"),
                                       "retrieved_at": ad.get("retrieved_at")})
    for lp in serp.get("local_businesses") or []:
        d = domain(lp.get("website") or "")
        if d and d in recs:
            addr = lp.get("address")
            recs[d]["geo_overlap_evidence"].append({"source": lp.get("source_engine") or "google local",
                                                    "detail": f"listed locally at {addr}" if addr else "listed in local results"})
    for c in ((result.get("dataforseo") or {}).get("competitors") or []):
        r = rec(f"https://{c['domain']}", c.get("name") or c["domain"], "DataForSEO", "discovered")
        if r is None:
            continue
        r["dataforseo"] = {k: c.get(k) for k in ("verified", "shared_keywords", "serp_keywords", "location", "last_updated")}
        if c.get("verified"):
            r["serp_evidence"].append({"provider": "dataforseo", "query": f"{c.get('shared_keywords') or 0} shared ranking keyword(s), "
                                       f"{c.get('serp_keywords') or 0} target keyword(s) ranked", "location": c.get("location"),
                                       "retrieved_at": c.get("last_updated")})
    for r in recs.values():
        # search results requested for another country are not evidence for this market (never "Ca Mau, Vietnam" for California)
        from app.services.geo_normalize import in_country
        kept = [e for e in r["serp_evidence"] if in_country(e.get("location"), geo.get("country_name") or "United States")]
        if len(kept) < len(r["serp_evidence"]):
            r["excluded_evidence"] = [{"reason": "search location outside the business's country", "location": e.get("location"),
                                       "query": e.get("query")} for e in r["serp_evidence"] if e not in kept]
            r["serp_evidence"] = kept
        _decide(r, own, places)
    out = sorted(recs.values(), key=lambda r: (STATUSES.index(r["status"]), r["classification"] != "client_provided", r["domain"]))
    return {"records": out, "counts": counts(out), "statuses": list(STATUSES),
            "policy": "A verified competitor offers the client's services (its website shows them) AND shares the market (it appears in "
                      "Google results for the client's service searches, or is listed in the client's area). Search overlap alone, an opened "
                      "page or an AI suggestion is never a verified competitor. Directories, publishers, job platforms and social networks "
                      "are listed separately and never counted as competitors."}


def _decide(r: dict, own: str, places: list[str]) -> None:
    r["timestamp"] = next((e.get("retrieved_at") for e in r["serp_evidence"] if e.get("retrieved_at")), None) or _now()
    for e in r["serp_evidence"]:
        if e.get("query"):
            r["queries"].append(e["query"])
        if e.get("location"):
            r["locations"].append(e["location"])
    r["queries"] = list(dict.fromkeys(r["queries"]))[:10]
    r["locations"] = list(dict.fromkeys(r["locations"]))[:5]
    if r["domain"] == own:
        r.update(status=UNRELATED, rejection_reason="this is the client's own website", verified=False)
        return
    # a search result's title can show an event, school, job board or list; a competitor the client named is judged by its domain only
    hit = excluded(r["domain"]) or (excluded_by_title(r.get("name")) if r.get("classification") != "client_provided" else None)
    if hit:
        r.update(status=hit[0], rejection_reason=hit[1], verified=False)
        return
    if r["website_accessible"] is False and not r["serp_evidence"]:
        r["evidence_note"] = "website could not be opened"
    serp_ok = bool(r["serp_evidence"])
    offers = bool(r["website_accessible"]) and bool(r["service_evidence"])
    from app.services.geo_normalize import place_in
    geo = r["geo_overlap_evidence"] or [{"source": "SERP location", "detail": loc} for loc in r["locations"]
                                         if any(place_in(normalize_term(loc), p) for p in places)]
    r["geo_overlap_evidence"] = geo
    reasons = []
    if offers:
        reasons.append(r["service_evidence"][0]["detail"])
    if serp_ok:
        reasons.append(f"appears in Google results for {len(r['queries']) or 1} of the client's service search(es)")
    if geo:
        reasons.append(f"same market: {geo[0]['detail']}")
    r["verification_reasons"] = reasons
    if offers and (serp_ok or geo):
        r["status"], r["verified"] = VERIFIED_COMPETITOR, True
    elif serp_ok and r["website_accessible"] and not offers:
        r["status"], r["verified"] = CANDIDATE, False
        r["evidence_note"] = "appears for the client's searches, but its website does not show the client's services (a publisher or list?)"
    elif serp_ok:
        r["status"], r["verified"] = SERP_OVERLAP, False
        r["evidence_note"] = "search overlap only: its offerings were not confirmed"
    elif r["classification"] == "client_provided":
        r["status"], r["verified"] = CLIENT_PROVIDED, False
        r["evidence_note"] = ("offers the client's services; no market-overlap evidence yet" if offers else
                              "named by the client; not yet confirmed by offering and market evidence")
    else:
        r["status"], r["verified"] = CANDIDATE, False
        r["evidence_note"] = ("offers the client's services; no market-overlap evidence" if offers else
                              "website opened; the client's services were not found" if r["website_accessible"] else "named by one source; nothing checked")


def counts(records: list[dict]) -> dict:
    """One count per category (a record is in exactly one); `verified` counts verified direct competitors only."""
    by = {s: sum(1 for r in records if r["status"] == s) for s in STATUSES}
    return {"discovered": len(records), "verified": by[VERIFIED_COMPETITOR], "serp_overlap": by[SERP_OVERLAP],
            "client_provided_unverified": by[CLIENT_PROVIDED], "candidates": by[CANDIDATE], "directories": by[DIRECTORY], "unrelated": by[UNRELATED],
            "rejected": by[DIRECTORY] + by[UNRELATED],
            "client_provided": sum(1 for r in records if r["classification"] == "client_provided"), "by_status": by}