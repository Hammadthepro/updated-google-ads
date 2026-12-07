"""Deterministic repairs of a drafted plan, made in code before and during validation (never by an AI, never published):

- technical_fixes: Google Ads field limits (display paths <= 15, headlines <= 30, descriptions <= 90, asset counts, duplicates);
  final URLs are never touched.
- scrub_claims: ad text that makes a claim no verified business fact supports is removed when the ad keeps Google's minimum.
- policy_repair: keywords Google rejected for a policy (validate-only) are removed, with Google's policy details kept for the audit.
"""
from __future__ import annotations

import re

from app.core.util import normalize_term
from app.services.ad_policy import DESCRIPTION_MAX, HEADLINE_MAX, PATH_MAX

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


def scrub_claims(draft: dict, scope: str, verified: list[str]) -> tuple[dict, list[str]]:
    """Ad text that makes a claim no verified business fact supports (same-day service, specialist / expert credentials, #1, award,
    guarantee...: validation.CLAIM_PATTERNS) is removed when the ad keeps Google's minimum. A claim the business verified is never
    touched; a line that cannot be dropped stays for validation to report. Returns (draft, change log)."""
    import copy
    from app.services.validation import claim_violations
    d = copy.deepcopy(draft)
    log: list[str] = []
    groups = d.get("ad_groups", []) if scope == "CAMPAIGN" else [d]
    for g in groups:
        for a in g.get("ads", []) if scope != "AD" else [d]:
            for k, lo in (("headlines", 3), ("descriptions", 2)):
                keep = []
                for i, t in enumerate(a.get(k, [])):
                    bad = claim_violations(t, verified)
                    if bad and len(keep) + len(a.get(k, [])) - i - 1 >= lo:
                        log.append(f"Removed unsupported claim “{t}” ({', '.join(bad)}) from {g.get('name')}")
                    else:
                        keep.append(t)
                a[k] = keep
    return d, log


def repair(draft: dict, scope: str, verified: list[str]) -> tuple[dict, list[str]]:
    """Unsupported claims scrubbed, then Google's field limits fixed. Returns (draft, change log); empty log = nothing changed."""
    d, claims = scrub_claims(draft, scope, verified)
    d, tech = technical_fixes(d, scope)
    return d, claims + tech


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
