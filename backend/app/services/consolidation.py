"""Rule-based consolidation of the Main AI's draft.

The Main AI drafts once. Code then builds the final plan from evidence: a keyword is kept only with research evidence for its service
(exact/phrase only, no cross-group or near-duplicate overlap), ad text must pass the editorial and claim rules, the budget split and
bidding are decided by code, and every dropped item is recorded with its reason. Nothing here calls an AI.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.adapters import registry
from app.core.util import normalize_term
from app.services import ai_service

CLAIM_TRIGGERS = ("#1", "best", "top rated", "guarantee", "cheapest", "lowest", "award", "free", "no fee")
PHONE = re.compile(r"\d{3}[\s.\-)]*\d{3}[\s.\-]*\d{4}")


def _allocation(groups: list[dict], table: list[dict]) -> dict:
    """The budget split by evidence (budget_analysis.allocate), never an unexplained equal share; the reason of each share alongside."""
    from app.services import budget_analysis
    alloc = budget_analysis.allocate({"ad_groups": groups}, table)
    return {"budget_allocation": [{"ad_group": a["ad_group"], "percent": a["percent"]} for a in alloc],
            "budget_allocation_basis": {a["ad_group"]: a["basis"] for a in alloc}}


# ------------------------------------------------------------------------------------------ ad scoring
def ad_problems(ad: dict, verified_claims: list[str]) -> list[str]:
    verified = " ".join(verified_claims).lower()
    out = []
    for h in ad.get("headlines", []):
        if len(h) > 30:
            out.append(f"headline too long: {h}")
        if "!" in h:
            out.append(f"exclamation mark: {h}")
        if PHONE.search(h):
            out.append(f"phone number in headline: {h}")
        low = h.lower()
        out += [f"unverified claim '{w}': {h}" for w in CLAIM_TRIGGERS if w in low and w not in verified]
    for d in ad.get("descriptions", []):
        if len(d) > 90:
            out.append(f"description too long: {d[:30]}…")
        low = d.lower()
        out += [f"unverified claim '{w}' in description" for w in CLAIM_TRIGGERS if w in low and w not in verified]
    return out


def _clean_headlines(ad: dict, verified_claims: list[str]) -> list[str]:
    """Headlines that individually pass the editorial and claim rules."""
    keep = []
    for h in ad.get("headlines", []):
        if not ad_problems({"headlines": [h], "descriptions": []}, verified_claims):
            keep.append(h)
    return keep


def clean_ad(ad: dict | None, verified_claims: list[str]) -> tuple[dict, dict]:
    """The Main AI's ad with every headline / description that breaks the editorial or claim rules removed, provided the ad keeps Google's
    minimum (3 headlines, 2 descriptions); otherwise it is kept unchanged (the validator then reports it)."""
    base = dict(ad or {})
    heads = _clean_headlines(base, verified_claims)
    descs = [d for d in base.get("descriptions", []) if not ad_problems({"headlines": [], "descriptions": [d]}, verified_claims)]
    dropped = [h for h in base.get("headlines", []) if h not in heads]
    if len(heads) < 3 or len(descs) < 2:
        return base, {"problems": len(ad_problems(base, verified_claims)), "fallback": "kept unchanged: too few valid lines after filtering"}
    base["headlines"], base["descriptions"] = heads[:15], descs[:4]
    return base, {"problems": len(ad_problems(ad or {}, verified_claims)), "dropped_headlines": dropped}


# ------------------------------------------------------------------------------------------ keyword evidence
def keyword_evidence(table: list[dict]) -> tuple[dict[str, set[str]], set[str]]:
    """service name → normalized SERVICE keywords from research; set of IRRELEVANT keywords."""
    by_service: dict[str, set[str]] = {}
    irrelevant: set[str] = set()
    for r in table:
        n = normalize_term(r.get("keyword", ""))
        if r.get("label") == "SERVICE":
            by_service.setdefault(normalize_term(r.get("service") or ""), set()).add(n)
        elif r.get("label") == "IRRELEVANT":
            irrelevant.add(n)
    return by_service, irrelevant


def _kw_ok(text: str, service: str, evidence: dict[str, set[str]], irrelevant: set[str]) -> tuple[bool, str]:
    n = normalize_term(text)
    if not n:
        return False, "empty"
    if n in irrelevant or any(w in irrelevant for w in n.split()):
        return False, "labelled irrelevant by research"
    if n in evidence.get(normalize_term(service), set()):
        return True, "research: SERVICE keyword for this service"
    sv = set(normalize_term(service).split())
    if sv and sv <= set(n.split()):
        return True, "contains the full service name"
    return False, "no research evidence for this service"


def _split_if_justified(g: dict, info: dict, seen: set) -> list[tuple[dict, dict]]:
    """More than the maximum strong keywords: split into sub-theme ad groups (same landing page and ad, flagged for theme-specific copy)
    when every sub-theme keeps at least the minimum; otherwise keep the strongest and list the rest as dropped with the reason."""
    from app.services import ad_group_rules
    overflow = info.pop("overflow", [])
    if not overflow:
        return [(g, info)]
    allk = [{"text": k["text"], "match_type": k["match_type"]} for k in info["kept"]] + \
           [{"text": k["text"], "match_type": k["match_type"]} for k in overflow]
    parts = ad_group_rules.split_by_theme(g["name"], allk)
    if parts and all(len({k["text"] for k in ks}) <= ad_group_rules.MAX_KEYWORDS for _, ks in parts):
        for k in overflow:
            seen.update({(k["text"], k["match_type"]), ("text", k["text"])})
        out = []
        for name, ks in parts:
            texts = {k["text"] for k in ks}
            theme = ad_group_rules.theme_of(" ".join(k["text"] for k in ks)) if name != g["name"] else "Core service"
            ads = [ad_group_rules.themed_ad(a, ks, theme) if name != g["name"] and a.get("headlines") else a for a in g.get("ads") or []]
            out.append(({**g, "name": name, "keywords": ks, "split_from": g["name"], "ads": ads},
                        {**info, "kept": [k for k in info["kept"] + overflow if k["text"] in texts], "split_from": g["name"],
                         "dropped": info["dropped"] if name == parts[0][0] else []}))
        return out
    info["dropped"] = info["dropped"] + [{"keyword": k["text"], "match_type": k["match_type"],
                                          "reason": f"over the {ad_group_rules.MAX_KEYWORDS}-keyword maximum; a sub-theme split is not justified "
                                                    "(each sub-theme would have fewer than the minimum)"} for k in overflow]
    return [(g, info)]


def consolidate_group(group: dict, table: list[dict], verified_claims: list[str], seen: set,
                      limit: int | None = None) -> tuple[dict, dict]:
    """One ad group from the Main AI's proposal, by rules: research evidence, no broad match, no duplicate or near-duplicate inside the group or
    across groups, strongest measured keywords first, at most `limit` (default ad_group_rules.MAX_KEYWORDS) unique keyword texts. Strong
    keywords beyond the cap are returned in info["overflow"] so the caller can split the group by sub-theme when that is justified."""
    from app.services import ad_group_rules
    from app.services.keyword_classify import near_key
    limit = limit or ad_group_rules.MAX_KEYWORDS
    research = {normalize_term(r.get("keyword", "")): r for r in table}
    service = group["service"]
    evidence, irrelevant = keyword_evidence(table)
    order: list[tuple[str, str]] = []
    for k in group.get("keywords", []):
        key = (normalize_term(k["text"]), k["match_type"])
        if key not in order:
            order.append(key)
    # strongest first: measured search volume and relevance (unmeasured keywords last, never estimated)
    order.sort(key=lambda k: ad_group_rules.strength(research.get(k[0])), reverse=True)
    kept, dropped, overflow = [], [], []
    kept_texts: dict[str, str] = {}  # near key -> kept text (inside this group)
    for key in order:
        text, mt = key
        if mt == "BROAD":
            dropped.append({"keyword": text, "match_type": mt, "reason": "broad match is only allowed as an approved experiment"})
            continue
        ok, why = _kw_ok(text, service, evidence, irrelevant)
        if not ok:
            dropped.append({"keyword": text, "match_type": mt, "reason": why})
            continue
        if key in seen or (("text", text) in seen and text not in kept_texts.values()):
            dropped.append({"keyword": text, "match_type": mt, "reason": "already used in another ad group (overlap)"})
            continue
        nk = near_key(text)
        if nk in kept_texts and kept_texts[nk] != text:
            dropped.append({"keyword": text, "match_type": mt, "reason": f"near-duplicate of '{kept_texts[nk]}' in this ad group"})
            continue
        if ("near", nk) in seen and nk not in kept_texts:
            dropped.append({"keyword": text, "match_type": mt, "reason": "near-duplicate of a keyword in another ad group (overlap)"})
            continue
        if text not in kept_texts.values() and len(set(kept_texts.values())) >= limit:
            overflow.append({"text": text, "match_type": mt, "evidence": why})
            continue
        seen.update({key, ("text", text), ("near", nk)})
        kept_texts[nk] = text
        kept.append({"text": text, "match_type": mt, "evidence": why})
    ad, ad_info = clean_ad(group["ads"][0], verified_claims) if group.get("ads") else ({}, {})
    out = {"name": group["name"], "service": service, "landing_page": group["landing_page"],
           "keywords": [{"text": k["text"], "match_type": k["match_type"]} for k in kept],
           "negatives": sorted({normalize_term(n) for n in group.get("negatives", [])}),
           "ads": [ad] if ad else []}
    info = {"service": service, "kept": kept, "dropped": dropped, "ad": ad_info, "overflow": overflow}
    return out, info


# ------------------------------------------------------------------------------------------ run
def _reason(exc: Exception) -> str:
    """A provider's failure in plain words: the app's own message as written (it already names the provider and the cause);
    the exception type only for unexpected errors."""
    from app.core.errors import AppError
    if isinstance(exc, AppError):
        return exc.message.removesuffix("; nothing was executed")[:600]
    return f"{type(exc).__name__}: {str(exc)[:500]}"


def _draft(db, provider, purpose, payload, task_id):
    if purpose == "DRAFT_CAMPAIGN":  # sized to the provider's token limits: one request, or a staged draft on a shared plan
        from app.services import drafting
        parsed, run, info = drafting.draft_campaign(db, payload, provider=provider, label=ai_service.provider_display(provider), task_id=task_id)
        run.drafting = info  # (transient: reported in the draft record)
        return parsed.model_dump(), run
    parsed, run = ai_service.generate(db, purpose, payload, task_id=task_id, provider=provider, label=ai_service.provider_display(provider))
    return parsed.model_dump(), run


def run(db: Session, *, scope: str, payload: dict, table: list[dict], verified_claims: list[str], conversion_bidding: bool | None,
        task_id: str | None) -> dict:
    """The Main AI's draft, consolidated by rules. Returns {draft, record, draft_run_id}."""
    purpose = {"CAMPAIGN": "DRAFT_CAMPAIGN", "AD_GROUP": "DRAFT_AD_GROUP"}[scope]
    provider = registry.get("ai")  # not configured -> IntegrationNotConfigured, raised to the caller (no stand-in, no other provider)
    try:
        draft, run_ = _draft(db, provider, purpose, payload, task_id)
    except Exception as exc:  # noqa: BLE001 - reported with the provider's own words; nothing is created
        raise ai_service.AIOutputInvalid(f"The Main AI did not produce a valid draft; nothing was created. {_reason(exc)}",
                                         details={"providers": {"main": _reason(exc)}}) from exc
    seen: set = set()
    notes = []
    if scope == "CAMPAIGN":
        allowed = {normalize_term(s["name"]) for s in payload.get("services", [])}
        groups, infos = [], []
        for g_in in draft.get("ad_groups", []):
            if allowed and normalize_term(g_in["service"]) not in allowed:
                notes.append(f"Dropped ad group for '{g_in['service']}': not one of the client's active services")
                continue
            g, info = consolidate_group(g_in, table, verified_claims, seen)
            for g2, info2 in _split_if_justified(g, info, seen):
                groups.append(g2)
                infos.append(info2)
        # 'free' is a default negative only when the business offers nothing free (a free consultation / estimate is a real offer)
        offers_free = any(re.search(r"free|no[- ]cost|complimentary", str(v), re.I) for v in verified_claims)
        negatives = sorted({normalize_term(n) for n in draft.get("campaign_negatives", [])}
                           | {normalize_term(r["keyword"]) for r in table if r.get("label") == "IRRELEVANT"}
                           | ({"jobs", "diy"} if offers_free else {"jobs", "diy", "free"}))
        # a proposed negative is kept only if it blocks none of the plan's keywords (broad-match rule: all its words in the keyword)
        active_kw = [normalize_term(k["text"]) for g in groups for k in g["keywords"]]
        negatives = [n for n in negatives if n and not any(set(n.split()) <= set(k.split()) for k in active_kw)]
        callouts = [c for c in draft.get("callouts") or []
                    if len(c) <= 25 and any(normalize_term(c) in normalize_term(v) or normalize_term(v) in normalize_term(c) for v in verified_claims)]
        final = {**draft, "bidding_strategy": "MAXIMIZE_CLICKS" if conversion_bidding is False else "MAXIMIZE_CONVERSIONS",  # False = confirmed: nothing is recording
                 "ad_groups": groups, "campaign_negatives": negatives[:60],
                 **_allocation(groups, table),
                 "callouts": sorted(callouts)[:4],
                 "rationale": ("Consolidated by rules from the Main AI's draft. Keywords kept only with research evidence "
                               "(exact/phrase only, no cross-group overlap); ad lines that break the editorial or claim rules removed; claims limited "
                               "to the verified list; bidding and budget split set by code.")}
    else:
        final, info = consolidate_group(draft, table, verified_claims, seen)
        infos = [info]
    record = {"providers": {"internal": {"provider": ai_service.provider_display(provider), "role": "main", "source": provider.source,
                                         "model": run_.model, "run_id": run_.id, "prompt": f"{run_.prompt_template_id}@{run_.prompt_version}",
                                         "drafting": getattr(run_, "drafting", None)}},
              "input_hash": run_.input_hash, "draft": draft, "errors": {},
              "consolidation": {"rules": ["exact/phrase keywords only", "keyword needs research evidence for its service",
                                          "no keyword in two ad groups", "claims only from verified list",
                                          "ad lines that break the editorial or claim rules are removed",
                                          "bidding and budget split decided by code"],
                                "groups": infos, "notes": notes}}
    return {"draft": final, "record": record, "draft_run_id": run_.id}
