"""Automatic improvement of a drafted campaign: Main AI → Challenger AI → automatic revisions → technical validation → human review.

The Challenger's findings are not handed to the team one by one. Each finding is
  1. screened against the stored evidence and known false positives (challenger_resolution.screen): EXACT and PHRASE variants of one
     keyword, paraphrases of verified facts, invented policy requirements, suggestions the plan already satisfies, negatives that would
     block the plan's own keywords, retired Google Ads features;
  2. turned into a precise edit only when one is SAFE and verifiable: a keyword change, a negative, a landing page that is a verified page,
     an ad-copy edit. Budget, bidding, schedule and ad-group removal are never applied by the AI: they stay for the team's final review;
  3. applied to a NEW plan version through the same deterministic editor a person uses (plan_editor.apply);
then deterministic technical corrections are made (display paths ≤ 15, headlines ≤ 30, descriptions ≤ 90, asset counts — final URLs are
never touched), the Challenger reviews the revised version once more, and validation runs on the version that is submitted. At most
MAX_ROUNDS rounds; research and unaffected ad groups are never regenerated; nothing is published.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.core.util import normalize_term
from app.models import Business, CampaignPlan, ChallengerResolution
from app.services import plan_editor
from app.services.ad_policy import DESCRIPTION_MAX, HEADLINE_MAX, PATH_MAX

MAX_ROUNDS = 2
SAFE_OPS = ("remove_keyword", "add_keyword", "add_negative", "remove_negative", "set_landing_page", "edit_ad")
HUMAN_OPS = {"set_budget": "budget changes need the team's authorization", "set_bidding": "bidding changes are decided by the team",
             "remove_ad_group": "removing an ad group changes the campaign's scope: decided in the final review",
             "rename_campaign": "naming is the team's choice", "set_keyword_exception": "a keyword-count exception needs a person's reason"}
MIN_KEYWORDS = 5
LIMITS = {"headlines": (3, 15, HEADLINE_MAX), "descriptions": (2, 4, DESCRIPTION_MAX)}


# ------------------------------------------------------------------------------------------------ deterministic technical corrections
def _shorten(text: str, limit: int, sep: str = " ") -> str:
    """Shorten at a word boundary to `limit` characters (never mid-word unless a single word is longer than the limit)."""
    t = " ".join((text or "").split())
    if len(t) <= limit:
        return t
    words = re.split(r"([\s\-/])", t)
    out = ""
    for w in words:
        if len(out + w) > limit:
            break
        out += w
    out = out.rstrip(" -/,.;:–—")
    return out if out else t[:limit].rstrip(" -/")


def fix_path(path: str) -> str:
    """A display path of at most 15 characters (path1 / path2 are display text, NOT the final URL): whole words kept, joined as written."""
    p = (path or "").strip().strip("/")
    if len(p) <= PATH_MAX:
        return p
    parts = [x for x in re.split(r"[\s\-_]+", p) if x]
    out = ""
    for w in parts:
        cand = f"{out}-{w}" if out else w
        if len(cand) > PATH_MAX:
            break
        out = cand
    return out or p[:PATH_MAX]


def technical_fixes(draft: dict, scope: str) -> tuple[dict, list[str]]:
    """Google Ads field limits fixed in code: display paths, headline / description lengths and counts, duplicates. Final URLs untouched."""
    import copy
    d = copy.deepcopy(draft)
    log: list[str] = []
    ads_where = ([(g.get("name", ""), a) for g in d.get("ad_groups", []) for a in g.get("ads", [])] if scope == "CAMPAIGN" else
                 [(d.get("name", ""), a) for a in d.get("ads", [])] if scope == "AD_GROUP" else [("", d)])
    for gname, a in ads_where:
        where = f" ({gname})" if gname else ""
        for p in ("path1", "path2"):
            if len(a.get(p) or "") > PATH_MAX:
                new = fix_path(a[p])
                log.append(f"Display {p} “{a[p]}” → “{new}” (Google allows {PATH_MAX} characters; the final URL is unchanged){where}")
                a[p] = new
        for k, (lo, hi, limit) in LIMITS.items():
            vals = list(a.get(k) or [])
            seen, out = set(), []
            for v in vals:
                key = normalize_term(v)
                if key in seen:
                    log.append(f"Removed duplicate {k[:-1]} “{v}”{where}")
                    continue
                seen.add(key)
                out.append(v)
            fixed = []
            for i, v in enumerate(out):
                if len(v) <= limit:
                    fixed.append(v)
                    continue
                remaining = len(fixed) + len(out) - i - 1
                if remaining >= lo:  # enough left: drop the over-long line rather than cut its meaning
                    log.append(f"Removed {k[:-1]} over {limit} characters: “{v}”{where}")
                else:
                    s = _shorten(v, limit)
                    log.append(f"Shortened {k[:-1]} to {limit} characters: “{v}” → “{s}”{where}")
                    fixed.append(s)
            if len(fixed) > hi:
                log.append(f"Kept the first {hi} {k} (Google's maximum){where}")
                fixed = fixed[:hi]
            a[k] = fixed
    return d, log


# ------------------------------------------------------------------------------------------------ challenger findings
def _evidence(business: Business, keyword_table: list[dict] | None, known_pages: list[str] | None, measurement: dict | None = None) -> dict:
    """What a finding is checked against: the business's verified facts and services, the research, the site's pages and the measurement."""
    from app.services.campaign_settings import parse_hours
    from app.services.drafting import _norm_url
    eligible = {normalize_term(r["keyword"]) for r in keyword_table or [] if r.get("selection_status") == "eligible"}
    claims = list(getattr(business, "verified_claims", None) or [])
    services = [s.name for s in getattr(business, "services", None) or [] if not s.is_excluded]
    offer_text = " ".join(claims + services).lower()
    entries, _bad = parse_hours(getattr(business, "business_hours", None) or {})
    m = measurement or {}
    return {"verified_claims": claims, "services": services, "eligible_keywords": eligible,
            "known_pages": {_norm_url(u) for u in known_pages or [] if u},
            "offers_free": bool(re.search(r"\bfree\b|no[- ]cost|complimentary", offer_text)),
            "business_hours_verified": bool(entries), "values_configured": m.get("values_configured"),
            "conversion_bidding_supported": m.get("conversion_bidding_supported")}


def _check_edit(e: dict, draft: dict, scope: str, ev: dict) -> str | None:
    """Why a proposed edit is not safe to apply automatically (None = safe)."""
    from app.services.drafting import _norm_url
    op = e.get("op")
    if op in HUMAN_OPS:
        return HUMAN_OPS[op]
    if op not in SAFE_OPS:
        return f"unsupported change ({op})"
    if op == "add_keyword" and normalize_term(e.get("text", "")) not in ev["eligible_keywords"]:
        return f"“{e.get('text')}” is not an eligible keyword in the stored research"
    if op == "set_landing_page" and ev["known_pages"] and _norm_url(e.get("url", "")) not in ev["known_pages"]:
        # not among the crawled pages: verify it once on the live site (read-only fetch) before giving up
        from app.services import crawler_service
        try:
            res = crawler_service.check_url(e.get("url", ""))
        except Exception:  # noqa: BLE001 - an unreachable check is the same as "not verified"
            res = {"ok": False}
        if not res.get("ok") or res.get("redirected_elsewhere"):
            return f"{e.get('url')} is not a page found on the website" + (" (it redirects elsewhere)" if res.get("redirected_elsewhere") else "")
        ev["known_pages"].add(_norm_url(e.get("url", "")))
    if op == "remove_keyword":
        groups = [draft] if scope == "AD_GROUP" else draft.get("ad_groups", [])
        g = next((g for g in groups if scope == "AD_GROUP" or normalize_term(g.get("name", "")) == normalize_term(e.get("ad_group", ""))), None)
        left = {normalize_term(k["text"]) for k in (g or {}).get("keywords", [])} - {normalize_term(e.get("text", ""))}
        if g is not None and len(left) < MIN_KEYWORDS:
            return f"removing it would leave “{g.get('name')}” with {len(left)} keyword(s) (minimum {MIN_KEYWORDS}): needs more research or a merge"
    return None


def improve_findings(report: dict, draft: dict, scope: str, ev: dict) -> tuple[dict, list[dict], list[dict], list[dict]]:
    """(new draft, applied, rejected, unresolved) for one Challenger report."""
    from app.services import challenger_resolution as cr
    applied, rejected, unresolved = [], [], []
    d = draft
    for o in report.get("objections") or []:
        item = {"key": cr.objection_key(o), "category": o.get("category"), "severity": o.get("severity"), "message": o.get("message", ""),
                "suggestion": o.get("suggestion", "")}
        sc = cr.screen(o, d, scope, evidence=ev)
        if sc:
            rejected.append({**item, "verdict": sc["verdict"], "reason": sc["reason"]})
            continue
        edits, _src = cr.derive_fix(o, d, scope)
        if not edits:
            unresolved.append({**item, "reason": "no precise, verifiable correction could be derived: shown in the final review (advisory)"})
            continue
        why = next((w for w in (_check_edit(e, d, scope, ev) for e in edits) if w), None)
        if why:
            unresolved.append({**item, "reason": why})
            continue
        try:
            d2, log, _fields = plan_editor.apply(d, scope, edits)
        except ValidationFailed as exc:
            rejected.append({**item, "verdict": "not_applicable", "reason": exc.message})
            continue
        added = conflicts(d2, scope) - conflicts(d, scope)
        if added:  # deterministic check after every change: a correction may never make a retained keyword unservable
            n, k = sorted(added)[0]
            rejected.append({**item, "verdict": "conflicts_with_plan", "reason": f"the change would let the negative “{n}” block the keyword “{k}”"})
            continue
        d = d2
        applied.append({**item, "edits": edits, "changes": log})
    return d, applied, rejected, unresolved


def conflicts(draft: dict, scope: str) -> set[tuple[str, str]]:
    """(negative, keyword) pairs where a negative would block one of the plan's own keywords (broad-match rule: all its words in it)."""
    groups = [draft] if scope == "AD_GROUP" else draft.get("ad_groups", [])
    camp = [normalize_term(n) for n in draft.get("campaign_negatives") or []]
    out = set()
    for g in groups:
        negs = camp + [normalize_term(n) for n in g.get("negatives") or []]
        for k in g.get("keywords") or []:
            kw = set(normalize_term(k["text"]).split())
            out |= {(n, normalize_term(k["text"])) for n in negs if n and set(n.split()) <= kw}
    return out


REVISABLE = ("AD_MESSAGING", "UNSUPPORTED_CLAIM", "POLICY")


def scrub_claims(draft: dict, scope: str, verified: list[str]) -> tuple[dict, list[dict], list[dict]]:
    """Ad text that makes a claim no verified business fact supports (same-day service, specialist / expert credentials, #1, award,
    guarantee...: validation.CLAIM_PATTERNS) is removed without asking anyone: the line is dropped when the ad keeps Google's minimum,
    otherwise the ad group is queued for a targeted Main AI rewrite. A claim the business verified is never touched."""
    import copy
    from app.services import challenger_resolution as cr
    from app.services.validation import claim_violations
    d = copy.deepcopy(draft)
    applied, queued = [], []
    groups = d.get("ad_groups", []) if scope == "CAMPAIGN" else [d]
    for g in groups:
        for a in g.get("ads", []) if scope != "AD" else [d]:
            for k, lo in (("headlines", 3), ("descriptions", 2)):
                keep = []
                for i, t in enumerate(a.get(k, [])):
                    bad = claim_violations(t, verified)
                    if not bad:
                        keep.append(t)
                        continue
                    remaining = len(keep) + len(a.get(k, [])) - i - 1
                    if remaining >= lo:
                        applied.append({"key": cr.objection_key({"category": "UNSUPPORTED_CLAIM", "target": g.get("name"), "message": t}),
                                        "category": "UNSUPPORTED_CLAIM", "severity": "HIGH",
                                        "message": f"“{t}” claims {', '.join(bad)} without a verified business fact", "suggestion": "",
                                        "edits": [{"op": "remove_ad_text", "ad_group": g.get("name"), "text": t}],
                                        "changes": [f"Removed unsupported claim “{t}” ({', '.join(bad)}) from {g.get('name')}"]})
                    else:
                        keep.append(t)
                        o = {"category": "UNSUPPORTED_CLAIM", "severity": "HIGH", "target": g.get("name", ""),
                             "message": f"In '{g.get('name')}' the ad says '{t}', a claim ({', '.join(bad)}) no verified fact supports",
                             "suggestion": "Rewrite without the unsupported claim"}
                        queued.append({"objection": o, "item": {"key": cr.objection_key(o), "category": "UNSUPPORTED_CLAIM", "severity": "HIGH",
                                                                "message": o["message"], "suggestion": o["suggestion"], "reason": "needs new ad text"}})
                a[k] = keep
    return d, applied, queued
MAX_REVISED_GROUPS = 3


def revise_ads(d: dict, scope: str, unresolved: list[dict], report: dict, revise) -> tuple[dict, list[dict], list[dict]]:
    """Justified ad-copy findings the editor cannot express are sent to the Main AI for ONLY the ad group they concern. The rewrite is
    accepted when it passes deterministic checks (no phone number, the criticised text is gone, Google's limits after technical fixes)."""
    from app.services import challenger_resolution as cr
    from app.services.drafting import PHONE_IN_TEXT
    if revise is None or scope != "CAMPAIGN":
        return d, [], unresolved
    by_key = {cr.objection_key(o): o for o in report.get("objections") or []}
    groups = d.get("ad_groups", [])
    todo: dict[str, list[dict]] = {}
    left = []
    for u in unresolved:
        o = by_key.get(u["key"]) or {}
        if u.get("category") not in REVISABLE:
            left.append(u)
            continue
        text = f"{o.get('target', '')} {o.get('message', '')}".lower()
        names = {x["name"].lower() for x in groups}
        quoted = [q.lower() for q in cr._quoted(f"{o.get('message', '')} {o.get('suggestion', '')}") if q.lower() not in names]  # criticised text
        g = next((g for g in groups if g["name"].lower() in text), None) or next(
            (g for g in groups for a in g.get("ads", []) for t in a.get("headlines", []) + a.get("descriptions", []) if any(q in t.lower() for q in quoted)), None)
        if g is None or (len(todo) >= MAX_REVISED_GROUPS and g["name"] not in todo):
            left.append(u)
            continue
        todo.setdefault(g["name"], []).append({**u, "quoted": quoted})
    applied = []
    import copy
    d = copy.deepcopy(d)
    for name, items in todo.items():
        g = next(x for x in d["ad_groups"] if x["name"] == name)
        try:
            ads = revise(g, items)
        except Exception as exc:  # noqa: BLE001 - a failed rewrite leaves the finding for the final review
            left += [{**i, "reason": f"the Main AI rewrite failed ({type(exc).__name__}); left for the final review"} for i in items]
            continue
        tmp, _ = technical_fixes({**d, "ad_groups": [{**g, "ads": ads}]}, "CAMPAIGN")
        new_ads = tmp["ad_groups"][0]["ads"]
        texts = [t for a in new_ads for t in a.get("headlines", []) + a.get("descriptions", [])]
        bad = ([t for t in texts if PHONE_IN_TEXT.search(t)] + [q for i in items for q in i["quoted"] if q and any(q in t.lower() for t in texts)])
        if not new_ads or bad or any(len(a.get("headlines", [])) < 3 or len(a.get("descriptions", [])) < 2 for a in new_ads):
            left += [{**i, "reason": "the Main AI rewrite did not pass the deterministic checks; left for the final review"} for i in items]
            continue
        g["ads"] = new_ads
        applied += [{**{k: v for k, v in i.items() if k != "quoted"}, "edits": [{"op": "revise_ads", "ad_group": name}],
                     "changes": [f"Main AI rewrote the ads of “{name}” for: {i['message'][:120]}"]} for i in items]
    return d, applied, left


def _new_version(db: Session, plan: CampaignPlan, draft: dict, summary: str) -> CampaignPlan:
    top = max([p.version for p in db.query(CampaignPlan).filter(CampaignPlan.task_id == plan.task_id)] + [plan.version])
    new = CampaignPlan(task_id=plan.task_id, client_id=plan.client_id, business_id=plan.business_id, scope=plan.scope, version=top + 1,
                       draft=draft, human_comparison=plan.human_comparison, challenger=dict(plan.challenger or {}),
                       playbook_rule_ids=plan.playbook_rule_ids, draft_ai_run_id=plan.draft_ai_run_id,
                       challenger_ai_run_id=plan.challenger_ai_run_id, competition=plan.competition,
                       original=plan.original or plan.draft, parent_plan_id=plan.id, status=plan.status,
                       change_summary=summary[:2000], evidence=plan.evidence or {}, source_type=plan.source_type)
    db.add(new)
    db.flush()
    plan.status = "SUPERSEDED"
    return new


def run(db: Session, task, plan: CampaignPlan, business: Business, *, review, keyword_table: list[dict] | None,
        known_pages: list[str] | None, measurement: dict | None = None, revise=None) -> tuple[CampaignPlan, dict]:
    """The bounded repair cycle. `review(plan) -> report` runs the Challenger on a version (used once more after changes); `revise(group,
    findings) -> ads` asks the Main AI to rewrite ONLY one ad group's ads when a justified finding needs new text (optional).
    Returns (the final plan version, the record of what happened)."""
    ev = _evidence(business, keyword_table, known_pages, measurement)
    rounds: list[dict] = []
    reviews = 1
    for n in range(1, MAX_ROUNDS + 1):
        report = plan.challenger or {}
        d, applied, rejected, unresolved = (improve_findings(report, plan.draft, plan.scope, ev) if report.get("performed", bool(report.get("verdict")))
                                            else (plan.draft, [], [], []))
        d, scrubbed, claim_items = scrub_claims(d, plan.scope, ev["verified_claims"])
        applied += scrubbed
        if claim_items or report.get("performed", bool(report.get("verdict"))):
            rep2 = {**report, "objections": [*(report.get("objections") or []), *[c["objection"] for c in claim_items]]}
            d, revised, unresolved = revise_ads(d, plan.scope, unresolved + [c["item"] for c in claim_items], rep2, revise)
            applied += revised
        d, tech = technical_fixes(d, plan.scope)
        rounds.append({"round": n, "reviewed_version": report.get("reviewed_version", plan.version), "applied": applied, "rejected": rejected,
                       "unresolved": unresolved, "technical": tech})
        for a in applied + rejected:  # recorded per finding, like a person's decision (actor: none = automatic)
            db.add(ChallengerResolution(task_id=task.id, plan_id=plan.id, objection_key=a["key"], objection={k: a.get(k) for k in ("category", "message", "suggestion")},
                                        action="applied" if a in applied else "rejected",
                                        reason=("Applied automatically: " + "; ".join(a.get("changes") or [])) if a in applied else f"Rejected automatically: {a['reason']}",
                                        edits=a.get("edits") or [], actor_id=None))
        if not applied and not tech:
            break
        summary = "Automatic improvements: " + "; ".join([c for a in applied for c in a["changes"]] + tech)
        plan = _new_version(db, plan, d, summary)
        task.plan_id = plan.id
        rounds[-1]["result_version"] = plan.version
        if applied and reviews < 2 and n < MAX_ROUNDS:  # the Challenger reviews the revised version once (bounded)
            report2 = review(plan)
            reviews += 1
            if report2.get("performed", True):
                plan.challenger = {**report2, "reviewed_version": plan.version}
            continue
        break
    final_report = plan.challenger or {}
    # what is left is split by what it really is: measurement readiness (a fact for the review, never a decision), budget (handled in the
    # budget section by the team), and genuine open points (each once, never repeated)
    left, seen = [], set()
    for u in (rounds[-1]["unresolved"] if rounds else []):
        k = normalize_term(u.get("message", ""))[:160]
        if k not in seen:
            seen.add(k)
            left.append(u)
    readiness = [u for u in left if u.get("category") == "MEASUREMENT"]
    budget_notes = [u for u in left if u.get("category") == "BUDGET"]
    open_points = [u for u in left if u.get("category") not in ("MEASUREMENT", "BUDGET")]
    record = {"rounds": rounds, "max_rounds": MAX_ROUNDS, "reviews": reviews, "final_version": plan.version,
              "reviewed_version": final_report.get("reviewed_version", plan.version),
              "applied": sum(len(r["applied"]) for r in rounds), "rejected": sum(len(r["rejected"]) for r in rounds),
              "technical": sum(len(r["technical"]) for r in rounds), "unresolved": open_points,
              "readiness_warnings": readiness, "budget_notes": budget_notes,
              "policy": "The Challenger's justified, verifiable corrections are applied automatically to a new version; false positives are "
                        "rejected with the reason; budget, bidding and scope changes are left to the team. Validation runs on the final version."}
    plan.challenger = {**final_report, "auto_improvement": record}
    return plan, record


# ------------------------------------------------------------------------------------------------ Google Ads policy repair (validate-only)
MAX_POLICY_ROUNDS = 2
CATEGORY_SHARE = 0.5  # one policy rejecting more than half of the campaign's keywords is a category / account restriction, not one keyword


def policy_repair(draft: dict, scope: str, errors: list[dict]) -> tuple[dict, list[dict], list[dict]]:
    """Google rejected specific keywords for a policy (validate-only, nothing published). Each rejected keyword is removed from its ad
    group in every match type Google rejected (and its other variants of the same text), with Google's policy details kept for the audit.
    Nothing is reworded to get around a policy. Returns (draft, removed, kept_blockers): a restriction that covers most of the keywords
    (category / account level), a non-keyword rejection, or a removal that would empty an ad group stays a visible blocker."""
    import copy
    pol = [e for e in errors if e.get("code") == "GOOGLE_POLICY"]
    kw_errs = [e for e in pol if (e.get("google") or {}).get("resource") == "ad_group_criterion" and (e.get("google") or {}).get("keyword")
               and not (e.get("google") or {}).get("negative")]
    kept = [{"reason": "the policy is not about a keyword: it cannot be repaired by removing one", **(e.get("google") or {})} for e in pol if e not in kw_errs]
    if not kw_errs:
        return draft, [], kept
    groups = [draft] if scope == "AD_GROUP" else draft.get("ad_groups", [])
    all_kws = {normalize_term(k["text"]) for g in groups for k in g.get("keywords", [])}
    by_policy: dict[str, set[str]] = {}
    for e in kw_errs:
        g = e["google"]
        name = ((g.get("policy") or {}).get("external_policy_name") or ((g.get("policy") or {}).get("policy_key") or {}).get("policy_name") or "policy")
        by_policy.setdefault(name, set()).add(normalize_term(g["keyword"]))
    category = {n for n, ks in by_policy.items() if len(ks) >= 3 and len(ks) > CATEGORY_SHARE * max(1, len(all_kws))}
    d = copy.deepcopy(draft)
    groups = [d] if scope == "AD_GROUP" else d.get("ad_groups", [])
    merged: dict[tuple, dict] = {}
    for e in kw_errs:
        g = e["google"]
        name = ((g.get("policy") or {}).get("external_policy_name") or ((g.get("policy") or {}).get("policy_key") or {}).get("policy_name") or "policy")
        if name in category:
            kept.append({"reason": f"Google's “{name}” policy rejects {len(by_policy[name])} of the campaign's {len(all_kws)} keywords: a restriction "
                                   "on the whole category or account, not on one keyword. Nothing was removed.", "category_level": True, **g})
            continue
        key = (g.get("ad_group") or "", normalize_term(g["keyword"]))
        m = merged.setdefault(key, {"keyword": g["keyword"], "ad_group": g.get("ad_group"), "match_types": [], "operations": [], "policy": g.get("policy"),
                                    "request_id": g.get("request_id"), "field_paths": []})
        if g.get("match_type") and g["match_type"] not in m["match_types"]:
            m["match_types"].append(g["match_type"])
        m["operations"].append(g.get("operation_index"))
        m["field_paths"].append(g.get("field_path"))
    removed = []
    for (gname, kw), m in merged.items():
        targets = [x for x in groups if not gname or x.get("name") == gname]
        for grp in targets:
            left = [k for k in grp.get("keywords", []) if normalize_term(k["text"]) != kw]
            if len(left) == len(grp.get("keywords", [])):
                continue
            if not left:
                kept.append({"reason": f"removing “{m['keyword']}” would leave “{grp.get('name')}” without keywords: the ad group is not usable "
                                       "without it", "keyword": m["keyword"], "ad_group": grp.get("name"), "policy": m["policy"]})
                continue
            gone = sorted({k["match_type"] for k in grp["keywords"] if normalize_term(k["text"]) == kw})
            grp["keywords"] = left
            removed.append({**m, "ad_group": grp.get("name"), "match_types_removed": gone, "keywords_left": len({normalize_term(k["text"]) for k in left})})
    return d, removed, kept
