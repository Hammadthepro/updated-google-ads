"""Deterministic validation engine (step 7). Passing validation does NOT mean approved or launched."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters import registry
from app.adapters.base import AdapterError
from app.services.ad_policy import DESCRIPTION_MAX, HEADLINE_MAX, PATH_MAX, caps_from, policy_issues_for_text
from app.core.util import daily_budget_micros, normalize_term, payload_hash
from app.models import Business, ValidationRun
from app.services import crawler_service, settings_service, measurement

CLAIM_PATTERNS = {
    "#1": r"#\s?1\b|number one", "best": r"\bbest\b", "top rated": r"top[- ]rated", "guarantee": r"guarantee",
    "licensed": r"\blicensed\b", "insured": r"\binsured\b", "certified": r"certified", "award": r"award",
    "same-day": r"same[- ]day", "24/7": r"24/7|24 hours", "no fee": r"no fee", "free": r"\bfree\b",
    "family owned": r"family[- ]owned", "years": r"\d+\+?\s+years|since \d{4}", "warranty": r"warrant",
    "cheapest": r"cheapest|lowest price", "discount": r"\d+%|\$\d+",
    "specialist": r"\bspecialists?\b|\bspecializ\w*", "expert": r"\bexperts?\b|\bexpertise\b", "board-certified": r"board[- ]certified",
}
FIXABLE = {"AD_LENGTH", "UNVERIFIED_CLAIM", "POLICY", "BRAND_RULE", "EXCLUDED_SERVICE_IN_AD"}


GOOGLE_HINTS = {  # error category -> what to do (Google Ads API error enums)
    "authorization_error": "the connected Google user or the Cloud project's API access level cannot do this for this account.",
    "url_field_error": "fix the final URL (it must be a real, reachable page of the advertiser's domain).",
    "policy_finding_error": "the ad text triggers a Google policy; edit the flagged headline or description.",
    "policy_violation_error": "the ad text triggers a Google policy; edit the flagged headline or description.",
    "campaign_budget_error": "check the campaign budget amount and delivery method.",
    "keyword_error": "remove or rephrase the flagged keyword.",
    "criterion_error": "a targeting criterion (location, keyword or schedule) is not valid; check the flagged item.",
    "ad_error": "an ad field is invalid or too long; check the flagged ad.",
    "string_length_error": "a text field is too long; shorten it.",
    "field_error": "a required field is missing or not allowed; check the flagged field.",
    "request_error": "the request itself is malformed; report this with the request id.",
    "quota_error": "Google's rate limit was reached; validate again in a few minutes.",
}


def adapter_errors(exc: AdapterError, ops: list[dict], adapter_name: str) -> list[dict]:
    """Google's own validation errors, each tied to the operation it is about (mutate_operations[i]) with a next step; the adapter's
    message when Google gave no structured error."""
    gerrs = ((exc.details or {}).get("google_ads") or {}).get("errors") or []
    group_names = {str(o.get("temp_id")): (o.get("fields") or {}).get("name") for o in ops if o.get("resource") == "ad_group" and o.get("temp_id") is not None}
    out = []
    for e in gerrs:
        m = re.search(r"mutate_operations\[(\d+)\]", e.get("field_path") or "")
        idx = int(m.group(1)) if m else None
        op = ops[idx] if idx is not None and idx < len(ops) else {}
        f = op.get("fields") or {}
        kw = f.get("keyword") or {}
        what = f.get("name") or kw.get("text") or op.get("resource", "")
        hint = next((h for k, h in GOOGLE_HINTS.items() if (e.get("code") or "").startswith(k)), "")
        pol = e.get("policy")
        if pol:  # Google's own policy details: the policy, why, whether an exemption can be requested
            name = pol.get("external_policy_name") or (pol.get("policy_key") or {}).get("policy_name") or "policy"
            msg = (f"Google Ads policy “{name}”" + (f": {pol['external_policy_description']}" if pol.get("external_policy_description") else "")
                   + (f" (in {op.get('resource')} “{what}”" + (f", {kw.get('match_type')}" if kw.get("match_type") else "") + ")" if op else "")
                   + (" — exemptible: an exemption can be requested by an authorized person" if pol.get("is_exemptible") else " — not exemptible")
                   + (f" [field {e['field_path']}]" if e.get("field_path") else ""))
            code = "GOOGLE_POLICY"
        else:
            msg = (f"Google Ads: {e.get('code') or 'error'} — {e.get('message')}" + (f" (in {op.get('resource')} “{what}”)" if op else "")
                   + (f" [field {e['field_path']}]" if e.get("field_path") else "") + (f" Next step: {hint}" if hint else ""))
            code = "ADAPTER_VALIDATION"
        err = _err(code, msg, what or e.get("field_path") or "")
        err["google"] = {"code": e.get("code"), "message": e.get("message"), "field_path": e.get("field_path"), "trigger": e.get("trigger"),
                         "operation_index": idx, "resource": op.get("resource"), "policy": pol,
                         "keyword": kw.get("text"), "match_type": kw.get("match_type"), "negative": bool(f.get("negative")),
                         "ad_group": group_names.get(str(f.get("ad_group", "")).replace("temp:", "")) if f.get("ad_group") else None,
                         "request_id": ((exc.details or {}).get("google_ads") or {}).get("request_id")}
        out.append(err)
    if not out:
        out = [_err("ADAPTER_VALIDATION", f"{adapter_name}: {e.get('message')}", e.get("resource", ""))
               for e in (exc.details or {}).get("errors", [{"message": exc.message}])]
    return out


def _budget_currency_errors(db: Session, payload: dict, business: Business) -> list[dict]:
    """A budget amount must be in the account's currency. Payloads record the currency they were built in (older ones, from before
    currencies were recorded, were all USD); a budget whose conversion nobody confirmed blocks a new build."""
    from app.services import currency
    budget_ops = [o for o in payload.get("operations", []) if o.get("resource") == "campaign_budget" and "amount_micros" in (o.get("fields") or {})]
    if not budget_ops or not payload.get("customer_id"):
        return []
    import re as _re
    from sqlalchemy import select as _select
    from app.models import GoogleAdsAccount
    cid = _re.sub(r"\D", "", str(payload.get("customer_id")))
    own = db.scalar(_select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid,
                                                    GoogleAdsAccount.workspace_id == business.workspace_id).limit(1))
    acct = ((own.currency_code if own is not None else None) or currency.account_currency(db, business) or currency.DEFAULT).upper()
    built_in = ((payload.get("summary") or {}).get("currency") or currency.DEFAULT).upper()
    rv = currency.review(db, business) if any(o.get("op") == "create" for o in budget_ops) else None
    if built_in == acct and rv is None:
        return []
    msg = (f"Confirm the budget in {acct} first: the linked Google Ads account uses {acct}, "
           f"this change was prepared in {rv['from'] if rv else built_in}. Prepare it again after confirming the budget.")
    return [_err("BUDGET_CURRENCY_UNCONFIRMED", msg, target="campaign_budget")]


def _err(code, message, target="", phrase="", severity="error"):
    return {"code": code, "message": message, "target": target, "phrase": phrase, "fixable": code in FIXABLE, "severity": severity}


def ads_with_errors(ads: list[dict], errors: list[dict]) -> list[int]:
    """Positions of the ads the errors are about, so only those are sent to FIX_ADS. An error names an ad through the text it concerns
    (`phrase` / `target` equal to one of its headlines, descriptions or paths). When any error cannot be placed in one ad (a count
    error such as "needs 3-15 headlines", or text no ad contains) every ad is returned: nothing is ever left unfixed by guessing."""
    owners: list[set[int]] = []
    for e in errors:
        texts = {t for t in (e.get("phrase"), e.get("target")) if t}
        owners.append({i for i, a in enumerate(ads) if texts & {*(a.get("headlines") or []), *(a.get("descriptions") or []),
                                                                 a.get("path1"), a.get("path2")}})
    if not ads or any(not o for o in owners):
        return list(range(len(ads)))
    return sorted(set().union(*owners)) if owners else list(range(len(ads)))


def _campaign_construction(payload: dict, ops: list[dict], has_location: bool, group_names: dict, keywords_by_group: dict,
                           final_urls: set) -> list[dict]:
    """Blocking issues for every campaign setting a Search campaign must have. Each says what is missing and how to fix it."""
    out = []
    st = payload.get("settings") or {}
    for issue in st.get("issues") or []:
        out.append(_err(issue["code"], issue["message"], issue.get("field", "")))
    if not has_location and not any(i["code"] == "NO_TARGET_LOCATION" for i in st.get("issues") or []):
        out.append(_err("LOCATIONS", "At least one location target is required", "location"))
    crit = [(op.get("fields") or {}).get("type") for op in ops if op.get("resource") == "campaign_criterion"]
    if st and "LANGUAGE" not in crit and not any(i["code"] == "UNKNOWN_LANGUAGE" for i in st.get("issues") or []):
        out.append(_err("NO_LANGUAGE", "No language target: the campaign must target a language (e.g. English).", "language"))
    camp = next((op.get("fields") or {} for op in ops if op.get("resource") == "campaign" and op.get("op") == "create"), {})
    if camp:
        geo = camp.get("geo_target_type_setting") or {}
        if not geo.get("positive_geo_target_type"):
            out.append(_err("NO_LOCATION_MODE", "Location targeting mode is not set (Presence or Presence or interest).", "location_targeting_mode"))
        if not any(k in camp for k in ("maximize_conversions", "target_spend", "manual_cpc", "target_cpa", "maximize_conversion_value")):
            out.append(_err("NO_BIDDING", "No bidding strategy is set.", "bidding"))
    if not group_names:
        out.append(_err("NO_AD_GROUPS", "The campaign has no ad groups.", "ad_groups"))
    for g, name in group_names.items():
        if not keywords_by_group.get(g):
            out.append(_err("NO_KEYWORDS", f"Ad group “{name}” has no keywords.", name))
    ads_by_group = {(op.get("fields") or {}).get("ad_group", "").replace("temp:", "") for op in ops if op.get("resource") == "ad_group_ad"}
    for g, name in group_names.items():
        if g not in ads_by_group:
            out.append(_err("NO_ADS", f"Ad group “{name}” has no ad.", name))
    if group_names and not final_urls:
        out.append(_err("NO_LANDING_PAGE", "No ad has a landing page (final URL).", "landing_pages"))
    negs = [op for op in ops if op.get("resource") in ("campaign_criterion", "shared_criterion") and (op.get("fields") or {}).get("type") == "KEYWORD"
            and ((op.get("fields") or {}).get("negative") or op.get("resource") == "shared_criterion")]
    if not negs:
        out.append(_err("NO_NEGATIVES", "No negative keywords: job, DIY and free-intent searches would not be excluded.", "negatives"))
    return out


def banned_phrases(business: Business) -> list[str]:
    out = []
    for rule in business.brand_rules or []:
        m = re.match(r"\s*(avoid|never say|do not use|don't use|banned)\s*:\s*(.+)", rule, re.I)
        if m:
            out += [p.strip().lower() for p in m.group(2).split(",") if p.strip()]
    return out


def claim_violations(text: str, verified: list[str]) -> list[str]:
    vtext = " ".join(verified).lower()
    hits = []
    for name, pattern in CLAIM_PATTERNS.items():
        if re.search(pattern, text, re.I) and not re.search(pattern, vtext, re.I):
            hits.append(name)
    return hits


def _neg_blocks(neg: str, mt: str, kw: str) -> bool:
    """Google's negative matching: exact = the same query, phrase = the words in this order, broad = all the words in any order."""
    n, k = normalize_term(neg), normalize_term(kw)
    if not n or not k:
        return False
    if mt == "EXACT":
        return n == k
    if mt == "PHRASE":
        return f" {n} " in f" {k} "
    return set(n.split()) <= set(k.split())


REQUIRED_ON_CREATE = {"shared_set": ("name", "type"), "shared_criterion": ("shared_set", "keyword"), "campaign_shared_set": ("campaign", "shared_set"),
                      "campaign_budget": ("amount_micros",), "ad_group": ("name", "campaign")}


def batch_integrity(ops: list[dict]) -> list[dict]:
    """The mutate batch as Google executes it (atomically, in order): every temporary reference ("temp:N") must name a resource created
    EARLIER in the same batch, temporary ids are unique, and resources with required fields carry them. Catches before the review what
    Google would answer with "Resource was not found" / "The required field was not present"."""
    errs, created, seen_ids = [], set(), set()
    for i, op in enumerate(ops):
        f = op.get("fields") or {}

        def refs(v):
            if isinstance(v, str) and v.startswith("temp:"):
                yield v[5:]
            elif isinstance(v, dict):
                for x in v.values():
                    yield from refs(x)
            elif isinstance(v, list):
                for x in v:
                    yield from refs(x)
        for r in refs(f):
            if r not in created:
                errs.append(_err("BATCH_REFERENCE", f"Operation {i} ({op.get('resource')}) references temporary resource {r}, which is not created "
                                 "earlier in this batch", op.get("resource")))
        if op.get("op") == "create":
            for req in REQUIRED_ON_CREATE.get(op.get("resource"), ()):
                if f.get(req) in (None, "", {}, []):
                    errs.append(_err("REQUIRED_FIELD", f"Operation {i} ({op.get('resource')}) is missing the required field '{req}'", op.get("resource")))
            if op.get("temp_id") is not None:
                tid = str(op["temp_id"])
                if tid in seen_ids:
                    errs.append(_err("BATCH_REFERENCE", f"Temporary id {tid} is used twice", op.get("resource")))
                seen_ids.add(tid)
                created.add(tid)
    return errs


def negative_conflicts(ops: list[dict]) -> list[dict]:
    """A negative keyword that would block one of the plan's own keywords (campaign and shared negatives block every ad group, an ad
    group's negatives block only that group). Such a keyword could never serve."""
    positives, group_negs, campaign_negs = [], {}, []
    for op in ops:
        r, f = op.get("resource"), op.get("fields") or {}
        kw = f.get("keyword") or {}
        if f.get("type") not in (None, "KEYWORD") or not kw.get("text"):
            continue
        if r == "ad_group_criterion" and not f.get("negative"):
            positives.append((f.get("ad_group", "").replace("temp:", ""), kw["text"]))
        elif r == "ad_group_criterion":
            group_negs.setdefault(f.get("ad_group", "").replace("temp:", ""), []).append((kw["text"], kw.get("match_type") or "BROAD"))
        elif (r == "campaign_criterion" and f.get("negative")) or r == "shared_criterion":
            campaign_negs.append((kw["text"], kw.get("match_type") or "BROAD"))
    out, seen = [], set()
    for g, text in positives:
        for neg, mt in campaign_negs + group_negs.get(g, []):
            if _neg_blocks(neg, mt, text) and (neg, text) not in seen:
                seen.add((neg, text))
                out.append(_err("NEGATIVE_BLOCKS_KEYWORD", f"Negative '{neg}' ({mt.lower()}) blocks the plan's keyword '{text}': remove one of them", text))
    return out


def _canon(u: str) -> str:
    from urllib.parse import urlparse
    p = urlparse((u or "").strip())
    return f"{(p.netloc or '').lower().removeprefix('www.')}{(p.path or '/').rstrip('/') or '/'}"


def _verified_pages(db: Session, business) -> set[str]:
    """Pages known to exist: crawled by the latest website audit, recorded as a service landing page, or the home page. Empty when the
    business has no website audit yet (then availability is still checked live)."""
    from app.models import Audit
    if business is None:
        return set()
    out: set[str] = set()
    a = db.scalar(select(Audit).where(Audit.business_id == business.id, Audit.audit_type == "WEBSITE", Audit.status == "COMPLETED")
                  .order_by(Audit.created_at.desc()).limit(1))
    for p in ((a.result or {}).get("page_inventory") or []) if a else []:
        out.add(_canon(p.get("url") or ""))
    if not out:
        return set()
    if business.website_url:
        out.add(_canon(business.website_url))
    for s in business.services or []:
        if s.landing_page_url:
            out.add(_canon(s.landing_page_url))
    return out


def validate(db: Session, payload: dict, business: Business, *, existing_keywords: dict[str, list[str]] | None = None,
             task_id: str | None = None, approval_id: str | None = None, check_landing_pages: bool = True,
             run_adapter: bool = True, budget_context: dict | None = None, reuse_google_pass: bool = False) -> ValidationRun:
    """`reuse_google_pass`: when Google's validate-only dry run already passed this exact payload (same hash) recently, reuse that result
    instead of sending it again. Google counts dry-run operations against the developer token's daily quota (Explorer access: ~2,880),
    so re-preparing and re-checking a large build used it up before the real publish. All local checks still run; the publish itself is
    one atomic request, so anything Google would refuse then creates nothing."""
    errors, warnings = [], []
    ops = payload.get("operations", [])
    kind = payload.get("kind", "")
    internal_only = kind in ("CHANGE_TARGET",)
    unbound_draft = not payload.get("customer_id") and kind in ("BUILD_CAMPAIGN", "ADD_AD_GROUP")
    if unbound_draft:
        # A draft prepared before any account is linked is validated locally. Google's validate-only check needs a customer, so it runs
        # (and execution is allowed) only once the draft is bound to one; execution refuses an unbound payload.
        from app.services.accounts_service import deployment_binding, fmt_cid  # local: accounts_service imports this module's neighbours
        b = deployment_binding(db, business)
        if b["status"] == "linked":
            msg = (f"This draft was prepared before {fmt_cid(b['account'].customer_id)} was linked to the client, so it is not bound to it yet. "
                   "Use “Bind to linked account” on the task to prepare a new version for that account; it then needs approval again.")
        else:
            msg = b["message"] + " This draft was validated locally only; Google's own validation and deployment need the bound account."
        warnings.append(_err("DEPLOYMENT_ACCOUNT_MISSING", msg, severity="warning"))
    elif not payload.get("customer_id"):
        errors.append(_err("REQUIRED", "customer_id is required"))
    if not ops and not internal_only:
        errors.append(_err("REQUIRED", "No operations to validate"))
    errors.extend(_budget_currency_errors(db, payload, business))
    verified = business.verified_claims or []
    own_caps = caps_from(verified)  # e.g. CEREC: a product name the business writes in capitals
    banned = banned_phrases(business)
    excluded = [normalize_term(s.name) for s in business.services if s.is_excluded]

    group_names: dict[str, str] = {}
    group_services: dict[str, str] = {}
    keywords_by_group: dict[str, list[tuple[str, str]]] = {}
    final_urls: set[str] = set()
    url_groups: dict[str, set] = {}
    has_location = False
    for op in ops:
        r, f = op.get("resource"), op.get("fields") or {}
        if op.get("op") == "remove":
            errors.append(_err("DELETE_FORBIDDEN", "Remove operations are never permitted", r))
        if op.get("op") == "create" and r in ("campaign", "ad_group", "ad_group_ad") and f.get("status") != "PAUSED":
            errors.append(_err("NOT_PAUSED", f"New {r} must be created PAUSED", f.get("name", r)))
        if op.get("op") == "create" and r == "ad_group_criterion" and not f.get("negative") and f.get("status") != "PAUSED":
            errors.append(_err("NOT_PAUSED", "New keywords must be created PAUSED", (f.get("keyword") or {}).get("text", "")))
        if r == "campaign" and op.get("op") == "create":
            if not f.get("name"):
                errors.append(_err("REQUIRED", "Campaign name is required"))
            if f.get("advertising_channel_type") != "SEARCH":
                errors.append(_err("CAMPAIGN_TYPE", "Only Search campaigns can be created in V1"))
            ns = f.get("network_settings") or {}
            if not ns.get("target_google_search") or ns.get("target_search_network") or ns.get("target_content_network"):
                errors.append(_err("NETWORK", "Campaign must target Google Search only (Search Partners and Display off)"))
            if (f.get("geo_target_type_setting") or {}).get("positive_geo_target_type") != "PRESENCE":
                errors.append(_err("GEO_TYPE", "Location option must be PRESENCE"))
            if "maximize_conversions" not in f and "target_spend" not in f:
                errors.append(_err("BIDDING", "A bidding strategy is required"))
            if "target_spend" in f:
                warnings.append(_err("BIDDING", "Maximize Clicks with a CPC cap: appropriate while no conversion action records leads; review once conversions are recorded", severity="warning"))
        if r == "campaign_budget":
            amount = int(f.get("amount_micros", 0))
            if amount <= 0:
                errors.append(_err("BUDGET", "Daily budget must be greater than zero"))
            monthly = (payload.get("internal") or {}).get("monthly_budget")
            # the daily amount is monthly/30.4 rounded to the account currency's unit: cents, or whole units (util.daily_budget_micros)
            if monthly and op.get("op") == "create" and amount not in {daily_budget_micros(monthly, "USD"), daily_budget_micros(monthly, "XXX")}:
                errors.append(_err("BUDGET", f"Daily budget {amount / 1e6:.2f} does not match monthly {monthly}/30.4"))
        if r == "campaign_criterion" and f.get("type") in ("LOCATION", "PROXIMITY"):
            has_location = True
        if r == "ad_group":
            group_names[op.get("temp_id") or f.get("name", "")] = f.get("name", "")
            group_services[op.get("temp_id") or f.get("name", "")] = f.get("service") or ""
        if r == "ad_group_criterion" and f.get("type") == "KEYWORD" and not f.get("negative"):
            kw = f.get("keyword") or {}
            text, mt = kw.get("text", ""), kw.get("match_type")
            gkey = f.get("ad_group", "").replace("temp:", "")
            if mt == "BROAD":
                errors.append(_err("MATCH_TYPE", f"Broad match is not allowed in main ad groups in V1: '{text}'", text))
            if len(text) > 80 or len(text.split()) > 10:
                errors.append(_err("KEYWORD_LENGTH", f"Keyword too long: '{text}'", text))
            for ex in excluded:
                if ex and ex in normalize_term(text):
                    errors.append(_err("EXCLUDED_SERVICE", f"Keyword '{text}' targets an excluded service", text))
            if (normalize_term(text), mt) in keywords_by_group.get(gkey, []):
                errors.append(_err("DUPLICATE_KEYWORD", f"Duplicate keyword '{text}' ({mt}) in the same ad group", text))
            keywords_by_group.setdefault(gkey, []).append((normalize_term(text), mt))
        if r == "ad_group_ad" and "ad" in f:  # content rules only when ad content is created/changed
            ad = f.get("ad") or {}
            for u in ad.get("final_urls") or []:
                url_groups.setdefault(u, set()).add(f.get("ad_group", "").replace("temp:", ""))
            rsa = ad.get("responsive_search_ad") or {}
            heads, descs = rsa.get("headlines") or [], rsa.get("descriptions") or []
            final_urls.update(ad.get("final_urls") or [])
            if not 3 <= len(heads) <= 15:
                errors.append(_err("AD_LENGTH", f"Responsive search ads need 3-15 headlines (has {len(heads)})"))
            if not 2 <= len(descs) <= 4:
                errors.append(_err("AD_LENGTH", f"Responsive search ads need 2-4 descriptions (has {len(descs)})"))
            for txt, kind_, limit in [(h, "headline", HEADLINE_MAX) for h in heads] + [(d, "description", DESCRIPTION_MAX) for d in descs]:
                if len(txt) > limit:
                    errors.append(_err("AD_LENGTH", f"{kind_.capitalize()} over {limit} characters: '{txt}'", txt, txt))
                for issue in policy_issues_for_text(txt, kind_, own_caps):
                    errors.append(_err("POLICY", issue, txt, txt))
                for claim in claim_violations(txt, verified):
                    errors.append(_err("UNVERIFIED_CLAIM", f"'{txt}' makes an unverified claim ({claim})", txt, txt))
                for b in banned:
                    if b in txt.lower():
                        errors.append(_err("BRAND_RULE", f"'{txt}' uses a banned phrase ('{b}')", txt, txt))
                for ex in excluded:
                    if ex and ex in normalize_term(txt):
                        errors.append(_err("EXCLUDED_SERVICE_IN_AD", f"'{txt}' mentions an excluded service", txt, txt))
            for p in ("path1", "path2"):
                if len(rsa.get(p) or "") > PATH_MAX:
                    errors.append(_err("AD_LENGTH", f"{p} over {PATH_MAX} characters", rsa.get(p)))
            if len(set(h.lower() for h in heads)) != len(heads):
                warnings.append(_err("AD_COPY", "Duplicate headlines in one ad", severity="warning"))
    errors += negative_conflicts(ops)
    errors += batch_integrity(ops)
    if kind == "BUILD_CAMPAIGN":
        errors += _campaign_construction(payload, ops, has_location, group_names, keywords_by_group, final_urls)
    if kind in ("BUILD_CAMPAIGN", "ADD_AD_GROUP") and group_names:
        # tightly themed ad groups (ad_group_rules): over the maximum blocks; thin, off-theme or mixed groups are warnings, never filler
        from app.services import ad_group_rules
        lo, hi = ad_group_rules.limits(db)
        svc_names = [s_.name for s_ in business.services if not s_.is_excluded]
        groups = [{"name": name, "service": group_services.get(gk) or None,
                   "keywords": [{"text": t, "match_type": m} for t, m in keywords_by_group.get(gk.replace("temp:", ""), keywords_by_group.get(gk, []))]}
                  for gk, name in group_names.items()]
        e_, w_ = ad_group_rules.validation_issues(groups, svc_names, (payload.get("internal") or {}).get("ad_group_exceptions") or {}, lo=lo, hi=hi)
        errors += [_err(x["code"], x["message"], x["field"]) for x in e_]
        warnings += [_err(x["code"], x["message"], x["field"], severity="warning") for x in w_]
    # overlap between ad groups (warning) and with existing campaign keywords (error)
    owners: dict[tuple, list[str]] = {}
    for g, kws in keywords_by_group.items():
        for k in kws:
            owners.setdefault(k, []).append(group_names.get(g, g))
    for k, gs in owners.items():
        if len(set(gs)) > 1:
            warnings.append(_err("KEYWORD_OVERLAP", f"'{k[0]}' ({k[1]}) appears in ad groups {sorted(set(gs))}", k[0], severity="warning"))
    for g, kws in (existing_keywords or {}).items():
        existing = {normalize_term(x) for x in kws}
        for gk, new in keywords_by_group.items():
            for text, _mt in new:
                if text in existing:
                    errors.append(_err("DUPLICATE_RESOURCE", f"Keyword '{text}' already exists in ad group '{g}'", text))
    # landing pages
    # every final URL (ads and sitelinks) must be a VERIFIED page: one read on the website, a service's recorded landing page, or the
    # home page. A URL built by appending a generated path to the domain is rejected before an approval version is created.
    sitelink_urls = {u for op in ops if op.get("resource") == "asset" for u in ((op.get("fields") or {}).get("final_urls") or [])}
    verified = _verified_pages(db, business)
    if verified:
        for url in sorted(final_urls | sitelink_urls):
            if _canon(url) not in verified:
                errors.append(_err("FINAL_URL_UNVERIFIED", f"Final URL {url} is not a page found on the website or recorded for a service: "
                                   "use an existing page (it may have been constructed from a generated path).", url))
    if check_landing_pages:
        for url in sorted(final_urls | sitelink_urls):
            res = crawler_service.check_url(url)
            if not res["ok"]:
                errors.append(_err("LANDING_PAGE", f"Landing page {url} is not available ({res['status'] or res['error']})", url))
                continue
            if res.get("redirected_elsewhere"):
                errors.append(_err("LANDING_PAGE", f"Landing page {url} redirects to {res['final_url']}: the requested page does not exist.", url))
                continue
            if url not in final_urls:
                continue  # sitelinks: existence only
            # relevance: the page must speak about the ad group's service or its keywords
            text = normalize_term(res.get("text") or "")
            for gk in sorted(url_groups.get(url) or []):
                svc = normalize_term(group_services.get(gk) or "")
                words = {w for w in svc.split() if len(w) > 3} | {w for t, _m in keywords_by_group.get(gk, []) for w in t.split() if len(w) > 3}
                if len(text) < 200:
                    warnings.append(_err("LANDING_PAGE_RELEVANCE", f"Could not read enough of {url} to confirm it matches ad group "
                                         f"'{group_names.get(gk, gk)}'.", url, severity="warning"))
                elif words and not any(f" {w} " in f" {text} " for w in words):
                    errors.append(_err("LANDING_PAGE_RELEVANCE", f"Landing page {url} does not mention the ad group's service or keywords "
                                       f"('{group_names.get(gk, gk)}'): choose the page for this service.", url))
    # duplicate campaign / ad group names in the account
    ads = registry.optional("google_ads")  # None: integration not configured -> Google-side checks are skipped and said so
    if ads is None and kind in ("BUILD_CAMPAIGN", "ADD_AD_GROUP"):
        warnings.append(_err("GOOGLE_VALIDATION_SKIPPED", "The Google Ads integration is not configured, so Google's own validation was not run. "
                             "This draft was validated locally only.", severity="warning"))
    elif ads is None:
        errors.append(_err("REQUIRED", "The Google Ads integration is not configured"))
    try:
        existing_names = {c.get("name") for c in ads.list_campaigns(payload.get("customer_id", ""))} if (ads and payload.get("customer_id")) else set()
    except AdapterError:
        existing_names = set()
    for op in ops:
        if op.get("resource") == "campaign" and op.get("op") == "create" and (op.get("fields") or {}).get("name") in existing_names:
            errors.append(_err("DUPLICATE_RESOURCE", f"A campaign named '{op['fields']['name']}' already exists"))
    # Measurement is not a gate. The one specific dependency a payload can have on it is said here, with its consequence.
    if kind in ("BUILD_CAMPAIGN", "CHANGE_BIDDING") and any((op.get("fields") or {}).get("maximize_conversions") is not None for op in ops if op.get("resource") == "campaign"):
        ok, why = measurement.supports_conversion_bidding(measurement.facts_for(db, business))
        if ok is False:
            warnings.append(_err("CONVERSION_BIDDING_WITHOUT_DATA", f"This campaign uses Maximize Conversions. {why} Google would spend the budget without a conversion signal; "
                                 "consider Maximize Clicks with a CPC ceiling until a conversion action records leads.", severity="warning"))
        elif ok is None:
            warnings.append(_err("CONVERSION_BIDDING_UNVERIFIED", f"This campaign uses Maximize Conversions. {why}", severity="warning"))
    # budget change thresholds
    if budget_context:
        cur, new = budget_context.get("current_monthly", 0), budget_context.get("new_monthly", 0)
        if new <= 0:
            errors.append(_err("BUDGET", "New budget must be greater than zero"))
        pct = float(settings_service.get_value("approvals.budget_super_admin_pct", 20, db))
        abs_lim = float(settings_service.get_value("approvals.budget_super_admin_abs_usd", 500, db))
        if cur and (new - cur) > 0 and ((new - cur) / cur * 100 > pct or new - cur > abs_lim):
            warnings.append(_err("BUDGET_THRESHOLD", f"Budget increase {cur:.0f} → {new:.0f} exceeds the threshold; Super Admin approval required",
                                 severity="warning"))
    # Google-side validate-only (validate_only=true asks Google to validate and creates nothing)
    adapter_result: dict = {}
    prior = _recent_google_pass(db, payload) if (reuse_google_pass and run_adapter and ops and not errors and not unbound_draft) else None
    if prior is not None:
        adapter_result = {"validate_only": True, "reused_from_validation": prior.id, "google_validated_at": prior.created_at.isoformat(),
                          "note": "Google's dry run already passed this exact payload; not sent again (it counts against the daily quota)."}
    elif run_adapter and ops and not errors and not unbound_draft and ads is not None:
        try:
            adapter_result = ads.mutate(payload["customer_id"], ops, validate_only=True)
        except AdapterError as exc:
            adapter_result = exc.to_dict()
            errors += adapter_errors(exc, ops, ads.name)
    run = ValidationRun(task_id=task_id, approval_id=approval_id, payload_hash=payload_hash(payload), passed=not errors,
                        errors=errors, warnings=warnings, adapter_result=adapter_result)
    db.add(run)
    db.flush()
    return run


GOOGLE_PASS_REUSE_DAYS = 14


def _recent_google_pass(db: Session, payload: dict) -> ValidationRun | None:
    """The latest passed validation of this exact payload in which Google itself ran the validate-only dry run (not a reuse of one)."""
    from datetime import timedelta

    from app.core import clock
    since = clock.now() - timedelta(days=GOOGLE_PASS_REUSE_DAYS)
    for run in db.scalars(select(ValidationRun).where(ValidationRun.payload_hash == payload_hash(payload), ValidationRun.passed.is_(True),
                                                      ValidationRun.created_at >= since).order_by(ValidationRun.created_at.desc())):
        r = run.adapter_result or {}
        if r.get("validate_only") is True and not r.get("reused_from_validation") and not r.get("error") and not r.get("kind"):
            return run
    return None


def serialize(v: ValidationRun | None) -> dict | None:
    if not v:
        return None
    return {"id": v.id, "passed": v.passed, "errors": v.errors, "warnings": v.warnings, "adapter_result": v.adapter_result,
            "payload_hash": v.payload_hash, "ai_fix_attempts": v.ai_fix_attempts, "created_at": v.created_at.isoformat(),
            "note": "Validation passing does not mean the change is approved or launched."}


def blocker_message(errors: list[dict], approval_id: str) -> str:
    """Why an approval cannot be approved: the technical publishing blockers, by rule."""
    shown = "; ".join(f"{e['code']}: {e['message']}" for e in errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
    return (f"Technical validation failed with {len(errors)} publishing blocker(s) — approval {approval_id} cannot be approved until they are "
            f"fixed: {shown}.")
