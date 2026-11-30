"""Acting on Challenger findings.

Each objection of the current plan version is shown with its severity, evidence, suggestion, the component it is about, the current
value and the proposed replacement. The team can apply the fix (a NEW plan version through the plan editor: re-built payload,
re-validated, fresh approval), edit manually, ask the Main AI to revise with the objection as the instruction, dismiss it with a reason,
or re-run the review. Every action is recorded (ChallengerResolution + activity log) and never deleted.

The Challenger never changes anything itself: a fix is applied only when a person chooses it, through the same deterministic editor and
validation a manual edit uses. An approved version is never modified; replacing it needs explicit confirmation and a new approval.
"""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.util import normalize_term
from app.models import Approval, Business, CampaignPlan, ChallengerResolution, Task, User
from app.services import activity, auth_service

ACTIONS = ("apply", "dismiss", "revise", "edited", "reopen", "accept", "reject", "defer")
# Challenger findings are ADVISORY: no state of a finding (open, rejected, deferred...) ever blocks approval. Only the deterministic
# technical validation (validation.py) can block publishing. Every human decision is recorded (ChallengerResolution + activity log).
ADVISORY_NOTE = ("Advisory AI review. Accepting, rejecting or deferring a recommendation is recorded in the audit history; none of them "
                 "blocks approval. Only technical validation blockers prevent approval and publishing.")
STORED = {"apply": "applied", "dismiss": "dismissed", "revise": "revise_requested", "accept": "accepted", "reject": "rejected",
          "defer": "deferred"}
_REMOVE = re.compile(r"\b(remove|drop|delete|exclude|eliminate|get rid of)\b", re.I)


def objection_key(o: dict) -> str:
    raw = "|".join(normalize_term(str(o.get(k) or "")) for k in ("category", "target", "message"))
    return hashlib.sha256(raw.encode()).hexdigest()[:40]


def _groups(draft: dict, scope: str) -> list[dict]:
    return [draft] if scope == "AD_GROUP" else list(draft.get("ad_groups") or [])


def _quoted(text: str) -> list[str]:
    return [m.strip() for m in re.findall(r"[\"'“‘]([^\"'”’]{2,80})[\"'”’]", text or "")]


def derive_fix(o: dict, draft: dict, scope: str) -> tuple[list[dict], str]:
    """The edits that implement an objection, and where they came from: the Challenger's own `fix` (checked against the draft), or a
    narrow deterministic reading of a "remove keyword 'x'" suggestion when the keyword exists in the draft. Otherwise none: the objection
    then needs a manual edit or a Main AI revision; nothing is guessed."""
    groups = _groups(draft, scope)
    edits: list[dict] = []
    for f in o.get("fix") or []:
        op = f.get("op")
        if op in ("remove_keyword", "add_keyword", "set_landing_page", "remove_ad_group"):
            if scope != "AD_GROUP" and not any(normalize_term(g["name"]) == normalize_term(f.get("ad_group", "")) for g in groups):
                continue
        if op == "remove_keyword":
            g = next((g for g in groups if scope == "AD_GROUP" or normalize_term(g["name"]) == normalize_term(f.get("ad_group", ""))), None)
            have = [k for k in (g or {}).get("keywords", []) if normalize_term(k["text"]) == normalize_term(f.get("text", ""))
                    and (not f.get("match_type") or k["match_type"] == f["match_type"].upper())]
            edits += [{"op": "remove_keyword", "ad_group": g["name"], "text": k["text"], "match_type": k["match_type"]} for k in have]
            continue
        edits.append({k: v for k, v in f.items() if v})
    if edits:
        return edits, "challenger"
    if _REMOVE.search(o.get("suggestion") or ""):
        wanted = {normalize_term(t) for t in _quoted(o.get("suggestion", "")) + _quoted(o.get("message", "")) + [o.get("target") or ""] if t}
        for g in groups:
            for k in g.get("keywords", []):
                if normalize_term(k["text"]) in wanted:
                    edits.append({"op": "remove_keyword", "ad_group": g["name"], "text": k["text"], "match_type": k["match_type"]})
        if edits:
            return edits, "rules"
    return [], ""


# Google Ads behaviour the Challenger has been seen to get wrong: a suggestion built on it is rejected with the correction.
MISCONCEPTIONS = [
    (re.compile(r"broad match modifier|\bbmm\b|\+\w+ \+\w+", re.I),
     "Broad match modifier was retired by Google in 2021 (it now behaves as phrase match); it cannot be used."),
    (re.compile(r"expanded text ad|\beta\b", re.I), "Expanded text ads can no longer be created; responsive search ads are the only Search text ad."),
    (re.compile(r"enhanced cpc|\becpc\b", re.I), "Enhanced CPC is no longer available for Search campaigns."),
    (re.compile(r"negative.{0,40}close variant|close variant.{0,40}negative", re.I),
     "Negative keywords do not match close variants: misspellings and plurals must be added as negatives explicitly."),
    (re.compile(r"(phone|telephone) number.{0,40}(headline|description|ad text)", re.I),
     "Phone numbers are not allowed in ad text; the call asset carries the number."),
]


def _neg_texts(o: dict) -> list[str]:
    out = [f.get("text", "") for f in o.get("fix") or [] if f.get("op") == "add_negative" and f.get("text")]
    if not out and re.search(r"\bnegative", f"{o.get('suggestion', '')} {o.get('category', '')}", re.I):
        out = _quoted(o.get("suggestion", "")) or _quoted(o.get("message", ""))
    return [t for t in out if t]


_STOP = {"the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "with", "our", "your", "we", "you", "is", "are", "by", "at", "from", "that",
         "this", "it", "as", "be", "all", "every"}
_DUP_WORDS = re.compile(r"\b(duplicat\w*|redundan\w*|cannibali[sz]\w*|both (exact|phrase)|same keyword|competes? with itself|bid(ding)? against)\b", re.I)
_DISCLOSURE = re.compile(r"\b(disclos\w*|disclaimer|must (state|include|display|mention)|required to (state|include|display|mention)|legal notice)\b", re.I)
_OFFICIAL_POLICY = re.compile(r"support\.google\.com/adspolicy|\b(misrepresentation|healthcare and medicines|financial services|trademarks?|"
                              r"editorial|destination requirements|restricted content|dangerous products|inappropriate content|"
                              r"gambling|political content|counterfeit)\b", re.I)


def _stems(text: str) -> set[str]:
    from app.services.keyword_classify import _stem
    return {_stem(w) for w in normalize_term(text).split() if w not in _STOP and len(w) > 2}


def supported_by_evidence(claim: str, facts: list[str]) -> bool:
    """A claim is supported when a verified fact or offered service carries most of its meaningful words (a paraphrase of a fact is not a
    new claim). Numbers in the claim must appear in the same fact."""
    c = _stems(claim)
    if not c:
        return False
    nums = set(re.findall(r"\d+", claim))
    for f in facts:
        fs = _stems(f)
        if fs and len(c & fs) / len(c) >= 0.6 and nums <= set(re.findall(r"\d+", f)):
            return True
    return False


def screen(o: dict, draft: dict, scope: str = "CAMPAIGN", evidence: dict | None = None) -> dict | None:
    """Rules applied to a Challenger finding before anyone acts on it (it stays advisory and visible):
    - a negative already in the plan is REDUNDANT (not suggested again);
    - a negative that would block one of the plan's positive keywords CONFLICTS with the plan;
    - a suggestion resting on retired or misunderstood Google Ads behaviour is REJECTED with the correction.
    Returns {verdict, reason} or None."""
    text = " ".join(str(o.get(k) or "") for k in ("message", "suggestion", "evidence"))
    groups = _groups(draft, scope)
    ev = evidence or {}
    # EXACT and PHRASE versions of one keyword in one ad group are a normal structure in Google Ads (different reach, the more specific
    # one usually serves); they are not duplicate charges. Only the same keyword AND match type twice, or one keyword in two ad groups,
    # is a real duplicate.
    if _DUP_WORDS.search(text) and o.get("category") in ("KEYWORD_OVERLAP", "IRRELEVANT_KEYWORD", "OTHER", None):
        named = {normalize_term(t) for t in _quoted(text) + [o.get("target") or ""] if t}
        for kw in named:
            where = [(g.get("name"), k["match_type"]) for g in groups for k in g.get("keywords", []) if normalize_term(k["text"]) == kw]
            if where and len({g for g, _ in where}) == 1 and len(where) == len({m for _, m in where}) and \
                    {m for _, m in where} <= {"EXACT", "PHRASE"} and len(where) > 1:
                return {"verdict": "false_positive", "reason": f"“{kw}” is in one ad group as EXACT and PHRASE: these match types coexist in "
                                                               "Google Ads and are not duplicate bids. Nothing to remove."}
    # a claim that paraphrases a verified fact or an offered service is supported; only genuinely new claims are unverified
    if o.get("category") == "UNSUPPORTED_CLAIM":
        claims = _quoted(text) or ([o.get("target")] if o.get("target") else [])
        facts = list(ev.get("verified_claims") or []) + list(ev.get("services") or [])
        if claims and facts and all(supported_by_evidence(c, facts) for c in claims):
            return {"verdict": "false_positive", "reason": "the wording paraphrases a verified fact or an offered service (" +
                                                           "; ".join(c[:60] for c in claims[:3]) + "): it is not a new claim"}
    # a disclosure / disclaimer "requirement" with no Google Ads policy behind it is not a requirement
    if _DISCLOSURE.search(text) and not _OFFICIAL_POLICY.search(text):
        return {"verdict": "invented_policy", "reason": "no Google Ads policy requires this disclosure for this kind of ad; a requirement needs a "
                                                        "named official policy before it can block or change the campaign"}
    # value-based bidding needs conversion values; conversion bidding needs recorded conversions
    if re.search(r"conversion value|target roas|\broas\b|value[- ]based bidding|maximi[sz]e conversion value", text, re.I) and \
            re.search(r"\b(switch|use|change|move|set|adopt)\b", text, re.I) and not ev.get("values_configured"):
        return {"verdict": "conflicts_with_evidence", "reason": "value-based bidding needs conversion values; the measurement audit records "
                                                               + ("none configured" if ev.get("values_configured") is False else "no conversion values")}
    if re.search(r"\bmaximi[sz]e conversions\b|\btarget cpa\b", o.get("suggestion", ""), re.I) and ev.get("conversion_bidding_supported") is False:
        return {"verdict": "conflicts_with_evidence", "reason": "conversion-based bidding has nothing reliable to optimise toward yet (measurement audit)"}
    # a schedule with specific hours needs verified business hours; none are recorded
    if re.search(r"\b(schedule|business hours|opening hours|run (only )?(during|between))\b", text, re.I) and \
            re.search(r"\d{1,2}\s*(:\d{2})?\s*(am|pm)|\b\d{1,2}:\d{2}\b|business hours|weekdays only|mon(day)?\s*[-–]\s*fri", text, re.I) and \
            not ev.get("business_hours_verified", True):
        return {"verdict": "unsupported_by_evidence", "reason": "no verified business hours are recorded; opening hours are never invented "
                                                               "(the campaign runs all days and hours until the team sets them)"}
    # price searches are buying-stage searches, not irrelevant ones
    named = [t for t in _quoted(text) + [o.get("target") or ""] if t]
    if re.search(r"\b(remove|negative|exclude|block|irrelevant)\b", text, re.I) and named and \
            all(re.search(r"\b(cost|costs|price|prices|pricing|how much|cheap|affordable|rates?|quote)\b", n, re.I) for n in named) and \
            not any(re.search(r"\bfree\b|\bjobs?\b|\bdiy\b", n, re.I) for n in named):
        return {"verdict": "false_positive", "reason": "price / cost searches are people comparing providers before buying: they are kept"}
    # 'free' is blocked only when the business offers nothing free
    if ev.get("offers_free") and re.search(r"\bfree\b", " ".join(named + _neg_texts(o)), re.I) and \
            re.search(r"\b(remove|negative|exclude|block)\b", text, re.I):
        return {"verdict": "conflicts_with_evidence", "reason": "the business offers something free (verified facts / services), so 'free' "
                                                               "searches can be its customers"}
    # an expert / specialist / credential claim in new ad text must already be a verified fact
    edits_text = " ".join(" ".join(f.get("headlines") or []) + " " + " ".join(f.get("descriptions") or []) for f in o.get("fix") or [] if f.get("op") == "edit_ad")
    claim_rx = re.compile(r"\b(expert|experts|specialist|specialists|board[- ]certified|certified|award[- ]winning|#1|number one|leading|top[- ]rated|"
                          r"licensed|accredited|years of experience)\b", re.I)
    proposed = " ".join([edits_text] + [x for x in _quoted(o.get("suggestion", "")) if claim_rx.search(x)])
    if claim_rx.search(proposed):
        facts = list(ev.get("verified_claims") or [])
        words = {m.group(0).lower() for m in claim_rx.finditer(proposed)}
        if not facts or not all(any(w in f.lower() for f in facts) for w in words):
            return {"verdict": "unsupported_claim", "reason": f"proposes {', '.join(sorted(words))} wording that no verified business fact supports"}
    # a removal the plan already satisfies (also when the keywords are only named in the text)
    if re.search(r"\b(remove|drop|delete)\b", o.get("suggestion", ""), re.I) and named and not o.get("fix") and \
            o.get("category") in ("IRRELEVANT_KEYWORD", "WEAK_INTENT", "KEYWORD_OVERLAP") and \
            not any(normalize_term(n) == normalize_term(k["text"]) for n in named for g in groups for k in g.get("keywords", [])):
        return {"verdict": "already_satisfied", "reason": f"“{named[0]}” is not in this version (removed earlier)"}
    # already satisfied by the plan
    if re.search(r"\b(call (asset|extension)s?)\b", text, re.I) and re.search(r"\badd\b", o.get("suggestion", ""), re.I) and draft.get("use_call_asset"):
        return {"verdict": "already_satisfied", "reason": "the plan already uses a call asset"}
    if re.search(r"\bsitelinks?\b", text, re.I) and re.search(r"\badd\b", o.get("suggestion", ""), re.I) and len(draft.get("sitelinks") or []) >= 2:
        return {"verdict": "already_satisfied", "reason": f"the plan already has {len(draft['sitelinks'])} sitelinks"}
    removals = [f for f in o.get("fix") or [] if f.get("op") == "remove_keyword"]
    if removals and not any(normalize_term(k["text"]) == normalize_term(f.get("text", "")) for f in removals for g in groups for k in g.get("keywords", [])):
        return {"verdict": "already_satisfied", "reason": "the keyword(s) it asks to remove are not in this version"}
    for rx, why in MISCONCEPTIONS:
        if rx.search(text) and not (why.startswith("Phone numbers") and re.search(r"\b(remove|no|not|never)\b", o.get("suggestion", ""), re.I)):
            return {"verdict": "misunderstands_google_ads", "reason": why}
    negs = _neg_texts(o)
    if not negs:
        return None
    have = {normalize_term(n) for n in draft.get("campaign_negatives") or []} | {normalize_term(n) for g in _groups(draft, scope) for n in g.get("negatives") or []}
    positives = [(g.get("name", ""), normalize_term(k["text"])) for g in _groups(draft, scope) for k in g.get("keywords") or []]
    new = [n for n in negs if normalize_term(n) not in have]
    if not new:
        return {"verdict": "redundant", "reason": f"already a negative in this plan: {', '.join(negs[:5])}"}
    blocked = [(n, g, k) for n in new for g, k in positives if set(normalize_term(n).split()) <= set(k.split())]
    if blocked:
        n, g, k = blocked[0]
        return {"verdict": "conflicts_with_plan", "reason": f"the negative “{n}” would block the plan's keyword “{k}” (ad group {g})"
                + (f" and {len(blocked) - 1} more" if len(blocked) > 1 else "")}
    return None


def _describe_edit(e: dict, draft: dict | None = None, scope: str = "CAMPAIGN") -> tuple[str, str, str]:
    """(component, original value, proposed replacement): the original is read from the draft, never a placeholder."""
    op = e["op"]
    draft = draft or {}
    grp = next((g for g in _groups(draft, scope) if normalize_term(g.get("name", "")) == normalize_term(e.get("ad_group", ""))), {})
    if op == "remove_keyword":
        return f"Ad group “{e['ad_group']}” · keyword", f"[{e['match_type']}] {e['text']}", "removed"
    if op == "add_keyword":
        return f"Ad group “{e.get('ad_group', '')}” · keyword", "—", f"[{e.get('match_type', '').upper()}] {e.get('text', '')}"
    if op == "add_negative":
        return "Campaign negatives", "—", e.get("text", "")
    if op == "remove_negative":
        return "Campaign negatives", e.get("text", ""), "removed"
    if op == "set_landing_page":
        return f"Ad group “{e.get('ad_group', '')}” · landing page", grp.get("landing_page") or "—", e.get("url", "")
    if op == "remove_ad_group":
        return f"Ad group “{e.get('ad_group', '')}”", f"{len(grp.get('keywords', []))} keywords, {len(grp.get('ads', []))} ad(s)", "removed (budget split recalculated)"
    if op == "rename_campaign":
        return "Campaign name", draft.get("campaign_name") or "—", e.get("value", "")
    if op == "set_bidding":
        return "Bidding strategy", draft.get("bidding_strategy") or "—", e.get("value", "")
    return op, "", ""


def _current(db: Session, task: Task) -> tuple[CampaignPlan, Approval | None]:
    plan = db.get(CampaignPlan, task.plan_id) if task.plan_id else None
    if plan is None:
        raise NotFound("This task has no campaign plan")
    return plan, (db.get(Approval, task.approval_id) if task.approval_id else None)


def findings(db: Session, task: Task) -> dict:
    plan, appr = _current(db, task)
    rep = plan.challenger or {}
    recs = list(db.scalars(select(ChallengerResolution).where(ChallengerResolution.task_id == task.id).order_by(ChallengerResolution.created_at)))
    latest: dict[str, ChallengerResolution] = {}
    for r in recs:
        latest[r.objection_key] = r
    out = []
    for i, o in enumerate(rep.get("objections") or []):
        key = objection_key(o)
        sc = screen(o, plan.draft or {}, plan.scope)
        edits, source = ([], "") if sc else derive_fix(o, plan.draft, plan.scope)
        desc = [dict(zip(("component", "original", "replacement"), _describe_edit(e, plan.draft, plan.scope))) for e in edits]
        r = latest.get(key)
        out.append({"index": i, "key": key, "category": o.get("category"), "severity": o.get("severity"), "target": o.get("target", ""),
                    "message": o.get("message", ""), "evidence": o.get("evidence", ""), "suggestion": o.get("suggestion", ""),
                    "edits": edits, "fix_source": source, "changes": desc,
                    "component": desc[0]["component"] if desc else (o.get("target") or o.get("category", "").replace("_", " ").lower()),
                    "status": ("open" if r is None or r.action == "reopen" else r.action) if not (sc and r is None) else "rejected_by_rules",
                    "screen": sc,
                    "issue": o.get("message", ""), "reason": o.get("reason") or o.get("evidence", ""),
                    "suggested_action": o.get("suggestion", ""), "advisory": True, "blocks_approval": False,
                    "resolution": None if r is None else {"action": r.action, "reason": r.reason, "at": r.created_at.isoformat(), "actor_id": r.actor_id,
                                                          "result_plan_id": r.result_plan_id, "plan_id": r.plan_id}})
    from app.models import ValidationRun
    vr = db.scalar(select(ValidationRun).where(ValidationRun.task_id == task.id).order_by(ValidationRun.created_at.desc()).limit(1))
    validation = ({"passed": bool(vr.passed), "errors": len(vr.errors or []), "codes": sorted({e.get("code") for e in vr.errors or []}),
                   "warnings": len(vr.warnings or []), "at": vr.created_at.isoformat()} if vr else None)
    return {"advisory": True, "blocks_approval": False, "advisory_note": ADVISORY_NOTE,
            "auto_improvement": rep.get("auto_improvement"), "policy_repairs": rep.get("policy_repairs") or [], "validation": validation,
            "performed": bool(rep.get("performed", bool(rep.get("verdict")))), "reason": rep.get("reason", ""), "verdict": rep.get("verdict"),
            "reviewed_plan_version": rep.get("reviewed_version", plan.version if rep.get("verdict") else None), "plan_id": plan.id,
            "plan_version": plan.version, "approval_id": appr.id if appr else None, "approval_status": appr.status if appr else None,
            "reviewer": rep.get("reviewer"), "agreements": rep.get("agreements") or [], "limitations": rep.get("limitations") or [],
            "findings": out, "history": [{"action": r.action, "reason": r.reason, "objection": r.objection.get("message", ""), "at": r.created_at.isoformat(),
                                          "plan_id": r.plan_id, "result_plan_id": r.result_plan_id} for r in recs],
            "review_history": rep.get("history") or []}


def resolve(db: Session, actor: User, task_id: str, key: str, action: str, *, reason: str = "", confirm_supersede: bool = False) -> dict:
    task = db.get(Task, task_id)
    if not task:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, task.client_id)
    if action not in ACTIONS:
        raise ValidationFailed(f"Unknown action “{action}”")
    plan, appr = _current(db, task)
    f = next((x for x in findings(db, task)["findings"] if x["key"] == key), None)
    if f is None:
        raise NotFound("That concern is not part of the current version's review")
    o = next(o for o in plan.challenger.get("objections", []) if objection_key(o) == key)
    rec = ChallengerResolution(task_id=task.id, plan_id=plan.id, approval_id=appr.id if appr else None, objection_key=key, objection=o,
                               action=STORED.get(action, action),
                               reason=(reason or "").strip()[:2000], actor_id=actor.id)
    result: dict = {}
    if action == "dismiss":
        auth_service.require(actor, "approvals.submit")
        if len(rec.reason) < 5:
            raise ValidationFailed("Give a reason for dismissing the concern (it is kept in the audit history)")
    elif action == "apply":
        if not f["edits"]:
            raise ValidationFailed("This concern has no change the app can apply automatically. Edit the plan manually or ask the Main AI to revise.")
        if appr is None:
            raise Conflict("The plan has no approval request to supersede")
        if appr.status == "APPROVED" and not confirm_supersede:
            raise Conflict("This version is approved. Applying the change creates a new version that must be approved again; confirm to continue.")
        from app.services import plan_editor
        result = plan_editor.edit_approval(db, actor, appr.id, f["edits"], f"Applied Challenger suggestion: {f['suggestion'][:300]}",
                                           supersede_approved=confirm_supersede)
        rec.edits, rec.result_plan_id, rec.result_approval_id = f["edits"], result["plan_id"], result["approval_id"]
    elif action == "revise":
        from app.services import tasks_service
        instr = (f"Address this independent review concern ({f['severity']}, {f['category']}): {f['message']}"
                 + (f" Suggested correction: {f['suggestion']}" if f["suggestion"] else "") + (f" Note: {rec.reason}" if rec.reason else ""))
        t, attempt = tasks_service.revise_draft(db, actor, task.id, instr[:tasks_service.MAX_INSTRUCTIONS])
        result = {"queued": True, "attempt": attempt}
    elif action == "edited":
        auth_service.require(actor, "approvals.submit")
    elif action == "accept":
        # Accept = take the recommendation. With an automatic change it is applied as a new version (as "apply"); otherwise the decision is
        # recorded and the change is made by a person (manual edit or Main AI revision).
        auth_service.require(actor, "approvals.submit")
        if f["edits"] and appr is not None:
            if appr.status == "APPROVED" and not confirm_supersede:
                raise Conflict("This version is approved. Accepting creates a new version that must be approved again; confirm to continue.")
            from app.services import plan_editor
            result = plan_editor.edit_approval(db, actor, appr.id, f["edits"], f"Accepted Challenger recommendation: {f['suggestion'][:300]}",
                                               supersede_approved=confirm_supersede)
            rec.edits, rec.result_plan_id, rec.result_approval_id = f["edits"], result["plan_id"], result["approval_id"]
            result["applied"] = True
        else:
            result["applied"] = False
    elif action == "reject":
        auth_service.require(actor, "approvals.submit")
        if len(rec.reason) < 5:
            raise ValidationFailed("Give a reason for rejecting the recommendation (it is kept in the audit history)")
    elif action == "defer":
        auth_service.require(actor, "approvals.submit")
    db.add(rec)
    activity.log(db, f"challenger.{rec.action}", actor=actor, entity="plan", entity_id=plan.id, client_id=task.client_id,
                 details={"objection": f["message"][:300], "severity": f["severity"], "reason": rec.reason, "edits": rec.edits,
                          "result_plan_id": rec.result_plan_id})
    return {"resolution": rec.action, "blocks_approval": False, **result}


def rereview(db: Session, actor: User, task_id: str) -> dict:
    """Run the Challenger again on the CURRENT version (e.g. after applying fixes). The previous report is kept in its history; the
    draft and approval are not changed by a review."""
    from app.services import challenger, clients_service, tasks_service
    task = db.get(Task, task_id)
    if not task:
        raise NotFound("Task not found")
    auth_service.require(actor, "tasks.run")
    auth_service.require_client_access(db, actor, task.client_id)
    plan, _ = _current(db, task)
    biz = db.get(Business, task.business_id) if task.business_id else None
    info = tasks_service.research_for_retry(db, task)
    ev = {"verified_claims": (biz.verified_claims if biz else []) or [], "excluded_services": clients_service.excluded_services(biz) if biz else [],
          "feasibility": {k: (info["ctx"].get("feasibility") or {}).get("summary", {}).get(k) for k in ("status", "expected_weekly_conversions", "weekly_target")}}
    kw = (info["ctx"].get("keywords") or {}).get("keywords")
    if kw:
        from app.services.competition import _evidence_keywords
        ev["research"] = _evidence_keywords(kw)
    kind = "campaign_draft" if plan.scope in ("CAMPAIGN", "AD_GROUP") else "ad_copy"
    from app.services import research_events
    with research_events.bind(None, client_id=task.client_id, business_id=task.business_id, run_id=task.id):
        research_events.emit("stage_started", f"Challenger re-review of version {plan.version}", stage="challenge", step="challenge")
        report, run_id = challenger.review_draft(db, plan.draft, ev, kind=kind, task_id=task.id)
        research_events.emit("stage_completed", "Challenger re-review finished", stage="challenge", step="challenge",
                             summary=(f"Verdict {report.get('verdict')}" if report.get("performed") else f"Not performed: {report.get('reason')}")[:400])
    research_events.forget(task.id)
    prev = dict(plan.challenger or {})
    history = list(prev.pop("history", []) or [])
    if prev:
        history.append({k: prev.get(k) for k in ("verdict", "performed", "reason", "objections", "reviewed_version", "run_id")})
    plan.challenger = {**report, "reviewed_version": plan.version, "history": history[-10:]}
    if run_id:
        plan.challenger_ai_run_id = run_id
    activity.log(db, "challenger.rereviewed", actor=actor, entity="plan", entity_id=plan.id, client_id=task.client_id,
                 details={"performed": report.get("performed"), "verdict": report.get("verdict"), "reason": report.get("reason", "")})
    return findings(db, task)
