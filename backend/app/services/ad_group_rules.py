"""Tightly themed ad groups: deterministic rules for the keywords of each Google Search ad group.

Rules (counted on unique keyword TEXTS: the same text in PHRASE and EXACT is one keyword idea, two criteria):
  * 5-20 closely related keywords per ad group (settings `adgroups.min_keywords` / `adgroups.max_keywords`).
  * One service and one search intent per group: a keyword naming a different active service is off-theme.
  * One geography per group: keywords naming two different places are not mixed in one group.
  * No duplicates or near-duplicates inside a group (same words in another order, plural, filler words), and no keyword shared by two groups.

Fewer than five genuinely relevant keywords is NEVER fixed with filler: the group is reported as needing more research, restructuring, or a
documented exception (a reason recorded on the plan). More than twenty strong keywords are split into sub-themes only when every resulting
group still has at least five keywords; otherwise the strongest twenty are kept and the rest are listed as dropped with the reason.
Keyword strength comes from measured research metrics only (volume, CPC, relevance); a missing metric ranks last, it is never invented.
"""
from __future__ import annotations

from app.core.util import normalize_term
from app.services.keyword_classify import near_key, place_in

MIN_KEYWORDS, MAX_KEYWORDS = 5, 20

# Sub-themes a large group can be split into (first match wins). Order matters: urgency and price intent are distinct searches.
THEMES = (
    ("Emergency", ("emergency", "24 hour", "24/7", "same day", "urgent", "after hours", "weekend")),
    ("Pricing & quotes", ("cost", "price", "prices", "pricing", "quote", "quotes", "estimate", "estimates", "rates", "cheap", "affordable")),
    ("Repair", ("repair", "repairs", "fix", "fixing", "broken", "leak", "leaking")),
    ("Installation & replacement", ("install", "installation", "installer", "replace", "replacement", "new")),
    ("Near me & local", ("near me", "nearby", "local", "in my area")),
)


def limits(db=None) -> tuple[int, int]:
    if db is None:
        return MIN_KEYWORDS, MAX_KEYWORDS
    from app.services import settings_service
    lo = int(settings_service.get_value("adgroups.min_keywords", MIN_KEYWORDS, db))
    hi = int(settings_service.get_value("adgroups.max_keywords", MAX_KEYWORDS, db))
    return max(1, lo), max(lo, hi)


def theme_of(text: str) -> str:
    n = f" {normalize_term(text)} "
    for name, words in THEMES:
        if any(f" {w} " in n for w in words):
            return name
    return "Core service"


def services_named(text: str, services: list[str]) -> set[str]:
    """Active services whose full name appears in the keyword (longest names first, so 'drain cleaning' is not also 'cleaning')."""
    n = f" {normalize_term(text)} "
    found: set[str] = set()
    for s in sorted({normalize_term(x) for x in services if x}, key=len, reverse=True):
        if f" {s} " in n and not any(f" {s} " in f" {f} " for f in found):
            found.add(s)
    return found


def own_service(group_name: str, group_service: str | None, services: list[str]) -> str | None:
    if group_service:
        return normalize_term(group_service)
    hits = services_named(group_name, services)
    return next(iter(hits)) if len(hits) == 1 else None


def strength(row: dict | None) -> tuple:
    """Sort key (higher is stronger) from MEASURED research values only. Unmeasured keywords rank after measured ones."""
    if not row:
        return (0, -1, -1.0)
    vol = row.get("avg_monthly_searches")
    measured = isinstance(vol, (int, float))
    rel = row.get("relevance_score") or row.get("rank_score") or 0
    return (1 if measured else 0, vol if measured else -1, float(rel or 0))


def assess_group(name: str, keywords: list[dict], services: list[str], *, service: str | None = None, exception: str = "",
                 lo: int = MIN_KEYWORDS, hi: int = MAX_KEYWORDS) -> dict:
    """The keyword-structure facts of one ad group and its status: ok, too_few (needs research / restructuring), exception, too_many."""
    texts: list[str] = []
    for k in keywords:
        t = normalize_term(k.get("text", ""))
        if t and t not in texts:
            texts.append(t)
    near: dict[str, str] = {}
    near_dups: list[dict] = []
    for t in texts:
        nk = near_key(t)
        if nk in near:
            near_dups.append({"keyword": t, "duplicate_of": near[nk]})
        else:
            near[nk] = t
    own = own_service(name, service, services)
    off_theme = []
    for t in texts:
        named = services_named(t, services)
        other = sorted(s for s in named if s != own)
        if own and other and own not in named:
            off_theme.append({"keyword": t, "names_service": other[0]})
    named_all = {s for t in texts for s in services_named(t, services)}
    mixed_services = sorted(named_all) if (own is None and len(named_all) > 1) else []
    places = sorted({p for t in texts if (p := place_in(t))})
    n = len(texts)
    if n > hi:
        status, why = "too_many", f"{n} keywords: over the {hi}-keyword maximum. Split into sub-themes or remove the weakest."
    elif n < lo and exception.strip():
        status, why = "exception", f"{n} keywords (fewer than {lo}): documented exception: {exception.strip()}"
    elif n < lo:
        status, why = "too_few", (f"{n} genuinely relevant keyword(s) (fewer than {lo}). This ad group needs further keyword research, merging "
                                  "into a related group, or a documented exception. Filler keywords are never added to reach the minimum.")
    else:
        status, why = "ok", f"{n} keywords (within {lo}-{hi})"
    return {"ad_group": name, "service": own, "keyword_count": n, "criteria_count": len(keywords), "min": lo, "max": hi,
            "status": status, "status_reason": why, "near_duplicates": near_dups, "off_theme": off_theme,
            "mixed_services": mixed_services, "places": places, "mixed_locations": len(places) > 1,
            "themes": sorted({theme_of(t) for t in texts}), "exception": exception.strip()}


def cross_group_overlaps(groups: list[dict]) -> list[dict]:
    """Keywords (or near-duplicates) used in more than one ad group."""
    owners: dict[str, list[tuple[str, str]]] = {}
    for g in groups:
        for t in {normalize_term(k.get("text", "")) for k in g.get("keywords", [])}:
            if t:
                owners.setdefault(near_key(t), []).append((g["name"], t))
    out = []
    for _nk, hits in owners.items():
        if len({gname for gname, _ in hits}) > 1:
            out.append({"keywords": sorted({t for _, t in hits}), "ad_groups": sorted({gname for gname, _ in hits}),
                        "exact": len({t for _, t in hits}) == 1})
    return out


def structure_report(draft: dict, services: list[str], *, exceptions: dict | None = None, db=None) -> dict:
    lo, hi = limits(db)
    exceptions = exceptions if exceptions is not None else (draft.get("ad_group_exceptions") or {})
    groups = draft.get("ad_groups") or ([draft] if "keywords" in draft else [])
    rows = [assess_group(g.get("name", ""), g.get("keywords", []), services, service=g.get("service"),
                         exception=exceptions.get(g.get("name", ""), ""), lo=lo, hi=hi) for g in groups]
    return {"min": lo, "max": hi, "ad_groups": rows, "overlaps": cross_group_overlaps(groups), "totals": totals(draft),
            "needs_attention": [r["ad_group"] for r in rows if r["status"] in ("too_few", "too_many") or r["off_theme"] or r["mixed_locations"]]}


def totals(draft: dict) -> dict:
    """One way of counting, used by every summary: unique keywords per ad group (as the 5-20 rule counts them) and keyword
    criteria (keyword + match type, as Google Ads creates them). The campaign total is the sum of the groups, so they always reconcile;
    a keyword used in two groups is listed (it is counted in each group it is in)."""
    groups = (draft or {}).get("ad_groups") or ([draft] if (draft or {}).get("keywords") else [])
    per, owners = [], {}
    for g in groups:
        texts = {normalize_term(k.get("text", "")) for k in g.get("keywords") or [] if normalize_term(k.get("text", ""))}
        per.append({"ad_group": g.get("name", ""), "keywords": len(texts), "criteria": len(g.get("keywords") or [])})
        for t in texts:
            owners.setdefault(t, []).append(g.get("name", ""))
    return {"ad_groups": len(groups), "keywords": sum(x["keywords"] for x in per), "criteria": sum(x["criteria"] for x in per),
            "distinct_keywords": len(owners), "per_group": per,
            "in_several_groups": sorted(t for t, o in owners.items() if len(o) > 1)}


US_STATES = frozenset("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI "
                      "SC SD TN TX UT VT VA WA WV WI WY DC".split())
ENGLISH_2 = frozenset("me in or ok hi oh id".split())  # state codes that are also everyday words ("near me")
SMALL_WORDS = frozenset("a an and or of in on for to the with at by near".split())


def keyword_headline(text: str) -> str:
    """'braces cost near me' -> 'Braces Cost Near Me'; 'dentist frisco tx' -> 'Dentist Frisco TX'."""
    words = text.split()
    out = []
    for i, w in enumerate(words):
        if len(w) == 2 and i == len(words) - 1 and i and w.upper() in US_STATES and w.lower() not in ENGLISH_2:  # "frisco tx"
            out.append(w.upper())
        elif i and w.lower() in SMALL_WORDS - {"near"}:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def themed_ad(ad: dict, keywords: list[dict], theme: str, *, own: int = 4, max_len: int = 30) -> dict:
    """The parent ad rewritten for one split ad group: it leads with headlines made from the group's own keywords, and parent headlines
    about another sub-theme (e.g. pricing in the "Near me" group) are dropped. Descriptions and paths stay. No AI call."""
    from app.services.ad_policy import policy_issues_for_text
    seen: set[str] = set()
    heads: list[str] = []

    def add(h: str) -> None:
        k = h.lower().strip()
        if h and k not in seen and len(h) <= max_len and not policy_issues_for_text(h, "headline"):
            seen.add(k)
            heads.append(h)
    for k in keywords:
        if len(heads) >= own:
            break
        add(keyword_headline(k["text"]))
    parent = list(ad.get("headlines") or [])
    for h in parent:
        if theme_of(h) in ("Core service", theme):
            add(h)
    for h in parent:  # never fewer than Google's minimum of 3
        if len(heads) >= 3:
            break
        add(h)
    return {**ad, "headlines": heads[:15]}


def split_by_theme(name: str, keywords: list[dict], lo: int = MIN_KEYWORDS) -> list[tuple[str, list[dict]]] | None:
    """Split a large group into sub-themes when every sub-theme has at least `lo` unique keywords; otherwise None (no split justified)."""
    buckets: dict[str, list[dict]] = {}
    for k in keywords:
        buckets.setdefault(theme_of(k["text"]), []).append(k)
    if len(buckets) < 2:
        return None
    if any(len({normalize_term(k["text"]) for k in ks}) < lo for ks in buckets.values()):
        return None
    return [(f"{name} — {theme}" if theme != "Core service" else name, ks) for theme, ks in buckets.items()]


def validation_issues(groups: list[dict], services: list[str], exceptions: dict, *, lo: int, hi: int) -> tuple[list[dict], list[dict]]:
    """(errors, warnings) for validation.py. Over the maximum blocks; everything else is a warning a person resolves without filler."""
    errors, warnings = [], []
    for g in groups:
        r = assess_group(g["name"], g["keywords"], services, service=g.get("service"), exception=exceptions.get(g["name"], ""), lo=lo, hi=hi)
        if r["status"] == "too_many":
            errors.append({"code": "AD_GROUP_TOO_MANY_KEYWORDS", "message": f"Ad group '{g['name']}': {r['status_reason']}", "field": g["name"]})
        elif r["status"] == "too_few":
            warnings.append({"code": "AD_GROUP_TOO_FEW_KEYWORDS", "message": f"Ad group '{g['name']}': {r['status_reason']}", "field": g["name"]})
        for o in r["off_theme"]:
            warnings.append({"code": "AD_GROUP_OFF_THEME", "message": f"Ad group '{g['name']}': '{o['keyword']}' is about the service "
                             f"'{o['names_service']}', not this group's service. Move it to that service's ad group.", "field": o["keyword"]})
        if r["mixed_services"]:
            warnings.append({"code": "AD_GROUP_MIXED_SERVICES", "message": f"Ad group '{g['name']}' mixes services {r['mixed_services']}: "
                             "use one ad group per service.", "field": g["name"]})
        if r["mixed_locations"]:
            warnings.append({"code": "AD_GROUP_MIXED_LOCATIONS", "message": f"Ad group '{g['name']}' combines keywords for different places "
                             f"{r['places']}: keep one geography per ad group.", "field": g["name"]})
        for d in r["near_duplicates"]:
            warnings.append({"code": "AD_GROUP_NEAR_DUPLICATE", "message": f"Ad group '{g['name']}': '{d['keyword']}' is a near-duplicate of "
                             f"'{d['duplicate_of']}'.", "field": d["keyword"]})
    return errors, warnings
