"""Campaign drafting within a provider's token limits.

One request when it fits; otherwise controlled stages that share one fixed campaign plan:

  1. DRAFT_CAMPAIGN_SPEC     campaign name, bidding, budget split, the ad groups (name / service / landing page), campaign negatives,
                             sitelinks, callouts, notes. Everything campaign-level is decided here, once.
  2. DRAFT_AD_GROUP_CONTENT  keywords, negatives and the ad for a batch of the planned ad groups, sized to the token budget. The schema
                             of this stage cannot express a budget, bidding, targeting or a new ad group; names must match the plan.
  3. Assembly (code)         plan + contents -> the complete draft, validated against the full CampaignDraft schema. Any failed stage
                             fails the whole draft: a partial draft is never returned.

Default (AI_DRAFT_MODE=staged): always staged, one ad group per content request, each answer capped to what its schema needs. "auto" sends one request when it fits.

Reliability: a validated stage answer is a checkpoint, reused when the draft is retried (same task, provider and stage input), so a
failed ad group never causes the whole campaign to be drafted again. A cut-off ad group is retried once in a compact form (fewer
keywords and headlines); a truncated or invalid JSON answer is never used. Each draft has a hard request and output-token budget, and
a terminal failure names the stage, provider, model, limit and cause.
"""
from __future__ import annotations

import re

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ai.prompts import PROMPTS
from app.adapters.ai.schemas import SCHEMAS, CampaignDraft
from app.core.config import get_settings
from app.core.util import normalize_term, payload_hash
from app.models import AIRun
from app.services import ai_service, research_events

BUSINESS_KEYS = ("business_name", "website", "city", "phone", "radius_miles", "verified_claims", "brand_rules", "excluded_services",
                 "playbook_rules", "revision")
TOP_KEYWORDS = (8, 4, 0)   # strongest keywords per service shown to the planning stage, reduced only if the plan request is too large
GROUP_ANSWER_TOKENS = 2000  # one ad group: up to 20 keywords, negatives, one responsive search ad (~1,000 tokens of JSON) with margin
COMPACT = {"max_keywords": 20, "max_headlines": 10, "max_descriptions": 3}


class _Budget:
    """Hard limits for one campaign draft: AI requests (stages and retries) and output tokens."""

    def __init__(self):
        s = get_settings()
        self.max_requests, self.max_out = int(s.AI_DRAFT_MAX_REQUESTS), int(s.AI_DRAFT_MAX_OUTPUT_TOTAL)
        self.requests = self.out = self.reused = 0

    def spend(self, run) -> None:
        self.requests += max(1, int(run.attempt or 1))
        self.out += int(run.tokens_out or 0)

    def check(self, stage: str) -> None:
        if self.requests >= self.max_requests or self.out >= self.max_out:
            raise ai_service.AIOutputInvalid(
                f"Drafting stopped before {stage}: the draft's budget is used ({self.requests} AI requests of {self.max_requests}, "
                f"{self.out:,} output tokens of {self.max_out:,}); nothing was created", details={"error_kind": "draft_budget_exceeded",
                                                                                                    "stage": stage})


def _keep(db) -> None:
    """Commit a validated stage when the caller asked for checkpoints (the task pipeline rolls back a failed step)."""
    if db.info.get("commit_draft_stages"):
        db.commit()


def _checkpoint(db, task_id, purpose: str, payload: dict, label: str, check=None):
    """A validated answer for exactly this stage input from an earlier attempt of the same task and provider, or None."""
    if not task_id:
        return None
    run = db.scalar(select(AIRun).where(AIRun.task_id == task_id, AIRun.purpose == purpose, AIRun.input_hash == payload_hash(payload),
                                        AIRun.provider == label[:20], AIRun.validation_ok.is_(True)).order_by(AIRun.created_at.desc()))
    if run is None or not run.parsed_output:
        return None
    try:
        parsed = SCHEMAS[purpose].model_validate(run.parsed_output)
    except ValidationError:
        return None
    if check and list(check(parsed)):
        return None
    return parsed, run


def expected_output(n_groups: int) -> int:
    s = get_settings()
    return int(s.AI_OUTPUT_TOKENS_BASE + n_groups * s.AI_OUTPUT_TOKENS_PER_AD_GROUP)


def single_request_fits(provider, payload: dict) -> tuple[bool, str]:
    """Whether the whole campaign can be drafted in one request, and if not, why (in plain words)."""
    s = get_settings()
    n = len(payload.get("services") or [])
    need, cap = expected_output(n), int(s.AI_DRAFT_MAX_OUTPUT_TOKENS)
    if need > cap:
        return False, f"{n} ad groups need about {need:,} output tokens, more than the {cap:,}-token output budget of one request"
    budget = ai_service.budget_for(provider)
    est = ai_service.request_tokens("DRAFT_CAMPAIGN", payload)
    if budget and est > budget:
        return False, f"the one-request draft is ~{est:,} tokens, more than the ~{budget:,}-token per-minute budget"
    return True, ""


def draft_campaign(db: Session, payload: dict, *, provider, label: str, task_id: str | None, role: str = "main") -> tuple[CampaignDraft, AIRun, dict]:
    """Returns (complete validated draft, the AIRun that holds it, info {mode, reason, runs})."""
    if (get_settings().AI_DRAFT_MODE or "staged").lower() == "auto":
        fits, reason = single_request_fits(provider, payload)
        if fits:
            try:
                parsed, run = ai_service.generate(db, "DRAFT_CAMPAIGN", payload, task_id=task_id, provider=provider, label=label, role=role,
                                                  max_output_tokens=int(get_settings().AI_DRAFT_MAX_OUTPUT_TOKENS), split_on_truncation=True,
                                                  check=lambda r: phone_unfixable(r.ad_groups))
                try:
                    parsed, removed = strip_phone_text(parsed)
                except ValueError as exc:
                    raise ai_service.AIOutputInvalid(f"The draft keeps a phone number in its ad text; nothing was created: {exc}",
                                                     details={"error_kind": "policy"}) from exc
                return parsed, run, {"mode": "single", "runs": [run.id], "phone_text_removed": removed}
            except (ai_service.TokenBudgetExceeded, ai_service.OutputTruncated) as exc:
                reason = exc.message.removesuffix("; nothing was executed").removesuffix("; nothing was used").removesuffix("; nothing was sent")
    else:
        reason = "structure first, then one small request per ad group"
    research_events.emit("note", f"{label}: drafting in stages ({reason})", stage="draft", provider=label, reason=reason)
    return _staged(db, payload, provider=provider, label=label, task_id=task_id, reason=reason, role=role)


# ------------------------------------------------------------------------------------------------------------- stages
def _keywords(payload: dict) -> dict:
    """The compact keyword input ({keywords_by_service, irrelevant_terms}), whichever shape the caller passed."""
    kt = payload.get("keyword_table") or {}
    if isinstance(kt, list):
        from app.services.planner import compact_keywords
        kt = compact_keywords(kt)
    return kt


def _base(payload: dict) -> dict:
    return {k: payload[k] for k in BUSINESS_KEYS if k in payload}


def _spec_payload(payload: dict, top: int) -> dict:
    kt = _keywords(payload)
    kws = kt.get("keywords_by_service") or {}
    services = [{"name": x["name"], "landing_page": x.get("landing_page", ""), "researched_keywords": len(kws.get(x["name"], [])),
                 **({"top_keywords": kws.get(x["name"], [])[:top]} if top else {})} for x in payload.get("services") or []]
    out = {**_base(payload), "measurement": payload.get("measurement"), "monthly_budget": payload.get("monthly_budget"),
           "feasibility": payload.get("feasibility"), "note": payload.get("note", ""), "services": services,
           "irrelevant_terms": kt.get("irrelevant_terms") or [],
           **({"known_pages": payload["known_pages"]} if payload.get("known_pages") else {}),
           **({"search_evidence": payload["search_evidence"]} if payload.get("search_evidence") else {}),
           **({"competitor_evidence": payload["competitor_evidence"]} if payload.get("competitor_evidence") else {})}
    generic = kws.get("Generic")
    if generic and top:
        out["generic_keywords"] = generic[:top]
    return out


def _norm_url(u: str) -> str:
    return (u or "").strip().lower().split("#")[0].rstrip("/")


def _spec_check(services: list[dict], known_pages: list[str] | None = None):
    want = {normalize_term(x["name"]): x for x in services}
    known = {_norm_url(u) for u in known_pages or [] if u}

    def check(spec) -> list[str]:
        errs = []
        seen = {}
        for g in spec.ad_groups:
            key = normalize_term(g.service)
            if key not in want:
                errs.append(f"ad group '{g.name}' uses service '{g.service}', which is not one of the listed services")
                continue
            if key in seen:
                errs.append(f"service '{g.service}' has more than one ad group")
            seen[key] = g
            page = want[key].get("landing_page") or ""
            if page and g.landing_page != page:
                errs.append(f"ad group '{g.name}' must use the landing page {page}")
            elif not page and known and _norm_url(g.landing_page) not in known:  # never an invented path
                errs.append(f"ad group '{g.name}' uses {g.landing_page}, which is not a page found on the website; use one of known_pages")
        missing = [x["name"] for k, x in want.items() if k not in seen]
        if missing:
            errs.append("every listed service needs one ad group; missing: " + ", ".join(missing))
        names = [g.name for g in spec.ad_groups]
        if len(set(map(normalize_term, names))) != len(names):
            errs.append("ad group names must be unique")
        repair_budget_allocation(spec)
        return errs
    return check


def repair_budget_allocation(spec) -> None:
    """A share for an ad group that is not in the plan ("General Services", found live twice on a free model) is dropped and the
    remaining shares are rescaled to the same total. Nothing is invented: with no valid share left, the allocation is empty and the
    budget analysis splits the budget itself."""
    names = {normalize_term(g.name) for g in spec.ad_groups}
    kept = [b for b in spec.budget_allocation if normalize_term(b.ad_group) in names]
    if len(kept) == len(spec.budget_allocation):
        return
    total, left = sum(b.percent for b in spec.budget_allocation), sum(b.percent for b in kept)
    for b in kept:
        b.percent = round(min(100.0, b.percent * total / left), 1) if left else b.percent
    spec.budget_allocation = kept


def _batch_payload(payload: dict, spec, batch: list) -> dict:
    kws = _keywords(payload).get("keywords_by_service") or {}
    names = {g.name for g in batch}
    # ad copy never carries the phone number (the call asset does): not sending it stops a free model writing "Call (602) ..." into
    # every headline, which failed both attempts of a live draft
    return {**{k: v for k, v in _base(payload).items() if k != "phone"},
            "campaign": {"campaign_name": spec.campaign_name, "bidding_strategy": spec.bidding_strategy, "location_note": spec.location_note},  # campaign negatives are applied by code (drop_campaign_negatives)
            "other_ad_groups": [{"name": g.name, "service": g.service} for g in spec.ad_groups if g.name not in names],
            "ad_groups": [{"name": g.name, "service": g.service, "landing_page": g.landing_page,
                           "researched_keywords": kws.get(g.service, [])} for g in batch]}


PHONE_IN_TEXT = re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")


def phone_text_issues(groups) -> list[str]:
    """Google does not allow phone numbers in responsive search ad text; the number belongs in a call asset."""
    out = []
    for g in groups:
        for a in (g.ads if hasattr(g, "ads") else g.get("ads", [])):
            texts = [*(a.headlines if hasattr(a, "headlines") else a.get("headlines", [])),
                     *(a.descriptions if hasattr(a, "descriptions") else a.get("descriptions", []))]
            out += [f"ad group '{getattr(g, 'name', None) or g.get('name')}': remove the phone number from “{t}” (phone numbers are not allowed "
                    "in ad text; the call asset carries the number)" for t in texts if PHONE_IN_TEXT.search(t or "")]
    return out


PHONE_MINIMUM = {"headlines": 3, "descriptions": 2}
BARE_CALL = ("call", "call us", "call now", "call today")


def _without_phone(text: str, kind: str) -> str | None:
    """The line with its phone number taken out, or None when nothing useful is left
    ("Call 212-555-0142 today for a quote." -> "Call today for a quote."; "Call (602) 344-9027" -> None)."""
    c = re.sub(r"\s{2,}", " ", PHONE_IN_TEXT.sub("", text)).strip(" -–—:,.")
    c = re.sub(r"\b(at|on)\s*$", "", c).strip(" -–—:,")
    if len(c) < 8 or c.lower() in BARE_CALL:
        return None
    return c + ("." if kind == "descriptions" and not c.endswith((".", "!", "?")) else "")


def _ads_of(g) -> list[dict]:
    return [a.model_dump() if hasattr(a, "model_dump") else a for a in (g.ads if hasattr(g, "ads") else g.get("ads", []))]


def phone_unfixable(groups) -> list[str]:
    """Phone numbers in ad text that `strip_phone_text` cannot repair: an ad that would keep too few headlines or descriptions.
    Repairable lines are not an error (they are cleaned before validation), so a retry is only spent when it is needed."""
    out = []
    for g in groups:
        name = getattr(g, "name", None) or g.get("name")
        for a in _ads_of(g):
            for k, least in PHONE_MINIMUM.items():
                texts = a.get(k, [])
                kept = [t for t in texts if not PHONE_IN_TEXT.search(t or "") or _without_phone(t, k)]
                if len(kept) < least and len(kept) < len(texts):
                    out += [f"ad group '{name}': remove the phone number from “{t}” (phone numbers are not allowed in ad text; the call "
                            "asset carries the number)" for t in texts if PHONE_IN_TEXT.search(t or "") and not _without_phone(t, k)]
    return out


def strip_phone_text(draft: CampaignDraft) -> tuple[CampaignDraft, list[str]]:
    """Last safety net before validation: drop headlines/descriptions that contain a phone number and use the call asset instead, so a
    phone number never reaches an approval version. Returns (draft, removed texts)."""
    d = draft.model_dump()
    removed = []
    for g in d.get("ad_groups", []):
        for a in g.get("ads", []):
            for k, least in PHONE_MINIMUM.items():
                out = []
                for i, t in enumerate(a.get(k, [])):
                    if not PHONE_IN_TEXT.search(t or ""):
                        out.append(t)
                        continue
                    removed.append(t)
                    c = _without_phone(t, k)
                    remaining = len(out) + len(a.get(k, [])) - i - 1
                    if c:
                        out.append(c)
                    elif remaining < least:
                        raise ValueError(f"an ad would keep fewer than {least} {k} after removing the phone number from “{t}”")
                a[k] = out
    if not removed:
        return draft, []
    d["use_call_asset"] = True
    return CampaignDraft.model_validate(d), removed


def drop_campaign_negatives(groups: list[dict], campaign_negatives: list[str]) -> list[dict]:
    """Ad group negatives that repeat a campaign negative (case and spacing ignored) are removed: the campaign negative already applies to
    every ad group. The AI is not shown the campaign negatives for the content stage, so this is done here, not by the prompt."""
    have = {normalize_term(n) for n in campaign_negatives or []}
    return [{**g, "negatives": [n for n in g.get("negatives", []) if normalize_term(n) not in have]} for g in groups]


def _only(groups, want: list[str]) -> list:
    """The requested ad groups, each once (the first answer for a name wins)."""
    seen, out = set(), []
    for g in groups:
        if g.name in want and g.name not in seen:
            seen.add(g.name)
            out.append(g)
    return out


def _batch_check(batch: list):
    want = [g.name for g in batch]

    def check(res) -> list[str]:
        mine = _only(res.ad_groups, want)  # extra or repeated groups are dropped by _content, not a reason to ask again
        missing = [n for n in want if n not in {g.name for g in mine}]
        errs = [f"return these ad groups: {', '.join(want)} (missing: {', '.join(missing)})"] if missing else []
        return errs + phone_unfixable(mine)
    return check


def _batches(payload: dict, spec, budget: int | None) -> list[list]:
    """Staged mode: one ad group per request. "auto" mode packs groups into requests that fit the prompt and output budgets."""
    if (get_settings().AI_DRAFT_MODE or "staged").lower() != "auto":
        return [[g] for g in spec.ad_groups]
    cap = int(get_settings().AI_STAGE_MAX_OUTPUT_TOKENS)
    out, cur = [], []
    for g in spec.ad_groups:
        trial = [*cur, g]
        too_big_out = expected_output(len(trial)) > cap
        too_big_in = bool(budget) and ai_service.request_tokens("DRAFT_AD_GROUP_CONTENT", _batch_payload(payload, spec, trial)) > budget
        if cur and (too_big_out or too_big_in):
            out.append(cur)
            cur = [g]
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out


def _stage_name(spec, batch: list) -> str:
    idx = [spec.ad_groups.index(g) + 1 for g in batch]
    return f"ad group {idx[0]}" if len(idx) == 1 else f"ad groups {idx[0]}-{idx[-1]}"


def _answer_cap(n_groups: int) -> int:
    return min(int(get_settings().AI_STAGE_MAX_OUTPUT_TOKENS), GROUP_ANSWER_TOKENS * max(1, n_groups))


def _compact(bp: dict) -> dict:
    """The same ad group request with less to write: the strongest keywords only and a shorter ad."""
    return {**bp, "ad_groups": [{**g, "researched_keywords": (g.get("researched_keywords") or [])[:25]} for g in bp["ad_groups"]],
            "output_limits": COMPACT,
            "instruction": f"Keep the answer short: at most {COMPACT['max_keywords']} keywords, {COMPACT['max_headlines']} headlines and "
                           f"{COMPACT['max_descriptions']} descriptions per ad group. Return only the JSON object."}


def _content(db, payload, spec, batch, *, provider, label, task_id, runs: list, role: str = "main", budget: _Budget | None = None) -> dict:
    """Keywords/negatives/ads for `batch`. A validated earlier answer for the same input is reused. A cut-off answer for several groups
    splits the batch; for one group it is asked once more in compact form. A truncated or invalid answer is never used."""
    stage = _stage_name(spec, batch)
    bp = _batch_payload(payload, spec, batch)
    check = _batch_check(batch)
    hit = _checkpoint(db, task_id, "DRAFT_AD_GROUP_CONTENT", bp, label, check) or _checkpoint(db, task_id, "DRAFT_AD_GROUP_CONTENT", _compact(bp), label, check)
    if hit:
        research_events.emit("note", f"{label}: reusing the validated {stage} from an earlier attempt (no new request)", stage="draft",
                             provider=label, checkpoint=hit[1].id)
        runs.append(hit[1])
        if budget:
            budget.reused += 1
        return {g.name: g for g in _only(hit[0].ad_groups, [b.name for b in batch])}
    if budget:
        budget.check(stage)
    try:
        res, run = ai_service.generate(db, "DRAFT_AD_GROUP_CONTENT", bp, task_id=task_id, provider=provider, role=role,
                                       label=label, max_output_tokens=_answer_cap(len(batch)),
                                       stage=stage, split_on_truncation=True, check=check)
        runs.append(run)
        budget.spend(run) if budget else None
        _keep(db)
        return {g.name: g for g in _only(res.ad_groups, [b.name for b in batch])}
    except (ai_service.TokenBudgetExceeded, ai_service.OutputTruncated) as exc:
        if len(batch) > 1:
            half = len(batch) // 2
            research_events.emit("note", f"{label}: splitting {stage} into smaller requests", stage="draft", provider=label)
            return {**_content(db, payload, spec, batch[:half], provider=provider, label=label, task_id=task_id, runs=runs, role=role, budget=budget),
                    **_content(db, payload, spec, batch[half:], provider=provider, label=label, task_id=task_id, runs=runs, role=role, budget=budget)}
        first = exc.message.removesuffix("; nothing was used").removesuffix("; nothing was executed")
        if isinstance(exc, ai_service.OutputTruncated):  # targeted retry: this ad group only, asking for less
            research_events.emit("note", f"{label}: {stage} ('{batch[0].name}') was cut off; asking once more for a compact answer", stage="draft",
                                 provider=label, level="warn")
            if budget:
                budget.check(stage + " (compact retry)")
            try:
                res, run = ai_service.generate(db, "DRAFT_AD_GROUP_CONTENT", _compact(bp), task_id=task_id, provider=provider, role=role,
                                               label=label, max_output_tokens=_answer_cap(1), stage=stage + " (compact)",
                                               split_on_truncation=True, check=check)
                runs.append(run)
                budget.spend(run) if budget else None
                return {g.name: g for g in _only(res.ad_groups, [b.name for b in batch])}
            except (ai_service.TokenBudgetExceeded, ai_service.OutputTruncated) as exc2:
                first = f"{first}; compact retry: {exc2.message.removesuffix('; nothing was used').removesuffix('; nothing was executed')}"
        raise ai_service.AIOutputInvalid(
            f"Drafting stopped at {stage} ('{batch[0].name}'): {first}. The other stages were kept as checkpoints and are reused when "
            "the draft is retried; nothing was created", details={**exc.details, "stage": stage, "error_kind": "output_truncated"}) from exc


def _staged(db, payload, *, provider, label, task_id, reason: str, role: str = "main") -> tuple[CampaignDraft, AIRun, dict]:
    budget = ai_service.budget_for(provider)
    spend = _Budget()
    runs: list[AIRun] = []
    # 1. the shared plan (reduce only the keyword preview if the plan request itself is too large; nothing else is cut)
    spec_payload = None
    for top in TOP_KEYWORDS:
        spec_payload = _spec_payload(payload, top)
        if not budget or ai_service.request_tokens("DRAFT_CAMPAIGN_SPEC", spec_payload) <= budget:
            break
    spec_check = _spec_check(payload.get("services") or [], payload.get("known_pages"))
    hit = _checkpoint(db, task_id, "DRAFT_CAMPAIGN_SPEC", spec_payload, label, spec_check)
    if hit:
        spec, spec_run = hit
        spend.reused += 1
        research_events.emit("note", f"{label}: reusing the validated campaign plan from an earlier attempt (no new request)", stage="draft",
                             provider=label, checkpoint=spec_run.id)
    else:
        spec, spec_run = ai_service.generate(db, "DRAFT_CAMPAIGN_SPEC", spec_payload, task_id=task_id, provider=provider, label=label, role=role,
                                             max_output_tokens=int(get_settings().AI_STAGE_MAX_OUTPUT_TOKENS), stage="campaign plan",
                                             check=spec_check)
        spend.spend(spec_run)
        _keep(db)
    runs.append(spec_run)
    research_events.emit("note", f"{label}: campaign plan fixed with {len(spec.ad_groups)} ad group(s); writing their keywords and ads",
                         stage="draft", provider=label, ad_groups=[g.name for g in spec.ad_groups][:30])
    # 2. contents, one ad group per request (staged mode), against the fixed plan
    contents: dict = {}
    for batch in _batches(payload, spec, budget):
        contents.update(_content(db, payload, spec, batch, provider=provider, label=label, task_id=task_id, runs=runs, role=role, budget=spend))
    # 3. deterministic assembly + the complete schema
    groups = []
    for g in spec.ad_groups:
        c = contents.get(g.name)
        if c is None:  # cannot happen after the batch checks; never assemble around a gap
            raise ai_service.AIOutputInvalid(f"No content was produced for ad group '{g.name}'; nothing was created",
                                             details={"error_kind": "schema_invalid"})
        groups.append({"name": g.name, "service": g.service, "landing_page": g.landing_page,
                       "keywords": [k.model_dump() for k in c.keywords], "negatives": c.negatives, "ads": [a.model_dump() for a in c.ads]})
    assembled = {**spec.model_dump(exclude={"ad_groups"}), "ad_groups": drop_campaign_negatives(groups, spec.campaign_negatives)}
    try:
        draft, phone_removed = strip_phone_text(CampaignDraft.model_validate(assembled))
    except ValidationError as exc:
        raise ai_service.AIOutputInvalid(f"The assembled campaign draft failed the campaign schema; nothing was created: {str(exc)[:600]}",
                                         details={"error_kind": "schema_invalid"}) from exc
    except ValueError as exc:
        raise ai_service.AIOutputInvalid(f"The draft keeps a phone number in its ad text; nothing was created: {exc}",
                                         details={"error_kind": "policy"}) from exc
    spec_t = PROMPTS["DRAFT_CAMPAIGN"]
    record = AIRun(task_id=task_id, purpose="DRAFT_CAMPAIGN", provider=label[:20], model=spec_run.model,
                   prompt_template_id=f"{spec_t['id']}_staged", prompt_version="1.0", input_hash=payload_hash(payload),
                   attempt=1, stage="assembled", provider_status="assembled", validation_ok=True, parsed_output=draft.model_dump(), role=role[:20],
                   tokens_in=sum(r.tokens_in for r in runs), tokens_out=sum(r.tokens_out for r in runs),
                   latency_ms=sum(r.latency_ms for r in runs), finish_reason="stop",
                   raw_output=f"Assembled by code from {len(runs)} validated stage answers: " + ", ".join(r.id for r in runs))
    db.add(record)
    db.flush()
    research_events.emit("ai_result", f"{label} returned a valid draft campaign (assembled from {len(runs)} stages)", stage="draft",
                         purpose="DRAFT_CAMPAIGN", provider=label, model=spec_run.model, usage_in=record.tokens_in, usage_out=record.tokens_out,
                         stages=len(runs))
    return draft, record, {"mode": "staged", "reason": reason, "runs": [r.id for r in runs], "stages": len(runs),
                           "requests": spend.requests, "output_tokens": spend.out,
                           "reused_checkpoints": spend.reused, "phone_text_removed": phone_removed}
