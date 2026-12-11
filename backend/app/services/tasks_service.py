"""Task form + workflow orchestration. Runs every applicable step automatically up to the approval stage.
Nothing is changed in Google Ads by a task run."""
from __future__ import annotations

import copy
import re

import traceback

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.adapters import registry
from app.adapters.base import AdapterError
from app.core import clock, tenancy
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.util import daily_budget_micros, normalize_term
from app.db.session import SessionLocal
from app.models import AIRun, Ad, AdGroup, Audit, Business, Campaign, CampaignPlan, Client, FeasibilityResult, GoogleAdsAccount, Keyword, Task, User
from app.services import (accounts_service, activity, ai_service, approvals, audits, auth_service, clients_service, draft_repairs, feasibility,
                          keyword_intel, intake, measurement, planner, research_events, validation)

TASK_TYPES = {
    "BUILD_CAMPAIGN": {"needs": "business", "fields": ["services", "monthly_budget", "weekly_target", "radius_miles", "zip_codes", "service_areas"]},
    "ADD_AD_GROUP": {"needs": "campaign", "fields": ["service", "landing_page"]},
    "ADD_AD": {"needs": "ad_group", "fields": ["landing_page"]},
    "ADD_KEYWORDS": {"needs": "ad_group", "fields": ["starter_words"]},
    "EDIT_AD": {"needs": "ad", "fields": ["change_request"]},
    "PAUSE_AD": {"needs": "ad", "fields": ["reason"]},
    "CHANGE_BUDGET": {"needs": "campaign", "fields": ["monthly_budget"]},
    "CHANGE_TARGET": {"needs": "campaign", "fields": ["weekly_target"]},
    "CHANGE_LOCATIONS": {"needs": "campaign", "fields": ["radius_miles", "zip_codes"]},
    "AUDIT_ONLY": {"needs": "business", "fields": []},
}


ELIGIBLE_PARENT = ("PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED", "APPROVED")


def parent_campaign_plan(db: Session, client_id: str, plan_id: str):
    """The current version of an unpublished campaign plan of this client, and its approval. Raises when it cannot take an ad group."""
    from app.models import Approval
    p = db.get(CampaignPlan, plan_id)
    if not p or p.client_id != client_id or p.scope != "CAMPAIGN":
        raise ValidationFailed("Select a campaign that belongs to this client")
    owner = db.get(Task, p.task_id)
    if owner is None or owner.plan_id != p.id:
        raise ValidationFailed("That is not the current version of the campaign plan; choose the campaign again")
    ap = db.get(Approval, owner.approval_id) if owner.approval_id else None
    if ap is not None and ap.status not in ELIGIBLE_PARENT:
        raise ValidationFailed(f"The campaign plan's approval is {ap.status.replace('_', ' ').lower()}; it cannot take a new ad group")
    return p, ap


def create(db: Session, actor: User, data: dict) -> Task:
    ttype = data.get("task_type")
    if ttype not in TASK_TYPES:
        raise ValidationFailed(f"Unknown task type {ttype}")
    auth_service.require(actor, "audits.run" if ttype == "AUDIT_ONLY" else "tasks.run")
    client = db.get(Client, data.get("client_id") or "")
    if not client:
        raise ValidationFailed("Client is required")
    auth_service.require_client_access(db, actor, client.id)
    if client.automation_frozen and ttype != "AUDIT_ONLY":
        pass  # frozen automation does not block human-driven tasks; it is shown as a warning
    fields = data.get("fields") or {}
    needs = TASK_TYPES[ttype]["needs"]
    business_id = data.get("business_id")
    campaign_id, ad_group_id, ad_id = data.get("campaign_id"), data.get("ad_group_id"), data.get("ad_id")
    parent_plan = None
    if ttype == "ADD_AD_GROUP" and not campaign_id and fields.get("parent_plan_id"):
        # an approved (or pending) internal campaign plan that is not published yet: the new ad group becomes a new version of THAT plan,
        # never a second campaign. Its approval is superseded only with explicit confirmation when it is already approved.
        parent_plan, parent_appr = parent_campaign_plan(db, client.id, fields["parent_plan_id"])
        if parent_appr is not None and parent_appr.status == "APPROVED" and not fields.get("confirm_supersede"):
            raise Conflict("This campaign is approved. Adding an ad group creates a new version of it that must be approved again; confirm to continue.")
        business_id = business_id or parent_plan.business_id
        needs = "business"
    if needs in ("campaign", "ad_group", "ad"):
        if ad_id:
            ad = db.get(Ad, ad_id)
            ad_group_id = ad_group_id or (ad.ad_group_id if ad else None)
        if ad_group_id:
            g = db.get(AdGroup, ad_group_id)
            campaign_id = campaign_id or (g.campaign_id if g else None)
        camp = db.get(Campaign, campaign_id or "")
        if not camp or camp.client_id != client.id:
            raise ValidationFailed("Select a campaign that belongs to this client")
        if camp.is_read_only:
            raise ValidationFailed(f"{camp.campaign_type} campaigns are read-only in V1")
        business_id = business_id or camp.business_id
        if needs in ("ad_group", "ad") and not ad_group_id:
            raise ValidationFailed("Select an ad group")
        if needs == "ad" and not ad_id:
            raise ValidationFailed("Select an ad")
    if not business_id:
        businesses = client.businesses
        if len(businesses) == 1:
            business_id = businesses[0].id
        else:
            raise ValidationFailed("Select a business")
    b = db.get(Business, business_id)
    if not b or b.client_id != client.id:
        raise ValidationFailed("Business does not belong to this client")
    if not b.website_url:
        raise ValidationFailed("The business profile needs a website before tasks can run")
    if ttype == "BUILD_CAMPAIGN":
        # Both are optional: the budget is recommended from evidence, and the weekly target falls back to the client's.
        for k in ("monthly_budget", "weekly_target"):
            if fields.get(k) not in (None, "") and float(fields[k]) <= 0:
                raise ValidationFailed(f"{'Monthly budget' if k == 'monthly_budget' else 'Weekly conversion target'} must be greater than 0 when supplied")
        if not fields.get("weekly_target") and client.weekly_conversion_target:
            fields["weekly_target"] = client.weekly_conversion_target
            fields["weekly_target_source"] = "client"
        from app.services import currency
        fields.setdefault("budget_currency", currency.money_currency(db, b))  # a budget typed here is in the account's currency
        fields.setdefault("services", [s.name for s in clients_service.active_services(b)])
        if not fields["services"]:
            raise ValidationFailed("Add at least one service to the business profile")
        fields.setdefault("radius_miles", b.default_radius_miles)
        if "service_areas" in fields:  # the campaign's own selection from the verified profile areas (cities / ZIPs)
            from app.services.client_profile import parse_area
            raw = [str(x).strip() for x in (fields.get("service_areas") or []) if str(x).strip()]
            def _ok(x: str) -> bool:
                a = parse_area(x)
                return bool(a and (a.get("zip") or re.search(r"[A-Za-z]{2}", a.get("city") or "")))
            bad = [x for x in raw if not _ok(x)]
            if bad:
                raise ValidationFailed(f"Could not read these service areas: {', '.join(bad[:3])}. Use “City, ST” or a 5-digit ZIP code.")
            if not raw:
                raise ValidationFailed("Select at least one service area for the campaign (or remove the selection to use the profile's areas)")
            fields["service_areas"] = raw
            fields["service_areas_source"] = "task_selection"
    if ttype == "CHANGE_BUDGET" and float(fields.get("monthly_budget") or 0) <= 0:
        raise ValidationFailed("New monthly budget is required")
    if ttype == "CHANGE_TARGET" and float(fields.get("weekly_target") or 0) <= 0:
        raise ValidationFailed("New weekly target is required")
    if ttype == "ADD_AD_GROUP" and not fields.get("service"):
        raise ValidationFailed("Service is required")
    report = intake.validate(db, b, client, ttype, fields)
    if report["status"] != "OK":
        first = next(i for i in report["issues"] if i["severity"] in ("BLOCKER", "QUESTION"))
        raise ValidationFailed(("Intake check: " + first["message"]) if report["status"] == "BLOCKED" else
                               ("Clarification needed: " + first["message"] + " " + first["question"]),
                               code="intake_blocked" if report["status"] == "BLOCKED" else "clarification_required",
                               details={"intake": report})
    if b is not None and "budget_currency" not in fields:  # amounts typed for this task are in the account's currency
        from types import SimpleNamespace
        fields["budget_currency"] = task_money(db, SimpleNamespace(campaign_id=campaign_id, business_id=b.id))
    if ttype == "BUILD_CAMPAIGN":  # the plan's campaign allowance (overall and for the selected model), reserved atomically
        fields["usage_reservation"] = _reserve_campaign(db)
    t = Task(client_id=client.id, business_id=b.id, task_type=ttype, intake=report, campaign_id=campaign_id, ad_group_id=ad_group_id,
             ad_id=ad_id, fields=fields, human_plan=data.get("human_plan") or "", note=data.get("note") or "",
             created_by_id=actor.id, status="QUEUED", source_type=(registry.optional("google_ads").source if registry.optional("google_ads") else "NONE"))
    db.add(t)
    db.flush()
    activity.log(db, "task.created", actor=actor, entity="task", entity_id=t.id, client_id=client.id,
                 details={"type": ttype, "fields": fields})
    return t


def _reserve_campaign(db: Session) -> dict | None:
    from app.models import Workspace
    from app.services.saas import ai_catalog, entitlements
    ent = entitlements.current(db)
    if ent is None or ent.unlimited:
        return None
    model_id = ai_catalog.selected_model_id(db, db.get(Workspace, ent.workspace_id), ent)
    return entitlements.consume_campaign(db, model_id)


FLOWS = {
    # The budget is analysed AFTER drafting, from the keywords selected into the draft and their measured metrics (budget_analysis.py);
    # onboarding and the task form only supply the client's budget limit and goal. Then validation and human approval.
    "BUILD_CAMPAIGN": ["load", "measurement", "audits", "keywords", "overlap", "intelligence", "draft", "feasibility", "human", "validate", "approval"],
    "ADD_AD_GROUP": ["load", "measurement", "audits", "keywords", "overlap", "intelligence", "draft", "feasibility", "human", "validate", "approval"],
    "ADD_AD": ["load", "audits", "draft", "validate", "approval"],
    "ADD_KEYWORDS": ["load", "measurement", "keywords", "overlap", "validate", "approval"],
    "EDIT_AD": ["load", "draft", "validate", "approval"],
    "PAUSE_AD": ["load", "validate", "approval"],
    "CHANGE_BUDGET": ["load", "validate", "approval"],
    "CHANGE_TARGET": ["load", "feasibility", "validate", "approval"],
    "CHANGE_LOCATIONS": ["load", "validate", "approval"],
    "AUDIT_ONLY": ["load", "measurement", "account_audit"],
}
STOP_STEPS = ("Stopped", "error")  # the closing entry of a failed task ("error" in tasks stored before it was renamed)
STEP_NAMES = {"load": "Load account", "measurement": "Conversion measurement audit", "audits": "Audits (website, GBP, competitors)",
              "intelligence": "Intelligence record", "keywords": "Keyword research", "overlap": "Overlap check", "feasibility": "Budget analysis (after drafting)",
              "draft": "AI draft", "human": "Human plan comparison",
              "validate": "Validation", "approval": "Approval request", "account_audit": "Read-only account audit (90 days)"}
# the stage key each step reports its live events under (the research audits report their own website / gbp / competitors stages)
STAGE_OF_STEP = {"load": "account", "audits": "research"}
DRAFT_PURPOSES = ("DRAFT_CAMPAIGN", "DRAFT_CAMPAIGN_SPEC", "DRAFT_AD_GROUP_CONTENT", "DRAFT_AD_GROUP", "DRAFT_AD")
RESEARCH_MAX_AGE_DAYS = 14   # a draft retry reuses this task's research only while it is this fresh
ACTIVE_STATUSES = ("QUEUED", "RUNNING", "RETRYING_DRAFT")


def _error_text(exc: Exception) -> str:
    """The app's own errors read as written (they already name the cause); unexpected ones keep their type for diagnosis."""
    from app.core.errors import AppError
    return exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {str(exc)}"


class RetryUnavailable(ValidationFailed):
    code = "retry_unavailable"


class Stop(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class Runner:
    def __init__(self, db: Session, task: Task):
        self.db, self.task = db, task
        self.business = db.get(Business, task.business_id)
        self.client = db.get(Client, task.client_id)
        self.actor = db.get(User, task.created_by_id) if task.created_by_id else None
        self.account: GoogleAdsAccount | None = accounts_service.account_for_business(db, self.business)
        self.campaign = db.get(Campaign, task.campaign_id) if task.campaign_id else None
        self.ad_group = db.get(AdGroup, task.ad_group_id) if task.ad_group_id else None
        self.ad = db.get(Ad, task.ad_id) if task.ad_id else None
        pid = (task.fields or {}).get("parent_plan_id") if task.task_type == "ADD_AD_GROUP" and not task.campaign_id else None
        self.parent_plan: CampaignPlan | None = db.get(CampaignPlan, pid) if pid else None  # an unpublished campaign plan being expanded
        self.ctx: dict = {}

    def step(self, name: str, fn, key: str = ""):
        """Run one step, persist its state before and after, and record it as live events (stage = `key`) for the build workspace."""
        stage = STAGE_OF_STEP.get(key, key)
        entry = {"name": name, "status": "RUNNING", "started_at": clock.now().isoformat(), **({"key": key} if key else {})}
        self.task.steps = [*self.task.steps, dict(entry)]  # store a copy: in-place mutation would hide the change
        self.task.current_step = name
        self.db.commit()
        research_events.emit("stage_started", name, stage=stage, step=key)
        try:
            with research_events.staged(stage):
                summary = fn() or ""
            entry.update(status="DONE", summary=summary if isinstance(summary, str) else str(summary))
            research_events.emit("stage_completed", name, stage=stage, step=key, summary=entry["summary"][:400] or None)
        except Stop as stop:
            entry.update(status="STOPPED", summary=stop.message[:400])
            research_events.emit("stage_waiting" if stop.status.startswith("AWAITING") else "stage_failed", name, stage=stage, step=key,
                                 level="warn" if stop.status.startswith("AWAITING") else "error", summary=stop.message[:400], status=stop.status)
            raise
        except Exception as exc:
            entry.update(status="FAILED", summary=_error_text(exc)[:600])
            research_events.emit("stage_failed", name, stage=stage, step=key, level="error", summary=entry["summary"])
            raise
        finally:
            entry["finished_at"] = clock.now().isoformat()
            self.task.steps = [*self.task.steps[:-1], dict(entry)]
            flag_modified(self.task, "steps")
            self.db.commit()

    # ---------------------------------------------------------------- steps
    def s_load(self):
        if not self.account:
            if self.task.task_type == "AUDIT_ONLY" or self.campaign is not None:
                raise Stop("FAILED", "No Google Ads account is linked to this client")
            # Preparation (research, strategy, draft, validation) does not need an account; deployment does and is blocked at execution.
            research_events.emit("metric_computed", "No Google Ads account linked: preparing without account data", metric="account", linked=False)
            return "No Google Ads account linked: preparing a draft without account data (deployment needs a linked account)"
        counts = accounts_service.sync_account(self.db, self.account)
        research_events.emit("metric_computed", f"Google Ads account {self.account.customer_id} read", metric="account", linked=True,
                             customer_id=self.account.customer_id, campaigns=counts.get("campaigns"))
        return f"Account {self.account.customer_id} read ({registry.get('google_ads').source}): {counts['campaigns']} campaigns"

    def s_measurement(self):
        """What is configured and recorded, as findings. It never stops a task: each later step uses only the specific fact it depends on."""
        r = measurement.audit(self.db, self.business, self.actor)
        self.ctx["measurement"] = r
        issues = [f for f in r.findings if f["result"] == "issue"]
        na = [f for f in r.findings if f["result"] == "not_assessable"]
        research_events.emit("metric_computed", f"{len(r.findings)} measurement checks: {len(issues)} issue(s), {len(na)} not assessable",
                             metric="measurement", checks=len(r.findings), issues=len(issues), not_assessable=len(na),
                             ok=len(r.findings) - len(issues) - len(na), issue_titles=[f["inspected"] for f in issues][:6])
        parts = [f"{len(r.findings)} checks"]
        if issues:
            parts.append(f"{len(issues)} issue(s): " + "; ".join(f"{f['inspected']} — {f['actual']}" for f in issues[:3]))
        if na:
            parts.append(f"{len(na)} could not be assessed ({na[0]['actual']})")
        return ". ".join(parts)

    def s_audits(self):
        f = self.task.fields or {}
        names = f.get("services") or [f.get("service") or (self.ad_group.service if self.ad_group else None)]
        res = audits.run_parallel(self.db, self.business, task_id=self.task.id, actor_id=self.task.created_by_id,
                                  services=[n for n in names if n])
        self.ctx["audits"] = res
        return (f"Website: {res['website'].get('error') or 'ok'}; "
                f"GBP: {'ok' if not res['gbp'].get('error') else res['gbp']['error']}; "
                f"Competitors: {'skipped' if res['competitor'].get('skipped') else 'ok'}")

    def _services_for_task(self) -> list[dict]:
        f = self.task.fields or {}
        web = (self.ctx.get("audits") or {}).get("website") or {}
        lp = web.get("landing_page_map", {})
        all_svcs = {s.name: s for s in clients_service.active_services(self.business)}
        if self.task.task_type == "BUILD_CAMPAIGN":
            names = f.get("services") or list(all_svcs)
        elif self.task.task_type == "ADD_AD_GROUP":
            names = [f["service"]]
        else:
            names = [self.ad_group.service or self.ad_group.name] if self.ad_group else []
        out = []
        for n in names:
            s = all_svcs.get(n)
            page = (f.get("landing_page") if self.task.task_type in ("ADD_AD_GROUP", "ADD_AD") else None) or \
                   (s.landing_page_url if s and s.landing_page_url else None) or lp.get(n) or self.business.website_url
            out.append({"name": n, "landing_page": page, "landing_page_url": page})
        return out

    def _existing_keywords(self) -> dict[str, list[str]]:
        if self.parent_plan is not None:  # the unpublished campaign's own ad groups: the new one must not overlap them
            return {g["name"]: [k["text"] for k in g.get("keywords", [])] for g in (self.parent_plan.draft or {}).get("ad_groups", [])}
        if not self.campaign:
            return {}
        out = {}
        for g in self.db.scalars(select(AdGroup).where(AdGroup.campaign_id == self.campaign.id)):
            out[g.name] = [k.text for k in self.db.scalars(select(Keyword).where(Keyword.ad_group_id == g.id))]
        return out

    def s_keywords(self):
        a = self.ctx.get("audits") or {}
        services = self._services_for_task()
        if self.task.task_type == "ADD_KEYWORDS":
            starters = (self.task.fields or {}).get("starter_words") or ""
            if starters:
                services = [{**services[0], "name": services[0]["name"]}] + [{"name": w.strip(), "landing_page_url": services[0]["landing_page"]}
                                                                             for w in starters.split(",") if w.strip()]
        monthly = float((self.task.fields or {}).get("monthly_budget") or (self.campaign.monthly_budget_micros / 1e6 if self.campaign else 0))
        ctx = audits.build_context(self.db, self.business)
        from app.services import research_customer  # the advertiser account research runs under, for THIS task only
        f = self.task.fields or {}
        ctx["research_customer"] = research_customer.resolve(self.db, self.business, requested=f.get("research_customer_id"),
                                                             confirm_override=bool(f.get("research_customer_override")))
        from app.services import keyword_measurement  # measured where the campaign will run (labelled national when it cannot be)
        ctx["research_geo"] = keyword_measurement.research_geo(self.business, f)
        res = audits.keyword_research(self.db, ctx, a.get("website") or {}, a.get("competitor") or {}, self.task.id,
                                      services=services, existing_keywords=self._existing_keywords(),
                                      daily_budget=monthly / 30.4 if monthly else None)
        self.ctx["keywords"] = res
        row = audits.save_keyword_audit(self.db, self.business, self.task.id, self.task.created_by_id, res)
        kws = res.get("keywords") or []
        clusters = {k: len(v) for k, v in (res.get("clusters") or {}).items()}
        research_events.emit("metric_computed", f"{sum(1 for k in kws if k.get('selected'))} keywords selected in {len(clusters)} cluster(s)",
                             metric="keywords", clusters=clusters, selected=sum(1 for k in kws if k.get("selected")), candidates=len(kws),
                             negatives=len(res.get("negative_ideas") or []), overlaps=len(res.get("overlaps") or []), audit_id=row.id)
        return row.summary

    def s_overlap(self):
        ov = self.ctx["keywords"]["overlaps"]
        research_events.emit("metric_computed", f"{len(ov)} keyword overlap(s) with existing campaigns", metric="overlap", count=len(ov),
                             keywords=[o["keyword"] for o in ov[:12]])
        return f"{len(ov)} overlap(s) found" + (": " + ", ".join(o["keyword"] for o in ov[:5]) if ov else "")

    def _apply_budget_decision(self):
        """A team decision on the budget recommendation is applied to the task fields once (idempotent)."""
        f = dict(self.task.fields or {})
        d = f.get("budget_decision")
        if not d or d.get("applied"):
            return
        if d["decision"] == "ACCEPT_RECOMMENDED" and d.get("monthly_budget"):
            f["monthly_budget"] = float(d["monthly_budget"])
        elif d["decision"] == "ADJUST":
            if d.get("monthly_budget"):
                f["monthly_budget"] = float(d["monthly_budget"])
            if d.get("weekly_target"):
                f["weekly_target"] = float(d["weekly_target"])
        f["budget_decision"] = {**d, "applied": True}
        self.task.fields = f
        flag_modified(self.task, "fields")

    def _final_keyword_rows(self) -> list[dict] | None:
        """Research rows of the keywords actually selected into the current draft (None before a draft exists)."""
        plan = self.ctx.get("plan")
        if plan is None or not isinstance(plan.draft, dict):
            return None
        picked = {normalize_term(k.get("text", "")) for g in (plan.draft.get("ad_groups") or ([plan.draft] if "keywords" in plan.draft else []))
                  for k in g.get("keywords", [])}
        return [r for r in (self.ctx.get("keywords") or {}).get("keywords", []) if normalize_term(r.get("keyword", "")) in picked]

    def _measure_final_keywords(self) -> dict | None:
        """Targeted measurement of the keywords ACTUALLY in the draft before the budget is analysed: research ideas did not measure every
        shortlisted keyword, and the Main AI may have used a keyword the research never listed. Each such keyword gets a research row
        (provenance "draft"), unmeasured rows are measured with Keyword Planner's historical metrics in the campaign's measurement
        geography, and the enriched research is stored so the stored and recomputed budget analyses use the same numbers."""
        from app.services import keyword_measurement
        plan, kw = self.ctx.get("plan"), self.ctx.get("keywords")
        if plan is None or not isinstance(plan.draft, dict) or not isinstance(kw, dict) or not isinstance(kw.get("keywords"), list):
            return None
        table = kw["keywords"]
        index = {normalize_term(r.get("keyword", "")): r for r in table}
        groups = plan.draft.get("ad_groups") or ([plan.draft] if "keywords" in plan.draft else [])
        picked, added = {}, []
        for g in groups:
            for k in g.get("keywords", []):
                n = normalize_term(k.get("text", ""))
                if not n or n in picked:
                    continue
                if n not in index:
                    row = {"keyword": n, "label": "SERVICE" if g.get("service") else None, "service": g.get("service"), "ad_group": g.get("name"),
                           "match_types": [k.get("match_type")], **{m: None for m in ("avg_monthly_searches", "competition", "low_top_of_page_bid_micros",
                                                                                      "high_top_of_page_bid_micros", "cpc", "cpc_kind", "average_cpc_micros")},
                           "selected": True, "research_selected": False, "selection_status": "draft_only",
                           "selection_basis": "chosen by the Main AI draft; not in the keyword research",
                           "sources": [{"source": "draft", "label": "Main AI draft (not in keyword research)"}], "uncertainty": ["search volume unavailable"],
                           "metrics": keyword_intel.unavailable_metrics("Not in the keyword research: measured after drafting when possible."),
                           "measurement_status": "unmeasured", "forecast_eligible": False, "forecast_reason": "no measured search volume"}
                    table.append(row)
                    index[n] = row
                    added.append(n)
                picked[n] = index[n]
        geo = kw.get("measurement_geo") or keyword_measurement.research_geo(self.business, self.task.fields or {})
        kp = kw.get("keyword_planner") or {}
        cust = kp.get("customer") or {}
        # the same refusal would repeat: no second request when research recorded an access problem or a missing integration
        usable = cust.get("status") == "resolved" and not kp.get("access_problem") and not kp.get("not_configured")
        rep = keyword_measurement.enrich(picked, cust.get("customer_id") if usable else None, geo, table=True,
                                         purpose="final draft keywords", stage="feasibility")
        if not usable and rep["requested"] == 0 and not rep["available"]:
            rep["error"] = kp.get("access_note") or kp.get("reason") or rep["error"]
        keyword_measurement.label_rows(picked.values(), geo)
        rep.update(draft_keywords=len(picked), added_from_draft=added[:50],
                   measured_after=sum(1 for r in picked.values() if r.get("avg_monthly_searches") is not None))
        kw["final_measurement"] = rep
        if kw is not None:  # the stored research carries the measurement report and every enriched row (stored = recomputed)
            row = self.db.scalar(select(Audit).where(Audit.task_id == self.task.id, Audit.audit_type == "KEYWORD").order_by(Audit.created_at.desc()))
            if row is not None:
                row.result = kw
                flag_modified(row, "result")
        return rep

    def s_feasibility(self):
        if self.task.task_type == "BUILD_CAMPAIGN":
            self._apply_budget_decision()
        f = self.task.fields or {}
        fm = self._measure_final_keywords()
        final_rows = self._final_keyword_rows()
        self._needs_recommendation = False
        if self.task.task_type == "BUILD_CAMPAIGN":
            monthly, target, camp_ids = float(f.get("monthly_budget") or 0), float(f.get("weekly_target") or 0), None
            if str(f.get("budget_source", "")).startswith("recommended") and not f.get("budget_decision"):
                monthly = 0.0  # an earlier recommendation is recalculated for this draft, never treated as the team's own figure
            self._needs_recommendation = monthly <= 0
        elif self.parent_plan is not None:  # the unpublished campaign's own budget and target
            pf = (self.db.get(Task, self.parent_plan.task_id).fields or {})
            monthly, target, camp_ids = float(pf.get("monthly_budget") or 0), float(pf.get("weekly_target") or 0), None
        else:
            monthly = self.campaign.monthly_budget_micros / 1e6 or self.campaign.daily_budget_micros * 30.4 / 1e6
            target = self.campaign.weekly_conversion_target or 0
            camp_ids = {self.campaign.external_id}
        history = None
        try:
            if self.account:
                history = feasibility.account_history(registry.get("google_ads"), self.account.customer_id, camp_ids)
        except AdapterError:
            history = None
        if self.task.task_type == "BUILD_CAMPAIGN" and history and history.get("clicks", 0) < 200:
            history = None
        a = self.ctx.get("audits") or {}
        analysis = None
        if final_rows is not None:  # after drafting: the recommendation comes from the selected keywords and their measured metrics
            needs = getattr(self, "_needs_recommendation", False)
            analysis = self._budget_analysis(final_rows, 0.0 if needs else monthly, target, history)
            if self.task.task_type == "BUILD_CAMPAIGN" and needs and analysis["recommended_monthly_budget"]:
                self._recommended_now = True
                monthly = float(analysis["recommended_monthly_budget"])
                self._needs_recommendation = False
                self.task.fields = {**(self.task.fields or {}), "monthly_budget": monthly,
                                    "budget_source": "recommended_after_draft" + ("_provisional" if analysis["provisional"] else "")}
                flag_modified(self.task, "fields")
        r = feasibility.run(self.db, self.business, monthly_budget=monthly, weekly_target=target,
                            keyword_rows=final_rows if final_rows is not None else self.ctx.get("keywords", {}).get("keywords", []),
                            audits={"gbp": a.get("gbp"), "website": a.get("website")}, account_history=history,
                            task_id=self.task.id, campaign_id=self.campaign.id if self.campaign else None,
                            source_type=(registry.optional("google_ads").source if registry.optional("google_ads") else "NONE"),
                            # after drafting: the same planning CPC as the keyword-level breakdown, and never a default CPC
                            planning_cpc=((analysis["average_cpc"], analysis["average_cpc_basis"]) if analysis and analysis.get("average_cpc") else None),
                            currency_code=self._money(),
                            allow_default_cpc=analysis is None)
        dec = (self.task.fields or {}).get("budget_decision")
        if dec:
            from datetime import datetime, timezone
            r.decision, r.decision_note = dec["decision"], dec.get("note", "")
            r.decided_by_id, r.decided_at = dec.get("by"), datetime.now(timezone.utc)
            r.accepted_monthly_budget, r.accepted_weekly_target = monthly, target
        if (self.task.task_type == "BUILD_CAMPAIGN" and getattr(self, "_needs_recommendation", False) and analysis is not None
                and analysis.get("forecast_status") == "unavailable"):
            # no measured basis and no budget from the team: never substitute a budget computed from assumptions alone
            r.summary = {**(r.summary or {}), "post_draft": analysis, "forecast_status": "unavailable"}
            flag_modified(r, "summary")
            self.ctx["budget"] = analysis
            self.ctx["feasibility"] = feasibility.serialize(r)
            self.db.commit()
            raise Stop("AWAITING_BUDGET_DECISION", "Forecast unavailable — research incomplete: no selected keyword has a measured search "
                       "volume or CPC, so no budget can be recommended. " + " ".join(analysis.get("provider_failures") or [])[:600]
                       + " Enter the client's monthly budget to continue (no forecast is shown), or fix the data providers and run the research again.")
        if self.task.task_type == "BUILD_CAMPAIGN" and getattr(self, "_needs_recommendation", False):
            monthly = float(r.summary.get("monthly_budget") or 0)
            if monthly <= 0:
                raise Stop("FAILED", "A budget could not be recommended: cost per lead could not be estimated from the available evidence")
            self.task.fields = {**(self.task.fields or {}), "monthly_budget": monthly,
                                "budget_source": r.inputs.get("budget_source", "recommended")}
            flag_modified(self.task, "fields")
        if analysis is not None:
            if analysis["recommended_monthly_budget"]:
                r.summary = {**(r.summary or {}), "recommended_monthly_budget": analysis["recommended_monthly_budget"]}
            r.summary = {**(r.summary or {}), "post_draft": analysis, "forecast_status": analysis.get("forecast_status")}
            if self.task.task_type == "BUILD_CAMPAIGN" and not analysis["recommended_monthly_budget"] and \
                    str((self.task.fields or {}).get("budget_source", "")).startswith("recommended"):
                # no measured basis: the engine's figure (default assumptions) is used, and said to be provisional
                analysis["provisional"] = True
                analysis["provisional_reasons"] = [*analysis["provisional_reasons"],
                                                   f"The budget falls back to the planning assumptions ({r.inputs.get('basis')}); it is not based on measured CPCs."]
                self.task.fields = {**(self.task.fields or {}), "budget_source": "recommended_after_draft_provisional"}
                flag_modified(self.task, "fields")
            flag_modified(r, "summary")
            self.ctx["budget"] = analysis
        self.ctx["feasibility"] = feasibility.serialize(r)
        s = r.summary
        research_events.emit("metric_computed", f"Feasibility {r.status}: about {s.get('expected_weekly_conversions')} leads/week (estimate)",
                             metric="feasibility", status=r.status, estimate=True, weekly_target=target, monthly_budget=monthly,
                             **{k: s.get(k) for k in ("daily_budget", "expected_weekly_conversions", "realistic_weekly_range", "allowed_cost_per_lead",
                                                      "expected_cost_per_lead", "recommended_monthly_budget")})
        thin = ""
        if self.task.task_type == "ADD_AD_GROUP" and (self.campaign or self.parent_plan):
            groups = (len((self.parent_plan.draft or {}).get("ad_groups", [])) if self.parent_plan is not None else
                      len(list(self.db.scalars(select(AdGroup).where(AdGroup.campaign_id == self.campaign.id))))) + 1
            per = monthly / groups
            if per < 300:
                thin = f" Warning: {_cs()}{per:,.0f}/month per ad group after adding — the campaign budget may be too thin."
            self.ctx["feasibility"]["budget_thin_warning"] = thin.strip()
        basis = ""
        if analysis is not None:
            cov = analysis["coverage"]
            basis = (f"Based on the {cov['selected']} keywords in the draft ({cov['measured_volume']} with measured volume, {cov['measured_cpc']} with "
                     f"measured CPC); confidence {analysis['confidence']}{', PROVISIONAL' if analysis['provisional'] else ''}. ")
            if fm and (fm.get("requested") or fm.get("added_from_draft")):
                basis += (f"Targeted measurement after drafting: {fm['measured_after']} of {fm['draft_keywords']} draft keyword(s) now have measured "
                          f"volume in {', '.join((fm.get('location') or [])[:2]) or 'the measurement area'} ({fm['measurement_scope']})"
                          + (f"; {fm['not_returned']} not returned by Google (missing, not zero)" if fm.get("not_returned") else "")
                          + (f"; Keyword Planner failed: {fm['error']}" if fm.get("error") else "") + ". ")
        if r.status == "INSUFFICIENT_DATA":
            msg = basis + f"{s.get('explanation')} Budget {_cs()}{monthly:,.0f}/month as entered by the team; no leads forecast." + thin
        else:
            msg = basis + (f"{r.status}: expected {s['expected_weekly_conversions']} leads/week (range {s['realistic_weekly_range']}) "
                           f"vs target {target}; allowed CPL {_cs()}{s['allowed_cost_per_lead']}; recommended budget "
                           f"{_cs()}{s.get('recommended_monthly_budget') or monthly:,.0f}/month. ESTIMATE (CPC basis: {r.inputs.get('basis')})." + thin)
        if self.task.task_type == "BUILD_CAMPAIGN" and r.status == "UNREALISTIC" and not dec and getattr(self, "_recommended_now", False):
            # The app's own post-draft recommendation is limited by the drafted keywords' traffic: the shortfall is stated with the
            # recommendation, and the team accepts it (approval) or changes it (plan editor) before publishing.
            msg += " The weekly goal is above what the selected keywords' traffic supports at this budget; see the budget recommendation."
            if self.ctx.get("budget") is not None:
                self.ctx["budget"]["notes"] = [*self.ctx["budget"]["notes"], "The weekly goal is not reachable with the selected keywords' "
                                               "expected traffic: add keywords or areas, or lower the goal."]
        elif self.task.task_type == "BUILD_CAMPAIGN" and r.status == "UNREALISTIC" and not dec:
            # The team's budget is kept: the plan is built within it, and the higher budget is an OPTIONAL scenario in the final review.
            # Nothing waits for a decision and no budget is raised by the AI; only an authorized person can change it (plan editor).
            msg += (f" The team's {_cs()}{monthly:,.0f}/month budget is kept; the weekly goal is above what it is expected to buy (estimate). "
                    "A higher-budget scenario is shown in the final review as an option.")
            if self.ctx.get("budget") is not None:
                self.ctx["budget"]["notes"] = [*self.ctx["budget"]["notes"], "The weekly goal is above what the team's budget is expected to buy; "
                                               "see 'Within your current budget' and the optional higher-budget scenario."]
        return msg

    def _budget_analysis(self, rows: list[dict], supplied: float, target: float, history: dict | None) -> dict:
        from app.services import budget_analysis, settings_service
        cvr_table = settings_service.get_value("feasibility.cvr_by_business_type", {}, self.db)
        cvr = tuple(cvr_table.get(self.business.business_type) or cvr_table.get("default") or [0.03, 0.06, 0.10])
        cvr_basis = f"planning assumption for '{self.business.business_type or 'default'}' businesses (setting feasibility.cvr_by_business_type)"
        if history and history.get("clicks", 0) >= 200 and history.get("conversions"):
            h = history["conversions"] / history["clicks"]
            cvr, cvr_basis = (h * 0.75, h, h * 1.2), "this account's conversion rate over the last 90 days"
        ctr = tuple(settings_service.get_value("budget.expected_ctr", list(budget_analysis.DEFAULT_CTR), self.db))
        from app.services import currency
        lim, lim_cur = ((self.client.monthly_budget_usd, self.client.budget_currency) if self.client.monthly_budget_usd
                        else (self.business.monthly_budget_usd, self.business.budget_currency))
        limit = currency.amount_in(lim, lim_cur, self._money()) if lim else None  # the client's cap, in this budget's currency
        target_cpl = (float(limit) / (target * budget_analysis.WEEKS_PER_MONTH)) if (limit and target) else None
        plan = self.ctx["plan"]
        loc = ""
        try:
            from app.services import campaign_settings
            loc = (campaign_settings.resolve(self.business, self.task.fields or {}).get("location") or {}).get("label") or ""
        except Exception:  # noqa: BLE001 - the label is informational
            loc = ""
        return budget_analysis.analyse(draft=plan.draft, table=self._kw_table(), cvr_range=cvr,
                                       cvr_basis=cvr_basis, weekly_target=target, budget_limit=float(limit) if limit else None,
                                       supplied_budget=supplied or None, target_cpl=round(target_cpl, 2) if target_cpl else None,
                                       history=history, ctr_range=ctr, targeting=loc, excluded=_structure_exclusions(plan.draft),
                                       provider_failures=_provider_failures(self.ctx.get("keywords") or {}))

    def s_intelligence(self):
        """Bring the persistent ten-module record up to date from what this task just learned (stale modules only; valid ones are reused)
        and attach the readiness decision to the approval. Never stops the task: an unavailable record is reported, not hidden."""
        from app.services import intelligence_service
        try:
            with self.db.begin_nested():
                out = intelligence_service.refresh(self.db, self.business, self.client, self.task.created_by_id)
                rep = intelligence_service.report(self.db, self.business, self.client)
        except Exception as exc:  # noqa: BLE001
            self.ctx["intelligence"] = {"available": False, "error": f"{type(exc).__name__}"}
            return f"Intelligence record not updated ({type(exc).__name__})"
        self.ctx["intelligence"] = {"available": True, "decision": rep["decision"], "label": rep["decision_label"], "reason": rep["decision_reason"],
                                    "stale_modules": rep["stale_modules"], "account_linked": rep["account_linked"]}
        research_events.emit("metric_computed", f"Readiness: {rep['decision_label']}", metric="intelligence", decision=rep["decision"],
                             label=rep["decision_label"], ran=len(out["ran"]), reused=len(out["reused"]), stale_modules=rep["stale_modules"][:10])
        return f"{rep['decision_label']} (ran {len(out['ran'])}, reused {len(out['reused'])} module(s))"

    def _measurement_ctx(self) -> dict:
        """The measurement facts a draft depends on: whether conversion-based bidding has anything to optimise toward, and the open issues."""
        r = self.ctx.get("measurement") or measurement.current(self.db, self.business)
        ok, why = measurement.supports_conversion_bidding(r.facts if r else None)
        return {"conversion_bidding_supported": ok, "reason": why,
                "values_configured": ((r.facts or {}).get("values_configured") if r else None),
                "issues": [f"{f['inspected']}: {f['actual']}" for f in (r.findings if r else []) if f["result"] == "issue"][:8]}

    def s_draft(self):
        """Draft, and record this drafting attempt on the task: each provider call with its model and outcome or exact error."""
        attempt = getattr(self, "_attempt_no", None) or (1 + len((self.task.fields or {}).get("draft_attempts") or []))
        self._attempt_no = attempt
        before = set(self.db.scalars(select(AIRun.id).where(AIRun.task_id == self.task.id)))
        self._record_attempt(attempt, status="running", started_at=clock.now().isoformat(), error="")
        self.db.commit()  # visible while the providers are working
        status, error, limit_hit = "failed", "", None
        self.db.info["commit_draft_stages"] = True  # each validated drafting stage is committed: a checkpoint a retry reuses
        try:
            summary = self._draft()
            status = "succeeded"
            return summary
        except Exception as exc:
            error = f"{getattr(exc, 'message', str(exc))[:1200]}"
            cause, hops = exc, 0
            while cause is not None and hops < 6:  # the plan limit may sit under a wrapper such as "The Main AI did not produce a valid draft"
                if getattr(cause, "code", "") == "limit_reached":  # structured, so the UI never has to match message text
                    limit_hit = {k: v for k, v in (getattr(cause, "details", None) or {}).items() if k in ("metric", "limit", "resets_at")}
                    break
                cause, hops = cause.__cause__ or cause.__context__, hops + 1
            raise
        finally:
            try:
                self.db.flush()
                runs = sorted((r for r in self.db.scalars(select(AIRun).where(AIRun.task_id == self.task.id, AIRun.purpose.in_(DRAFT_PURPOSES)))
                               if r.id not in before), key=lambda r: (r.created_at, r.attempt))
                calls = [{"provider": r.provider, "role": r.role, "model": r.model, "attempt": r.attempt, "ok": bool(r.validation_ok),
                          "purpose": r.purpose, "stage": r.stage, "error": (r.error or "")[:500], "error_kind": r.error_kind,
                          "finish_reason": r.finish_reason, "provider_status": r.provider_status, "prompt_estimate": r.prompt_estimate,
                          "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "total_tokens": (r.tokens_in or 0) + (r.tokens_out or 0),
                          "latency_ms": r.latency_ms}
                         for r in runs]
                plan = self.ctx.get("plan")
                self._record_attempt(attempt, status=status, error=error, finished_at=clock.now().isoformat(), calls=calls,
                                     plan_id=plan.id if plan and status == "succeeded" else None, limit=limit_hit)
            except Exception:  # noqa: BLE001 - bookkeeping must never mask the drafting error itself
                import logging
                logging.getLogger(__name__).exception("draft attempt not recorded")

    def _draft(self):
        mctx = self._measurement_ctx()
        tt = self.task.task_type
        kw = self.ctx.get("keywords", {}).get("keywords", [])
        from app.services import serp_research
        serp_ev = serp_research.search_evidence_for_ai(  # the AI copy is compact; the full summary stays for the UI / audit trail
            serp_research.evidence_summary(((self.ctx.get("keywords") or {}).get("discovery") or {}).get("serp")))
        ev = {"search_evidence": serp_ev} if serp_ev else {}  # absent = no Google search was performed; the prompt says so
        web = ((self.ctx.get("audits") or {}).get("website") or {})
        known = [p.get("url") for p in (web.get("pages") or []) if isinstance(p, dict) and p.get("url")]
        if self.business and self.business.website_url:
            known.insert(0, self.business.website_url)
        ev["known_pages"] = list(dict.fromkeys(known))[:60]  # landing pages must be real pages of the site, never invented paths
        cv = (((self.ctx.get("audits") or {}).get("competitor") or {}).get("verification") or {})
        if cv.get("records"):  # each competitor with its verification status: the AI must not call an unverified one verified
            from app.services import competitor_verify
            ev["competitor_evidence"] = serp_research.competitor_evidence_for_ai(cv, competitor_verify.REJECTED + ("Rejected",))
        if self.ctx.get("revision"):
            ev["revision"] = self.ctx["revision"]
        if tt == "BUILD_CAMPAIGN":
            plan = planner.draft(self.db, self.task, self.business, scope="CAMPAIGN", services=self._services_for_task(),
                                 keyword_table=kw, feasibility=self.ctx.get("feasibility"), measurement_ctx=mctx, extra=ev or None)
        elif tt == "ADD_AD_GROUP":
            plan = planner.draft(self.db, self.task, self.business, scope="AD_GROUP", services=self._services_for_task(),
                                 keyword_table=kw, feasibility=self.ctx.get("feasibility"), measurement_ctx=mctx,
                                 extra={"existing_ad_groups": self._existing_keywords(), **ev})
        else:  # ADD_AD / EDIT_AD
            current = {"headlines": self.ad.headlines, "descriptions": self.ad.descriptions} if (self.ad and tt == "EDIT_AD") else None
            plan = planner.draft(self.db, self.task, self.business, scope="AD", services=self._services_for_task(), keyword_table=kw,
                                 feasibility=None, measurement_ctx=mctx,
                                 extra={"current_ad": current, "change_request": (self.task.fields or {}).get("change_request", "")})
        self.task.plan_id = plan.id
        self.ctx["plan"] = plan
        try:  # the research this exact version was built from, from persisted records (shown as the plan's appendix)
            from app.services import research_appendix
            plan.evidence = research_appendix.build(self.db, self.task, self.ctx, plan.draft)
        except Exception as exc:  # noqa: BLE001 - never blocks the draft; the appendix then says it could not be captured
            plan.evidence = {"version": 0, "error": f"Evidence could not be captured: {type(exc).__name__}"}
        research_events.emit("plan_stored", "Draft campaign structure stored", plan_id=plan.id, scope=plan.scope, **plan_structure(plan.draft, plan.scope))
        return f"Draft created by {registry.get('ai').name} (prompt v{self._prompt_version(plan)})"

    def _prompt_version(self, plan):
        from app.models import AIRun
        run = self.db.get(AIRun, plan.draft_ai_run_id)
        return f"{run.prompt_template_id}@{run.prompt_version}, model {run.model}" if run else "?"

    def s_human(self):
        if not self.task.human_plan.strip():
            return "No human plan provided"
        res = planner.compare_human_plan(self.db, self.ctx["plan"], self.task.human_plan,
                                         float((self.task.fields or {}).get("monthly_budget") or 0) or None)
        if res.get("human_budget") and self.task.task_type == "BUILD_CAMPAIGN":
            self.task.fields = {**self.task.fields, "monthly_budget": res["human_budget"]}
        return (f"{len(res['agreed'])} agreed, {len(res['ai_only'])} AI-only, {len(res['human_only'])} human-only, "
                f"{len(res['disagreements'])} disagreement(s); human decisions applied by default")

    def build_payload(self) -> tuple[dict, str, str, dict, dict]:
        """Returns (payload, approval_type, title, current_state, proposed_state)."""
        tt, f = self.task.task_type, self.task.fields or {}
        plan: CampaignPlan | None = self.ctx.get("plan")
        if tt == "BUILD_CAMPAIGN":
            p = planner.build_campaign_payload(self.db, self.task, self.business, self.account, plan.draft)
            return p, "CREATE", f"Build campaign: {p['summary']['campaign_name']}", {"campaign": "does not exist"}, p["summary"]
        if tt == "ADD_AD_GROUP" and (self.parent_plan is not None or plan.scope == "CAMPAIGN"):
            # expanding an unpublished campaign: the new ad group becomes a new VERSION of that campaign plan (no second campaign)
            if plan.scope == "AD_GROUP":
                plan = self._merge_into_parent(plan)
                self.ctx["plan"] = plan
            owner = self.db.get(Task, plan.task_id)
            p = planner.build_campaign_payload(self.db, owner, self.business, self.account, plan.draft)
            added = (self.ctx.get("added_ad_group") or plan.change_summary)
            return (p, "CREATE", f"Build campaign: {p['summary']['campaign_name']} (v{plan.version}, {added})",
                    {"ad_groups": list(self._existing_keywords())}, p["summary"])
        if tt == "ADD_AD_GROUP":
            p = planner.build_ad_group_payload(self.account, self.campaign, plan.draft)
            return p, "CREATE", f"Add ad group '{plan.draft['name']}' to {self.campaign.name}", {"ad_groups": list(self._existing_keywords())}, p["summary"]
        if tt == "ADD_AD":
            lp = f.get("landing_page") or self.ad_group.landing_page_url or self.business.website_url
            p = planner.build_ad_payload(self.account, self.ad_group, plan.draft, lp)
            return p, "CREATE", f"Add ad to {self.ad_group.name}", {}, p["summary"]
        if tt == "EDIT_AD":
            p = planner.build_ad_payload(self.account, self.ad_group, plan.draft, self.ad.final_url or self.business.website_url,
                                         kind="EDIT_AD", replaces=self.ad)
            return (p, "UPDATE", f"Edit ad in {self.ad_group.name} (new ad created paused, old ad paused on enable)",
                    {"headlines": self.ad.headlines, "descriptions": self.ad.descriptions},
                    {"headlines": plan.draft["headlines"], "descriptions": plan.draft["descriptions"]})
        if tt == "ADD_KEYWORDS":
            rows = [r for r in self.ctx["keywords"]["keywords"] if r["selected"] and r["label"] == "SERVICE"][:10]
            existing = {k for v in self._existing_keywords().values() for k in v}
            kws = [{"text": r["keyword"], "match_type": mt} for r in rows if r["keyword"] not in existing for mt in ("EXACT", "PHRASE")]
            p = {"kind": "ADD_KEYWORDS", "customer_id": self.account.customer_id,
                 "operations": planner._kw_ops(self.ad_group.external_resource_name, kws, []),
                 "summary": {"ad_group": self.ad_group.name, "keywords": len(kws), "status_on_create": "PAUSED"}, "internal": {}}
            return p, "CREATE", f"Add {len(kws)} keywords to {self.ad_group.name}", {"keywords": len(existing)}, p["summary"]
        if tt == "PAUSE_AD":
            p = {"kind": "PAUSE_AD", "customer_id": self.account.customer_id,
                 "operations": [{"resource": "ad_group_ad", "op": "update", "resource_name": self.ad.external_resource_name,
                                 "fields": {"status": "PAUSED"}}],
                 "summary": {"ad": self.ad.external_resource_name, "reason": f.get("reason", "")}, "internal": {}}
            return p, "PAUSE", f"Pause ad in {self.ad_group.name}", {"status": self.ad.status}, {"status": "PAUSED"}
        if tt == "CHANGE_BUDGET":
            new_m = float(f["monthly_budget"])
            camp = registry.get("google_ads").get_resource(self.account.customer_id, self.campaign.external_resource_name)
            p = {"kind": "CHANGE_BUDGET", "customer_id": self.account.customer_id,
                 "operations": [{"resource": "campaign_budget", "op": "update", "resource_name": camp["campaign_budget"],
                                 "fields": {"amount_micros": daily_budget_micros(new_m, self.account.currency_code)}}],
                 "summary": {"campaign": self.campaign.name, "currency": (self.account.currency_code or "USD").upper(), "new_monthly": new_m,
                             "new_daily": round(new_m / 30.4, 2)},
                 "internal": {"monthly_budget": new_m}, "target": {"campaign_id": self.campaign.id}}
            cur = self.campaign.monthly_budget_micros / 1e6
            return (p, "BUDGET", f"Change budget of {self.campaign.name}: {_cs()}{cur:,.0f} → {_cs()}{new_m:,.0f}/month",
                    {"monthly_budget": cur, "daily_budget": self.campaign.daily_budget_micros / 1e6},
                    {"monthly_budget": new_m, "daily_budget": round(new_m / 30.4, 2)})
        if tt == "CHANGE_TARGET":
            p = {"kind": "CHANGE_TARGET", "customer_id": self.account.customer_id, "operations": [],
                 "summary": {"campaign": self.campaign.name, "new_weekly_target": float(f["weekly_target"]),
                             "note": "Internal setting — no Google Ads change"},
                 "internal": {"weekly_conversion_target": float(f["weekly_target"])}, "target": {"campaign_id": self.campaign.id}}
            return (p, "INTERNAL", f"Change weekly target of {self.campaign.name}", {"weekly_target": self.campaign.weekly_conversion_target},
                    {"weekly_target": float(f["weekly_target"])})
        if tt == "CHANGE_LOCATIONS":
            ops = planner.location_ops(self.campaign.external_resource_name, self.business, f)
            p = {"kind": "CHANGE_LOCATIONS", "customer_id": self.account.customer_id, "operations": ops,
                 "summary": {"campaign": self.campaign.name, "add": f.get("zip_codes") or f"{f.get('radius_miles')} mile radius",
                             "existing_targets_to_remove_manually": self.campaign.locations},
                 "internal": {}}
            return (p, "UPDATE", f"Change locations of {self.campaign.name}", {"locations": self.campaign.locations},
                    {"add": p["summary"]["add"]})
        raise ValidationFailed(f"No payload builder for {tt}")

    def s_validate(self):
        attempts = 0
        budget_ctx = None
        if self.task.task_type == "CHANGE_BUDGET":
            budget_ctx = {"current_monthly": self.campaign.monthly_budget_micros / 1e6,
                          "new_monthly": float(self.task.fields["monthly_budget"])}
        policy_rounds = 0
        plan = self.ctx.get("plan")
        if plan is not None:  # deterministic repairs first: unsupported claims scrubbed, Google's field limits fixed in code
            d, repaired = draft_repairs.repair(plan.draft, plan.scope, self.business.verified_claims or [])
            if repaired:
                plan.draft = d
                plan.change_summary = ((plan.change_summary + "; ") if plan.change_summary else "") + "; ".join(repaired)
                flag_modified(plan, "draft")
                self.db.flush()
        while True:
            payload, atype, title, cur, prop = self.build_payload()
            v = validation.validate(self.db, payload, self.business, existing_keywords=self._existing_keywords(),
                                    task_id=self.task.id, budget_context=budget_ctx)
            v.ai_fix_attempts = attempts
            fixable = [e for e in v.errors if e["fixable"]]
            plan = self.ctx.get("plan")
            if not v.passed and plan and policy_rounds < 2 and any(e["code"] == "GOOGLE_POLICY" for e in v.errors):
                # Google rejected specific keywords for a policy (validate-only): remove those keywords, keep the policy details, revalidate
                d, removed, kept = draft_repairs.policy_repair(plan.draft, plan.scope, v.errors)
                policy_rounds += 1
                plan.competition = {**(plan.competition or {}), "policy_repairs": [*((plan.competition or {}).get("policy_repairs") or []),
                                                                                    {"round": policy_rounds, "removed": removed, "kept_blockers": kept,
                                                                                     "at": clock.now().isoformat()}]}
                flag_modified(plan, "competition")
                if removed:
                    plan.draft = d
                    plan.change_summary = ((plan.change_summary + "; ") if plan.change_summary else "") + "; ".join(
                        f"Removed “{r['keyword']}” ({', '.join(r['match_types_removed'])}) from {r['ad_group']}: Google Ads policy "
                        f"“{(r.get('policy') or {}).get('external_policy_name') or 'policy'}”" for r in removed)
                    flag_modified(plan, "draft")
                    self.db.flush()
                    continue
            if not v.passed and plan and any(e["code"] == "AD_LENGTH" for e in v.errors) and attempts < 3:
                # Google's field limits are fixed in code first (display paths, text lengths, counts), never by asking the team
                d, tech = draft_repairs.technical_fixes(plan.draft, plan.scope)
                if tech:
                    plan.draft = d
                    plan.change_summary = ((plan.change_summary or "") + "; " if plan.change_summary else "") + "; ".join(tech)
                    flag_modified(plan, "draft")
                    self.db.flush()
                    attempts += 1
                    continue
            if v.passed or attempts >= 2 or not plan or len(fixable) != len(v.errors):
                break
            attempts += 1
            self._ai_fix(plan, fixable)
        self.ctx.update(payload=payload, approval_type=atype, title=title, current=cur, proposed=prop, validation=v)
        return ("Passed" if v.passed else f"Failed with {len(v.errors)} error(s)") + \
               (f" after {attempts} AI fix attempt(s)" if attempts else "") + f"; {len(v.warnings)} warning(s)"

    def _ai_fix(self, plan: CampaignPlan, errors: list[dict]):
        d = plan.draft
        if plan.scope == "CAMPAIGN":
            ads = [a for g in d["ad_groups"] for a in g.get("ads", [])]
        elif plan.scope == "AD_GROUP":
            ads = d.get("ads", [])
        else:
            ads = [d]
        pick = validation.ads_with_errors(ads, errors)  # only the ads the errors are about are sent; the others are never touched
        parsed, _ = ai_service.generate(self.db, "FIX_ADS", {"ads": [ads[i] for i in pick], "errors": errors,
                                                              "verified_claims": self.business.verified_claims}, task_id=self.task.id,
                                        check=lambda r: [] if len(r.ads) == len(pick) else [f"return exactly {len(pick)} ads, in the same order"])
        fixed_at = {i: a.model_dump() for i, a in zip(pick, parsed.ads)}
        fixed = [fixed_at.get(i, a) for i, a in enumerate(ads)]
        it = iter(fixed)
        if plan.scope == "CAMPAIGN":
            groups = []
            for g in d["ad_groups"]:
                groups.append({**g, "ads": [next(it) for _ in g.get("ads", [])]})
            plan.draft = {**d, "ad_groups": groups}
        elif plan.scope == "AD_GROUP":
            plan.draft = {**d, "ads": fixed}
        else:
            plan.draft = {**d, **fixed[0]}
        plan.version += 1
        self.db.flush()

    def s_approval(self):
        v = self.ctx["validation"]
        plan = self.ctx.get("plan")
        f = self.ctx.get("feasibility") or {}
        mctx = self._measurement_ctx()
        from app.models import FixTrackerItem
        open_fixes = [x.issue for x in self.db.scalars(select(FixTrackerItem).where(
            FixTrackerItem.business_id == self.business.id, FixTrackerItem.status != "RESOLVED"))]
        requires_super = any(w["code"] == "BUDGET_THRESHOLD" for w in v.warnings)
        risks = [w["message"] for w in v.warnings]
        intel_ctx = self.ctx.get("intelligence") or {}
        if intel_ctx.get("available") and intel_ctx.get("decision") not in ("ready", None):
            risks.append(f"Readiness: {intel_ctx['label']}. {intel_ctx['reason'][:300]}")
        expected = ""
        if f.get("summary"):
            s = f["summary"]
            expected = (f"ESTIMATE: {s.get('expected_weekly_conversions')} leads/week (range {s.get('realistic_weekly_range')}) "
                        f"at ~{_cs()}{s.get('daily_budget')}/day. Not a guarantee.")
        explanation = ""
        try:
            ex, _ = ai_service.generate(self.db, "EXPLAIN", {"headline": self.ctx["title"],
                                                             "facts": {**self.ctx["payload"].get("summary", {}),
                                                                       "measurement_issues": mctx["issues"], "conversion_bidding": mctx["reason"],
                                                                       "feasibility": f.get("status")}}, task_id=self.task.id)
            explanation = ex.summary + (" — " + " | ".join(ex.highlights) if ex.highlights else "")
        except ai_service.AIOutputInvalid:
            explanation = "(AI explanation unavailable)"
        a = approvals.create(
            self.db, client_id=self.client.id, approval_type=self.ctx["approval_type"], title=self.ctx["title"],
            payload=self.ctx["payload"], requested_by=self.actor, business_id=self.business.id,
            account_id=self.account.id if self.account else None, task_id=self.task.id, current_state=self.ctx["current"],
            proposed_state=self.ctx["proposed"], reason=self.task.note or f"Requested via task {self.task.task_type}",
            expected_effect=expected, risks=risks, validation=v, ai_explanation=explanation,
            context={"measurement": measurement.serialize_for(self.db, self.business), "feasibility": f, "open_client_fixes": open_fixes[:20],
                     "budget_recommendation": self.ctx.get("budget"),
                     "research_summary": {k: (self.ctx.get("audits") or {}).get(k, {}).get("source") for k in ("website", "gbp", "competitor")},
                     "audit_ids": (self.ctx.get("audits") or {}).get("audit_ids"),
                     "keyword_summary": {"clusters": {k: len(v_) for k, v_ in (self.ctx.get("keywords") or {}).get("clusters", {}).items()},
                                         "overlaps": (self.ctx.get("keywords") or {}).get("overlaps", [])[:10]},
                     "draft": plan.draft if plan else None,
                     "policy_repairs": ((plan.competition or {}).get("policy_repairs") or []) if plan else [],
                     "human_comparison": plan.human_comparison if plan else None, "plan_id": plan.id if plan else None,
                     "requires_super_admin": requires_super, "intelligence": self.ctx.get("intelligence"),
                     "data_source": (registry.optional("google_ads").source if registry.optional("google_ads") else "NONE")})
        self.task.approval_id = a.id
        if self.parent_plan is not None and plan is not None and plan.scope == "CAMPAIGN":
            self._supersede_parent(a)
        if plan:
            plan.status = "SUBMITTED"
        if a.status == "VALIDATION_FAILED":
            raise Stop("VALIDATION_FAILED", validation.blocker_message(v.errors, a.id))
        return f"Approval {a.id} created (hash {a.payload_hash[:12]}…)"

    def _merge_into_parent(self, group_plan: CampaignPlan) -> CampaignPlan:
        parent = self.parent_plan
        d = copy.deepcopy(parent.draft)
        g = dict(group_plan.draft)
        if any(normalize_term(x["name"]) == normalize_term(g["name"]) for x in d.get("ad_groups", [])):
            g["name"] = f"{g['name']} ({len(d['ad_groups']) + 1})"
        d["ad_groups"] = [*d.get("ad_groups", []), g]
        from app.services import budget_analysis
        alloc = budget_analysis.allocate(d, self._kw_table())
        d["budget_allocation"] = [{"ad_group": a["ad_group"], "percent": a["percent"]} for a in alloc]
        d["budget_allocation_basis"] = {a["ad_group"]: a["basis"] for a in alloc}
        top = max([v.version for v in self.db.scalars(select(CampaignPlan).where(CampaignPlan.task_id == parent.task_id,
                                                                                 CampaignPlan.scope == "CAMPAIGN"))] + [parent.version])
        self.ctx["added_ad_group"] = f"added ad group “{g['name']}”"
        merged = CampaignPlan(task_id=parent.task_id, client_id=parent.client_id, business_id=parent.business_id, scope="CAMPAIGN",
                              version=top + 1, draft=d, original=parent.original or parent.draft, competition=parent.competition,
                              human_comparison=group_plan.human_comparison,
                              playbook_rule_ids=parent.playbook_rule_ids, draft_ai_run_id=group_plan.draft_ai_run_id,
                              parent_plan_id=parent.id, status="EXPANDED",
                              change_summary=f"Added ad group “{g['name']}” (task {self.task.id[:8]}); budget split recalculated",
                              edited_by_id=self.task.created_by_id, source_type=group_plan.source_type,
                              evidence={**(parent.evidence or {}), "added_ad_group": group_plan.evidence or {}})
        self.db.add(merged)
        self.db.flush()
        self.task.fields = {**(self.task.fields or {}), "ad_group_plan_id": group_plan.id, "merged_plan_id": merged.id}
        flag_modified(self.task, "fields")
        return merged

    def _supersede_parent(self, new_approval) -> None:
        """The expanded version replaces the campaign's previous approval (which was never executed)."""
        from app.models import Approval
        owner = self.db.get(Task, self.parent_plan.task_id)
        old = self.db.get(Approval, owner.approval_id) if owner and owner.approval_id else None
        if old is not None and old.id != new_approval.id and old.status not in ("INVALIDATED", "EXECUTED", "EXECUTING"):
            before = old.status
            old.status, old.superseded_by_id = "INVALIDATED", new_approval.id
            new_approval.supersedes_id, new_approval.payload_version = old.id, old.payload_version + 1
            approvals._event(self.db, old, "INVALIDATED", self.actor, "Superseded by an expanded version of the campaign (new ad group)",
                             before={"status": before}, after={"superseded_by": new_approval.id})
        prev = self.db.get(CampaignPlan, owner.plan_id) if owner and owner.plan_id else None
        if prev is not None and prev.id != self.ctx["plan"].id:
            prev.status = "SUPERSEDED"
        if owner is not None:
            owner.plan_id, owner.approval_id = self.ctx["plan"].id, new_approval.id

    def s_account_audit(self):
        row = audits.account_audit(self.db, self.business, self.task.id, self.task.created_by_id)
        return row.summary

    # ---------------------------------------------------------------- flows
    def _money(self) -> str:
        return task_money(self.db, self.task)

    def _kw_table(self) -> list[dict]:
        """The keyword research table with every cost in the budget's currency (research sources report USD or their own account's)."""
        from app.services import currency
        return currency.rows_in((self.ctx.get("keywords") or {}).get("keywords", []), self._money())

    def _check_budget_currency(self):
        """A build never researches, drafts or prepares a budget in the wrong currency: once the client's Google Ads account uses another
        currency, the converted budget must be confirmed first (POST /businesses/{id}/budget-currency resumes this task)."""
        if self.task.task_type not in ("BUILD_CAMPAIGN", "CHANGE_BUDGET") or not self.business:
            return
        from app.services import currency
        money = self._money()
        rv = currency.review(self.db, self.business) if self.task.task_type == "BUILD_CAMPAIGN" else None
        f = self.task.fields or {}
        entered = (f.get("budget_currency") or self.business.budget_currency or currency.DEFAULT).upper()
        if rv is None and (entered == money or not (f.get("monthly_budget") or f.get("max_cpc"))):
            if entered != money:  # no amount to convert: a budget set from here on (typed or recommended) is in the account's currency
                self.task.fields = {**f, "budget_currency": money}
                flag_modified(self.task, "fields")
            return
        have = rv["from"] if rv else entered
        self.task.fields = {**f, "currency_stop": True}
        flag_modified(self.task, "fields")
        raise Stop("AWAITING_BUDGET_DECISION", f"Confirm the budget in {money} first: the linked Google Ads account uses {money}, "
                   f"the budget is in {have}.")

    def run(self):
        tt = self.task.task_type
        flow = FLOWS[tt]
        resume = (self.task.fields or {}).get("resume_from")
        if resume and resume in flow and self.task.plan_id and "draft" in flow and flow.index(resume) > flow.index("draft"):
            # A budget decision after drafting continues from the budget analysis with the same draft (no new AI draft).
            f = dict(self.task.fields or {})
            f.pop("resume_from", None)
            self.task.fields = f
            flag_modified(self.task, "fields")
            self.task.status = "RUNNING"
            self.db.commit()
            try:
                self._rehydrate()
                self.ctx["plan"] = self.db.get(CampaignPlan, self.task.plan_id)
            except RetryUnavailable:
                self.ctx = {}
            else:
                self._execute(flow[flow.index(resume):], label={"start": f"Resumed at “{STEP_NAMES[resume]}” with the team's decision (draft reused)"})
                return
        self.task.status = "RUNNING"
        self.task.steps = []
        self.db.commit()
        self._execute(flow)

    def _execute(self, keys: list[str], *, label: dict | None = None):
        """Run `keys` in order with this task's live events bound to it. A failure is recorded on the task, never raised. Explanation
        text written during the run uses the budget's currency; the setting is restored afterwards (worker threads are reused)."""
        from app.services import currency
        token = currency.display.set(self._money())
        try:
            self._execute_steps(keys, label=label)
        finally:
            currency.display.reset(token)

    def _execute_steps(self, keys: list[str], *, label: dict | None = None):
        tt = self.task.task_type
        label = label or {}
        with research_events.bind(None, client_id=self.task.client_id, business_id=self.task.business_id, run_id=self.task.id):
            research_events.emit("audit_started", label.get("start") or f"{tt.replace('_', ' ').title()} started", task_type=tt,
                                 business=self.business.name if self.business else None, steps=keys)
            try:
                self._check_budget_currency()
                for key in keys:
                    self.step(label.get(key) or STEP_NAMES[key], getattr(self, f"s_{key}"), key)
                self.task.status = "COMPLETED" if tt == "AUDIT_ONLY" else "AWAITING_APPROVAL"
            except Stop as stop:
                self.task.status, self.task.error = stop.status, stop.message
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                self.task = self.db.get(Task, self.task.id)
                self.task.status = "FAILED"
                self.task.error = _error_text(exc)[:1200]
                # the traceback goes to the server log; the task shows the plain reason (found live: a Python traceback in the step list)
                __import__("logging").getLogger(__name__).error("task %s failed: %s", self.task.id, traceback.format_exc()[-4000:])
                self.task.steps = [*self.task.steps, {"name": STOP_STEPS[0], "status": "FAILED", "summary": self.task.error}]
            self.task.current_step = ""
            activity.log(self.db, "task.finished", actor=self.actor, entity="task", entity_id=self.task.id, client_id=self.task.client_id,
                         details={"status": self.task.status, "error": self.task.error})
            self.db.commit()
            research_events.emit("audit_failed" if self.task.status == "FAILED" else "audit_completed",
                                 {"FAILED": "Stopped: " + (self.task.error or "")[:200]}.get(self.task.status, f"Finished: {self.task.status.replace('_', ' ').lower()}"),
                                 level="error" if self.task.status == "FAILED" else "info", status=self.task.status)
        research_events.forget(self.task.id)

    # ---------------------------------------------------------------- draft retry
    def retry_draft(self, attempt: int):
        """Re-run ONLY the AI drafting stage from this task's persisted research, then the usual validation / approval steps.
        Research, keyword, overlap and feasibility steps are not run again. Nothing is created in Google Ads."""
        self._attempt_no = attempt
        self.task.status = "RUNNING"
        self.task.error = ""
        self.db.commit()
        flow = FLOWS[self.task.task_type]
        queued = next((a for a in (self.task.fields or {}).get("draft_attempts") or [] if a.get("attempt") == attempt), {})
        start = queued.get("from") or "draft"
        keys = flow[flow.index(start):] if start in flow else flow[flow.index("draft"):]
        try:
            if start in ("audits", "load", "measurement"):
                pass  # fresh research: nothing is reused
            elif queued.get("kind") == "resume":  # whatever finished before the interruption is reused; the rest runs now
                self.ctx.update(research_for_retry(self.db, self.task)["ctx"])
            else:
                self._rehydrate()
            if "draft" in flow and start in flow and flow.index(start) > flow.index("draft") and self.task.plan_id:
                prev = self.db.get(CampaignPlan, self.task.plan_id)
                if queued.get("kind") == "revision":  # e.g. re-run the budget analysis: a new version of the same draft, a new approval
                    self.ctx["plan"] = self._copy_plan(prev)
                else:
                    self.ctx["plan"] = prev
        except RetryUnavailable as exc:  # the research changed between the click and the run: say so, keep the history
            self._record_attempt(attempt, status="failed", error=exc.message, finished_at=clock.now().isoformat())
            self.task.status, self.task.error = "FAILED", exc.message
            self.db.commit()
            return
        rev = next((a for a in (self.task.fields or {}).get("draft_attempts") or [] if a.get("attempt") == attempt and a.get("kind") == "revision"), None)
        if rev is None:
            if queued.get("kind") == "resume":
                self._execute(keys, label={"start": f"Resumed from “{STEP_NAMES.get(start, start)}” (earlier stages reused)"})
            else:
                self._execute(keys, label={"draft": f"AI draft (retry, attempt {attempt})", "start": f"Draft retry (attempt {attempt}) started"})
            return
        self._revise(attempt, rev, keys)

    def _revise(self, attempt: int, rev: dict, keys: list[str]) -> None:
        """A new version of an existing draft: same stored research, the team's instructions, a new immutable plan version and a new
        approval that supersedes the previous one. If the new draft fails, the previous version and approval stay exactly as they were."""
        from app.models import Approval
        from app.services import approvals
        prev_plan = self.db.get(CampaignPlan, rev["prev_plan_id"])
        prev_appr = self.db.get(Approval, rev["prev_approval_id"]) if rev.get("prev_approval_id") else None
        prev_status = rev.get("prev_task_status") or "AWAITING_APPROVAL"
        self.ctx["revision"] = {"instructions": rev.get("instructions") or "Regenerate: write a fresh alternative draft from the same research.",
                                "previous": {"version": prev_plan.version, **plan_structure(prev_plan.draft, prev_plan.scope)}}
        what = {"audits": "Research refresh", "feasibility": "Budget analysis re-run"}.get(rev.get("from") or "", "Revision" if rev.get("instructions") else "Regenerated draft")
        self._execute(keys, label={"draft": f"AI draft ({what.lower()}, v{prev_plan.version + 1})",
                                   "start": f"{what} started" + ("" if rev.get("from") == "audits" else " from stored research")})
        t = self.task
        new_plan = self.db.get(CampaignPlan, t.plan_id) if t.plan_id and t.plan_id != prev_plan.id else None
        if new_plan is None or t.status == "FAILED":  # keep the previous version usable
            err = t.error
            t.plan_id, t.approval_id, t.status = prev_plan.id, prev_appr.id if prev_appr else t.approval_id, prev_status
            t.error = f"The revision failed and nothing changed; version {prev_plan.version} and its approval are still current. {err}"[:1200]
            self._record_attempt(attempt, status="failed", error=err[:1200], finished_at=clock.now().isoformat())
            self.db.commit()
            return
        top = max([v.version for v in self.db.scalars(select(CampaignPlan).where(CampaignPlan.task_id == t.id, CampaignPlan.scope == new_plan.scope,
                                                                                 CampaignPlan.id != new_plan.id))] + [prev_plan.version])
        new_plan.version = top + 1  # versions are immutable rows; a new one never reuses a number
        new_plan.parent_plan_id = prev_plan.id
        new_plan.change_summary = (f"AI revision: {rev['instructions'][:300]}" if rev.get("instructions") else
                                   "Rebuilt after a research refresh" if rev.get("from") == "audits" else
                                   "Budget analysis re-run on the same draft" if rev.get("from") == "feasibility" else "AI regenerated from the same research")
        new_plan.edited_by_id = rev.get("requested_by")
        prev_plan.status = "SUPERSEDED"
        new_appr = self.db.get(Approval, t.approval_id) if t.approval_id else None
        if new_appr is not None and prev_appr is not None and new_appr.id != prev_appr.id:
            new_appr.payload_version, new_appr.supersedes_id = prev_appr.payload_version + 1, prev_appr.id
            new_appr.context = {**(new_appr.context or {}), "plan_version": new_plan.version}
            if prev_appr.status not in ("INVALIDATED", "EXECUTED", "EXECUTING"):
                before = prev_appr.status
                prev_appr.status = "INVALIDATED"
                approvals._event(self.db, prev_appr, "INVALIDATED", self.actor, f"Superseded by plan version {new_plan.version}",
                                 before={"status": before}, after={"superseded_by": new_appr.id})
            prev_appr.superseded_by_id = new_appr.id
        activity.log(self.db, "plan.revised", actor=self.actor, entity="plan", entity_id=new_plan.id, client_id=t.client_id,
                     details={"version": new_plan.version, "instructions": rev.get("instructions", "")[:500], "previous_plan": prev_plan.id,
                              "previous_approval": prev_appr.id if prev_appr else None, "new_approval": t.approval_id})
        self.db.commit()

    def _copy_plan(self, prev: CampaignPlan) -> CampaignPlan:
        cols = ("task_id", "client_id", "business_id", "scope", "version", "draft", "human_comparison", "playbook_rule_ids",
                "draft_ai_run_id", "source_type", "competition", "original", "evidence")
        new = CampaignPlan(**{c: copy.deepcopy(getattr(prev, c)) for c in cols}, status="DRAFTED", parent_plan_id=prev.id)
        self.db.add(new)
        self.db.flush()
        self.task.plan_id = new.id
        return new

    def _rehydrate(self) -> None:
        """Load this task's stored research into the run context, exactly as the original run produced it."""
        info = research_for_retry(self.db, self.task)
        if info["problems"]:
            raise RetryUnavailable(" ".join(info["problems"]))
        self.ctx.update(info["ctx"])
        try:
            from app.services import intelligence_service
            rep = intelligence_service.report(self.db, self.business, self.client)
            self.ctx["intelligence"] = {"available": True, "decision": rep["decision"], "label": rep["decision_label"],
                                        "reason": rep["decision_reason"], "stale_modules": rep["stale_modules"],
                                        "account_linked": rep["account_linked"]}
        except Exception as exc:  # noqa: BLE001 - same rule as the intelligence step: report, never hide, never stop
            self.ctx["intelligence"] = {"available": False, "error": type(exc).__name__}

    def _record_attempt(self, attempt: int, **changes) -> None:
        f = dict(self.task.fields or {})
        attempts = [dict(a) for a in f.get("draft_attempts") or []]
        cur = next((a for a in attempts if a.get("attempt") == attempt), None)
        if cur is None:
            cur = {"attempt": attempt, "kind": "initial" if attempt == 1 else "rerun"}  # (a retry's entry is created when it is queued)
            attempts.append(cur)
        cur.update(changes)
        f["draft_attempts"] = attempts
        self.task.fields = f
        flag_modified(self.task, "fields")


def plan_structure(d: dict, scope: str) -> dict:
    """The shape of a stored draft (names and counts only), for the build workspace."""
    d = d or {}
    if scope == "CAMPAIGN":
        groups = d.get("ad_groups") or []
        return {"campaign_name": d.get("campaign_name"), "bidding_strategy": d.get("bidding_strategy"),
                "campaign_negatives": len(d.get("campaign_negatives") or []), "sitelinks": len(d.get("sitelinks") or []),
                "ad_groups": [{"name": g.get("name"), "service": g.get("service"), "keywords": len(g.get("keywords") or []),
                               "negatives": len(g.get("negatives") or []), "ads": len(g.get("ads") or [])} for g in groups][:30]}
    if scope == "AD_GROUP":
        return {"ad_groups": [{"name": d.get("name"), "service": d.get("service"), "keywords": len(d.get("keywords") or []),
                               "negatives": len(d.get("negatives") or []), "ads": len(d.get("ads") or [])}]}
    return {"ads": 1, "headlines": len(d.get("headlines") or []), "descriptions": len(d.get("descriptions") or [])}


def research_for_retry(db: Session, t: Task) -> dict:
    """The research a draft retry reuses: this task's stored audits, keyword research and feasibility estimate. `problems` says, in plain
    words, what is missing or too old to reuse (then the build must be run again instead)."""
    flow = FLOWS.get(t.task_type, [])
    problems: list[str] = []
    ctx: dict = {}
    times = []

    def latest(kind: str) -> Audit | None:
        return db.scalar(select(Audit).where(Audit.task_id == t.id, Audit.audit_type == kind).order_by(Audit.created_at.desc()))
    if "audits" in flow:
        rows = {k: latest(k) for k in ("WEBSITE", "GBP", "COMPETITOR")}
        missing = [k.lower() for k, r in rows.items() if r is None or r.status in ("QUEUED", "RUNNING")]
        if missing:
            problems.append(f"The {', '.join(missing)} research stored for this task is missing or unfinished, so the draft cannot be "
                            "retried from it. Run the build again.")
        else:
            ctx["audits"] = {"website": rows["WEBSITE"].result or {"error": rows["WEBSITE"].error or "no result stored"},
                             "gbp": rows["GBP"].result or {"error": rows["GBP"].error or "no result stored"},
                             "competitor": rows["COMPETITOR"].result or {"error": rows["COMPETITOR"].error or "no result stored"},
                             "audit_ids": {k: r.id for k, r in rows.items()}}
            times += [r.created_at for r in rows.values()]
    if "keywords" in flow:
        kw = latest("KEYWORD")
        if kw is None or not isinstance(kw.result, dict) or not isinstance(kw.result.get("keywords"), list):
            problems.append("The keyword research stored for this task is missing, so the draft cannot be retried from it. Run the build again.")
        else:
            res = dict(kw.result)
            biz = db.get(Business, t.business_id) if t.business_id else None
            try:  # stored research classified by an older classifier gets the current rules (no provider call)
                if biz is not None and audits.reclassify(res, audits.classifier_inputs_for(db, biz, (t.fields or {}).get("services") or None)):
                    kw.result = res
                    flag_modified(kw, "result")
                    research_events.emit("note", f"Stored keyword research re-classified with the current rules ({res['reclassified']['changed']} "
                                         "keyword(s) changed selection); no provider was called", stage="keywords")
            except Exception:  # noqa: BLE001 - reclassification must never block reusing the research
                __import__("logging").getLogger(__name__).exception("re-classifying stored keyword research failed")
            ctx["keywords"] = res
            times.append(kw.created_at)
    if "feasibility" in flow:
        fr = db.scalar(select(FeasibilityResult).where(FeasibilityResult.task_id == t.id).order_by(FeasibilityResult.created_at.desc()))
        after_draft = "draft" in flow and flow.index("feasibility") > flow.index("draft")
        if fr is None and after_draft:
            pass  # the budget is analysed after the draft: nothing to reuse before it
        elif fr is None:
            problems.append("The feasibility estimate stored for this task is missing, so the draft cannot be retried from it. Run the build again.")
        else:
            ctx["feasibility"] = feasibility.serialize(fr)
            times.append(fr.created_at)
    stale = []
    if times:
        age = clock.real_now() - min(times)
        if age > timedelta(days=RESEARCH_MAX_AGE_DAYS):
            stale.append(f"The research behind this task is {age.days} days old (limit {RESEARCH_MAX_AGE_DAYS} days): the website, competitor "
                         "and keyword data must be refreshed. Run the build again.")
    if t.task_type == "BUILD_CAMPAIGN":
        biz = db.get(Business, t.business_id)
        active = {x.name for x in clients_service.active_services(biz)} if biz else set()
        gone = [n for n in (t.fields or {}).get("services") or [] if n not in active]
        if gone:
            stale.append(f"{', '.join(gone)} {'is' if len(gone) == 1 else 'are'} no longer an active service for this client, so the keyword "
                         "research must be refreshed. Run the build again.")
    return {"ctx": ctx, "problems": problems + stale, "stale": bool(stale),
            "researched_at": min(times).isoformat() if times else None}


def _ai_runs_used_up(db: Session, t: Task) -> dict | None:
    """When this task's last drafting attempt stopped on the plan's AI-run allowance AND that allowance is still used up now
    (a plan change or the new period clears it): {metric, limit, resets_at}."""
    attempts = (t.fields or {}).get("draft_attempts") or []
    hit = (attempts[-1].get("limit") if attempts else None) or {}
    if hit.get("metric") != "ai_runs" or not t.workspace_id:
        return None
    from app.services.saas import entitlements, usage
    ent = entitlements.for_workspace(db, t.workspace_id)
    cap = None if ent.unlimited else entitlements.allowance(db, ent, "ai_runs")
    if cap is None or usage.used(db, t.workspace_id, "ai_runs", ent.period_key) < cap:
        return None
    return {"metric": "ai_runs", "limit": cap, "resets_at": usage.period_bounds(ent.period)[1].isoformat()}


def draft_retry_state(db: Session, t: Task) -> dict:
    """Whether the failed AI drafting stage of this task can be retried, and if not, why."""
    if "draft" not in FLOWS.get(t.task_type, []):
        return {"available": False, "reason": ""}
    if t.status == "RETRYING_DRAFT":
        return {"available": False, "running": True, "reason": "A draft retry is starting."}
    if t.status != "FAILED":
        return {"available": False, "reason": ""}
    failed = [x for x in (t.steps or []) if x.get("status") == "FAILED" and x.get("name") not in STOP_STEPS]
    if not failed or not failed[-1]["name"].startswith(STEP_NAMES["draft"]) or t.plan_id:
        where = failed[-1]["name"] if failed else "an earlier stage"
        return {"available": False, "reason": f"Only a failed AI drafting stage can be retried; this task stopped at \u201c{where}\u201d. Run the build again."}
    used_up = _ai_runs_used_up(db, t)
    if used_up:  # a retry would be refused before anything is sent: say why instead of offering it
        return {"available": False, "limit_reached": used_up,
                "reason": f"All {used_up['limit']} AI runs included in your plan are used up for now, so a retry would be refused. Upgrade on the Billing page or wait for the allowance to reset."}
    info = research_for_retry(db, t)
    if info["problems"]:
        return {"available": False, "stale": info["stale"], "reason": " ".join(info["problems"])}
    return {"available": True, "reason": "", "researched_at": info["researched_at"]}


REVISABLE_APPROVALS = ("PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED", "APPROVED")
MAX_INSTRUCTIONS = 2000


def revision_state(db: Session, t: Task, *, fresh: bool = False) -> dict:
    """Whether the current draft can be regenerated or revised with instructions (a new version from the stored research)."""
    from app.models import Approval
    if "draft" not in FLOWS.get(t.task_type, []) or not t.plan_id:
        return {"available": False, "reason": ""}
    if t.status in ACTIVE_STATUSES:
        return {"available": False, "running": True, "reason": "A draft is being prepared."}
    ap = db.get(Approval, t.approval_id) if t.approval_id else None
    if ap is not None and ap.status not in REVISABLE_APPROVALS:
        return {"available": False, "reason": f"The approval is {ap.status.replace('_', ' ').lower()}; an executed or closed version is not revised."}
    info = research_for_retry(db, t)
    if info["problems"] and not fresh:
        return {"available": False, "stale": info["stale"], "reason": " ".join(info["problems"])}
    plan = db.get(CampaignPlan, t.plan_id)
    return {"available": True, "reason": "", "researched_at": info["researched_at"], "current_version": plan.version if plan else None}


def revise_draft(db: Session, actor: User, task_id: str, instructions: str = "", *, from_key: str = "draft",
                 confirm_supersede: bool = False) -> tuple[Task, int]:
    """Queue a new AI version of this task's draft from its stored research (empty instructions = regenerate). One at a time:
    the status change is a single conditional UPDATE. The current version and approval stay valid until the new one exists."""
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    instructions = (instructions or "").strip()
    if len(instructions) > MAX_INSTRUCTIONS:
        raise ValidationFailed(f"Keep the instructions under {MAX_INSTRUCTIONS} characters")
    st = revision_state(db, t, fresh=from_key == "audits")
    if not st["available"]:
        raise (Conflict if st.get("running") else RetryUnavailable)(st["reason"] or "This task has no draft to revise.")
    if from_key not in FLOWS.get(t.task_type, []):
        raise ValidationFailed(f"This task has no “{from_key}” stage")
    from app.models import Approval
    ap = db.get(Approval, t.approval_id) if t.approval_id else None
    if ap is not None and ap.status == "APPROVED" and not confirm_supersede:
        raise Conflict("The current version is approved. A new version supersedes it and needs approval again; confirm to continue.")
    prev_status = t.status
    res = db.execute(update(Task).where(Task.id == t.id, Task.status == prev_status).values(status="RETRYING_DRAFT", error="")
                     .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        db.rollback()
        raise Conflict("A new draft was already started for this task.")
    db.refresh(t)
    attempts = [dict(a) for a in (t.fields or {}).get("draft_attempts") or []]
    attempt = max([a.get("attempt", 0) for a in attempts] + [1]) + 1
    attempts.append({"attempt": attempt, "kind": "revision", "status": "queued", "instructions": instructions, "requested_by": actor.id,
                     "from": from_key,
                     "requested_at": clock.now().isoformat(), "prev_plan_id": t.plan_id, "prev_approval_id": t.approval_id,
                     "prev_task_status": prev_status})
    t.fields = {**(t.fields or {}), "draft_attempts": attempts}
    flag_modified(t, "fields")
    activity.log(db, "task.revise_draft", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id,
                 details={"attempt": attempt, "instructions": instructions[:500]})
    return t, attempt


STALE_AFTER = timedelta(minutes=15)


def _last_activity(db: Session, t: Task):
    from sqlalchemy import func
    from app.models import ResearchEvent
    ev = db.scalar(select(func.max(ResearchEvent.created_at)).where(ResearchEvent.run_id == t.id))
    return max([x for x in (t.updated_at, ev) if x is not None], default=t.created_at)


def resume_state(db: Session, t: Task) -> dict:
    """A run is interrupted when it is marked running but nothing has happened for STALE_AFTER (the worker restarted or died)."""
    if t.status not in ("RUNNING", "QUEUED", "RETRYING_DRAFT"):
        return {"available": False}
    idle = clock.real_now() - _last_activity(db, t)
    if idle < STALE_AFTER:
        return {"available": False, "running": True, "reason": "The run is active."}
    flow = FLOWS.get(t.task_type, [])
    done = {x.get("key") for x in (t.steps or []) if x.get("status") == "DONE"}
    nxt = next((k for k in flow if k not in done), flow[0] if flow else None)
    return {"available": bool(nxt), "from": nxt, "idle_minutes": int(idle.total_seconds() // 60),
            "stages": [STEP_NAMES.get(k, k) for k in flow[flow.index(nxt):]] if nxt else [],
            "reuses": [STEP_NAMES.get(k, k) for k in flow if k in done]}


def resume(db: Session, actor: User, task_id: str) -> tuple[Task, int]:
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    st = resume_state(db, t)
    if not st["available"]:
        raise Conflict(st.get("reason") or "This run is not interrupted.")
    res = db.execute(update(Task).where(Task.id == t.id, Task.status == t.status).values(status="RETRYING_DRAFT", error="")
                     .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        db.rollback()
        raise Conflict("The run was resumed already.")
    db.refresh(t)
    attempts = [dict(a) for a in (t.fields or {}).get("draft_attempts") or []]
    attempt = max([a.get("attempt", 0) for a in attempts] + [1]) + 1
    attempts.append({"attempt": attempt, "kind": "resume", "status": "queued", "from": st["from"], "requested_by": actor.id,
                     "requested_at": clock.now().isoformat()})
    t.fields = {**(t.fields or {}), "draft_attempts": attempts}
    flag_modified(t, "fields")
    activity.log(db, "task.resume", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id, details={"from": st["from"]})
    return t, attempt


def actions(db: Session, t: Task) -> list[dict]:
    """Every re-run that applies to this task now: what runs again, what is reused, and whether an approved version is superseded.
    The frontend shows exactly these; each maps to a real endpoint."""
    from app.models import Approval
    flow = FLOWS.get(t.task_type, [])
    ap = db.get(Approval, t.approval_id) if t.approval_id else None
    approved = bool(ap and ap.status == "APPROVED")
    names = lambda ks: [STEP_NAMES.get(k, k) for k in ks]  # noqa: E731
    out = []
    dr = draft_retry_state(db, t)
    if dr.get("available"):
        i = flow.index("draft")
        out.append({"key": "retry_draft", "label": "Retry failed draft", "stages": names(flow[i:]), "reuses": names(flow[:i]), "supersedes_approved": False})
    rs = resume_state(db, t)
    if rs.get("available"):
        out.append({"key": "resume", "label": "Resume interrupted run", "stages": rs["stages"], "reuses": rs["reuses"], "supersedes_approved": False,
                    "detail": f"No activity for {rs['idle_minutes']} min"})
    rv = revision_state(db, t)
    if rv.get("available"):
        i = flow.index("draft")
        common = {"supersedes_approved": approved, "reuses": names(flow[:i])}
        out.append({"key": "regenerate", "label": "Regenerate AI draft", "stages": names(flow[i:]), **common})
        out.append({"key": "revise", "label": "Revise with instructions", "stages": names(flow[i:]), "needs_instructions": True, **common})
        if "feasibility" in flow:
            j = flow.index("feasibility")
            out.append({"key": "rerun_feasibility", "label": "Re-run budget analysis" if j > flow.index("draft") else "Re-run feasibility analysis", "stages": names(flow[j:]), "reuses": names(flow[:j]),
                        "supersedes_approved": approved})
    rf = revision_state(db, t, fresh=True)
    if rf.get("available") and "audits" in flow:
        j = flow.index("audits")
        out.append({"key": "refresh_research", "label": "Refresh research", "stages": names(flow[j:]), "reuses": [],
                    "supersedes_approved": approved, "detail": "Fetches the website, competitor and keyword research again"})
    if t.task_type == "AUDIT_ONLY" and t.status not in ACTIVE_STATUSES:
        out.append({"key": "rerun_audit", "label": "Re-run audit", "stages": names(flow), "reuses": [], "supersedes_approved": False,
                    "detail": "Runs as a new task; this result is kept"})
    return out


def retry_draft(db: Session, actor: User, task_id: str) -> tuple[Task, int]:
    """Queue a retry of the failed AI drafting stage. One retry at a time: the FAILED -> RETRYING_DRAFT change is a single conditional
    UPDATE, so repeated clicks or concurrent requests start exactly one retry and the others get a conflict."""
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    if t.status in ACTIVE_STATUSES:
        raise Conflict("This task is already running; wait for it to finish before retrying the draft.")
    st = draft_retry_state(db, t)
    if not st["available"]:
        raise RetryUnavailable(st["reason"] or "This task has no failed AI drafting stage to retry.")
    res = db.execute(update(Task).where(Task.id == t.id, Task.status == "FAILED").values(status="RETRYING_DRAFT", error="")
                     .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        db.rollback()
        raise Conflict("A draft retry was already started for this task.")
    db.refresh(t)
    attempts = [dict(a) for a in (t.fields or {}).get("draft_attempts") or []]
    attempt = max([a.get("attempt", 0) for a in attempts] + [1]) + 1
    attempts.append({"attempt": attempt, "kind": "retry", "status": "queued", "requested_by": actor.id, "requested_at": clock.now().isoformat()})
    t.fields = {**(t.fields or {}), "draft_attempts": attempts}
    flag_modified(t, "fields")
    activity.log(db, "task.retry_draft", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id, details={"attempt": attempt})
    return t, attempt


def run_retry_draft(task_id: str) -> str:
    """Worker entry point. Claims the queued retry (RETRYING_DRAFT -> RUNNING) so a duplicate dispatch does nothing."""
    db = SessionLocal()
    try:
        res = db.execute(update(Task).where(Task.id == task_id, Task.status == "RETRYING_DRAFT").values(status="RUNNING")
                         .execution_options(synchronize_session=False))
        db.commit()
        if res.rowcount != 1:
            return "skipped"
        task = db.get(Task, task_id)
        queued = [a for a in (task.fields or {}).get("draft_attempts") or [] if a.get("status") == "queued"]
        attempt = queued[-1]["attempt"] if queued else 1 + len((task.fields or {}).get("draft_attempts") or [])
        with tenancy.scope(task.workspace_id):
            Runner(db, task).retry_draft(attempt)
        return task.status
    finally:
        db.close()


PLAN_TYPES = ("BUILD_CAMPAIGN", "ADD_AD_GROUP", "ADD_AD", "EDIT_AD")


def account_binding(db: Session, t: Task) -> dict:
    """What the task deploys to now, what its approval is bound to, and whether a rebind is needed (for the task page)."""
    from app.models import Approval
    biz = db.get(Business, t.business_id) if t.business_id else None
    if biz is None:
        return {"status": "none", "message": "No business on this task.", "rebind_available": False}
    b = accounts_service.deployment_binding(db, biz)
    ap = db.get(Approval, t.approval_id) if t.approval_id else None
    bound = db.get(GoogleAdsAccount, ap.google_ads_account_id) if ap and ap.google_ads_account_id else None
    acct = b["account"]
    needs = bool(ap and acct is not None and (bound is None or bound.id != acct.id) and t.plan_id and t.task_type in PLAN_TYPES
                 and ap.status in ("PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED", "APPROVED", "INVALIDATED"))
    return {"status": b["status"], "message": b["message"], "customer_id": acct.customer_id if acct else None,
            "customer_display": accounts_service.fmt_cid(acct.customer_id) if acct else None, "candidates": b["candidates"],
            "stale_selection": b["stale_selection"], "approval_customer_id": bound.customer_id if bound else None,
            "approval_status": ap.status if ap else None, "rebind_available": needs,
            # several accounts are linked and none is chosen: the user picks one (bind_account with account_id); nothing is guessed
            "choice_needed": bool(b["status"] == "ambiguous" and ap and t.plan_id and t.task_type in PLAN_TYPES)}


def bind_account(db: Session, actor: User, task_id: str, account_id: str | None = None) -> Task:
    """Prepare a new approval version bound to the client's linked account, from the stored plan and research (no new AI draft).
    The previous approval is invalidated; the new one must be validated and approved again. Nothing is sent to Google Ads."""
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    if t.status in ACTIVE_STATUSES:
        raise Conflict("This task is running; wait for it to finish.")
    if account_id:  # an explicit choice, only among the accounts linked to this client
        biz = db.get(Business, t.business_id) if t.business_id else None
        cands = accounts_service.deployment_binding(db, biz)["candidates"] if biz else []
        if account_id not in {c["id"] for c in cands}:
            raise ValidationFailed("That Google Ads account is not linked to this client. Link it on the Google Ads accounts page first.")
        biz.google_ads_account_id = account_id
        activity.log(db, "business.deployment_account", actor=actor, entity="business", entity_id=biz.id, client_id=t.client_id,
                     details={"google_ads_account_id": account_id})
        db.flush()
    st = account_binding(db, t)
    if not st["rebind_available"]:
        raise ValidationFailed(st["message"] if st["customer_id"] is None else
                               "The approval is already bound to the client's linked account, or this task has no plan to bind.")
    label = {"validate": f"Validation (bound to {st['customer_display']})", "approval": f"Approval request (bound to {st['customer_display']})"}
    t, old, new = _revalidate_stored_plan(db, actor, t, {**label, "start": f"Binding the plan to {st['customer_display']}"},
                                          f"Superseded by a version bound to {st['customer_display']}")
    activity.log(db, "task.bind_account", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id,
                 details={"customer_id": st["customer_id"], "old_approval": old.id if old else None, "new_approval": new.id if new else None})
    db.commit()
    return t


def _revalidate_stored_plan(db: Session, actor: User, t: Task, label: dict, why: str):
    """Validation and a new approval version from the stored plan and research (no new AI draft). The previous approval is invalidated
    and superseded; the new one must be validated and approved again. Nothing is sent to Google Ads. Returns (task, old, new)."""
    from app.models import Approval
    old = db.get(Approval, t.approval_id) if t.approval_id else None
    r = Runner(db, t)
    info = research_for_retry(db, t)
    r.ctx.update(info["ctx"])
    r.ctx["plan"] = db.get(CampaignPlan, t.plan_id)
    t.status, t.error = "RUNNING", ""
    db.commit()
    r._execute(["validate", "approval"], label=label)
    t = r.task
    new = db.get(Approval, t.approval_id) if t.approval_id else None
    if new is not None and old is not None and new.id != old.id:
        new.payload_version, new.supersedes_id = old.payload_version + 1, old.id
        if old.status != "INVALIDATED":
            before = old.status
            old.status = "INVALIDATED"
            from app.services import approvals
            approvals._event(db, old, "INVALIDATED", actor, why, before={"status": before}, after={"superseded_by": new.id})
        old.superseded_by_id = new.id
    return t, old, new


SCHEDULE_MODES = ("all_hours", "business_hours")


def _structure_exclusions(draft: dict) -> dict[str, str]:
    """Keywords of the draft that its own negatives would block (as validation.negative_conflicts sees them): never counted in the budget."""
    from app.services import planner, validation
    out: dict[str, str] = {}
    camp = [(n, "EXACT") for n in (draft or {}).get("campaign_negatives") or []] + [(n, "PHRASE") for n in planner.PATTERN_NEGATIVES]
    for g in (draft or {}).get("ad_groups") or []:
        negs = camp + [(n, "EXACT") for n in g.get("negatives") or []]
        for k in g.get("keywords") or []:
            hit = next(((n, mt) for n, mt in negs if validation._neg_blocks(n, mt, k.get("text", ""))), None)
            if hit:
                out[normalize_term(k.get("text", ""))] = f"blocked by the negative '{hit[0]}' ({hit[1].lower()})"
    return out


def _provider_failures(kw: dict) -> list[str]:
    """Why keyword metrics are missing, in the providers' own terms (Keyword Planner, DataForSEO)."""
    out = []
    kp = kw.get("keyword_planner") or {}
    if kp and not kp.get("available"):
        out.append("Keyword Planner: " + (kp.get("access_note") or kp.get("reason") or "not used"))
    d4s = kw.get("dataforseo") or {}
    if d4s and not d4s.get("used"):
        out.append("DataForSEO: not used" + (f" ({d4s.get('reason')})" if d4s.get("reason") else ""))
    elif (d4s.get("metrics") or {}).get("blocked_by"):
        out.append(f"DataForSEO: blocked ({d4s['metrics']['blocked_by'].replace('_', ' ')})")
    elif d4s.get("used") and not (d4s.get("metrics") or {}).get("with_volume"):
        out.append("DataForSEO: answered without search volume for the selected keywords")
    return out


def budget_breakdown(db: Session, t: Task) -> dict:
    """The budget analysis recomputed from this task's STORED research, plan and budget (read-only: nothing is saved, no provider is
    called), with the full breakdown. Works for plans analysed before the breakdown existed."""
    if not t.plan_id:
        raise ValidationFailed("This task has no plan yet")
    r = Runner(db, t)
    info = research_for_retry(db, t)
    r.ctx.update(info["ctx"])
    r.ctx["plan"] = db.get(CampaignPlan, t.plan_id)
    f = t.fields or {}
    supplied = float(f.get("monthly_budget") or 0) if not str(f.get("budget_source", "")).startswith("recommended") else 0.0
    rows = (r.ctx.get("keywords") or {}).get("keywords", [])
    out = r._budget_analysis(rows, supplied, float(f.get("weekly_target") or 0), None)
    stored = db.scalar(select(FeasibilityResult).where(FeasibilityResult.task_id == t.id).order_by(FeasibilityResult.created_at.desc()))
    pd = ((stored.summary or {}).get("post_draft") or {}) if stored else {}
    keys = ("forecast_status", "recommended_monthly_budget", "average_cpc")
    diffs = {k: {"stored": pd.get(k), "now": out.get(k)} for k in keys if pd and pd.get(k) != out.get(k)}
    rec = {"stored_calculation_version": pd.get("calculation_version") or "before versioning", "calculation_version": out.get("calculation_version"),
           "same": bool(pd) and not diffs and pd.get("calculation_version") == out.get("calculation_version"), "differences": diffs,
           "note": ("The workflow's stored analysis and this recomputation agree." if pd and not diffs else
                    "The stored analysis predates the current calculation or the research changed; this recomputation (same version as the "
                    "report and the plan) is the reference." if pd else "No stored analysis for this task yet.")}
    return {"task_id": t.id, "plan_id": t.plan_id, "plan_version": r.ctx["plan"].version, "current_budget": supplied or None,
            "budget_source": f.get("budget_source"), "recomputed_from": "stored keyword research and plan (no provider called)",
            "reconciliation": rec, **out}


def schedule_state(db: Session, t: Task) -> dict | None:
    """The campaign's ad schedule as validation sees it, whether it blocks approval, and the AI's suggestion (advice only)."""
    if t.task_type != "BUILD_CAMPAIGN" or not t.business_id:
        return None
    from app.services import campaign_settings
    biz = db.get(Business, t.business_id)
    st = campaign_settings.resolve(biz, t.fields or {}) if biz else None
    if st is None:
        return None
    plan = db.get(CampaignPlan, t.plan_id) if t.plan_id else None
    issue = next((i for i in st["issues"] if i["code"] == "NO_AD_SCHEDULE"), None)
    return {"mode": st["ad_schedule"]["mode"], "label": st["ad_schedule"]["label"], "blocking": bool(issue),
            "message": issue["message"] if issue else "", "has_business_hours": bool(campaign_settings.parse_hours(getattr(biz, "business_hours", None) or {})[0]),
            "ai_suggestion": ((plan.draft or {}).get("ad_schedule_note") if plan else "") or ""}


def choose_schedule(db: Session, actor: User, task_id: str, mode: str) -> Task:
    """The team's explicit ad schedule for this campaign: "all_hours" (all days and hours, a valid Google Ads setting: no schedule
    criteria) or "business_hours" (the client's recorded hours). Recorded on the task, then the stored plan is validated again into a
    new approval version (no new AI draft). An AI's schedule suggestion is never applied by itself."""
    auth_service.require(actor, "tasks.run")
    if mode not in SCHEDULE_MODES:
        raise ValidationFailed("Choose all_hours or business_hours")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    if t.status in ACTIVE_STATUSES:
        raise Conflict("This task is running; wait for it to finish.")
    biz = db.get(Business, t.business_id) if t.business_id else None
    from app.services import campaign_settings
    if mode == "business_hours" and not campaign_settings.parse_hours(getattr(biz, "business_hours", None) or {})[0]:
        raise ValidationFailed("No readable business hours are recorded for this client. Add them in the client profile, or choose all days and hours.")
    fields = {k: v for k, v in (t.fields or {}).items() if k != "ad_schedule"}
    t.fields = {**fields, **({"ad_schedule": "all_hours"} if mode == "all_hours" else {})}
    activity.log(db, "task.ad_schedule", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id, details={"mode": mode})
    db.flush()
    if t.plan_id:
        text = "all days and hours" if mode == "all_hours" else "business hours"
        t, old, new = _revalidate_stored_plan(db, actor, t, {"validate": f"Validation (ad schedule: {text})", "approval": "Approval request",
                                                              "start": f"Ad schedule set to {text}"}, f"Superseded: ad schedule set to {text}")
    db.commit()
    return t


def decide_budget(db: Session, actor: User, task_id: str, body: dict) -> Task:
    """Team confirmation of the budget recommendation. Resumes the task from the start with the decision applied."""
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    if t.status != "AWAITING_BUDGET_DECISION":
        raise ValidationFailed("This task is not waiting for a budget decision")
    decision = body.get("decision")
    if (t.fields or {}).get("currency_stop"):
        raise ValidationFailed("Confirm the budget's currency first: this task stopped because its budget is in another currency")
    if decision not in ("ACCEPT_RECOMMENDED", "KEEP_CURRENT", "ADJUST"):
        raise ValidationFailed("decision must be ACCEPT_RECOMMENDED, KEEP_CURRENT or ADJUST")
    from app.models import FeasibilityResult
    row = db.scalar(select(FeasibilityResult).where(FeasibilityResult.task_id == t.id).order_by(FeasibilityResult.created_at.desc()))
    d: dict = {"decision": decision, "note": (body.get("note") or "")[:1000], "by": actor.id}
    if decision == "ACCEPT_RECOMMENDED":
        rec = (row.summary or {}).get("recommended_monthly_budget") if row else None
        if not rec:
            raise ValidationFailed("There is no recommended budget to accept")
        d["monthly_budget"] = rec
    elif decision == "ADJUST":
        for k in ("monthly_budget", "weekly_target"):
            if body.get(k) not in (None, ""):
                v = float(body[k])
                if v <= 0:
                    raise ValidationFailed(f"{k} must be positive")
                d[k] = v
        if "monthly_budget" not in d and "weekly_target" not in d:
            raise ValidationFailed("ADJUST needs a new monthly_budget and/or weekly_target")
    elif len((d["note"]).strip()) < 10:
        raise ValidationFailed("Keeping unrealistic numbers requires a written reason (10+ characters)")
    flow = FLOWS.get(t.task_type, [])
    resume = {"resume_from": "feasibility"} if (t.plan_id and "draft" in flow and "feasibility" in flow
                                               and flow.index("feasibility") > flow.index("draft")) else {}
    t.fields = {**(t.fields or {}), "budget_decision": d, **resume}
    t.status, t.error = "QUEUED", ""
    activity.log(db, "task.budget_decision", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id, details=d)
    return t


def run_task(task_id: str) -> str:
    db = SessionLocal()
    try:
        task = db.get(Task, task_id)
        if not task:
            raise NotFound("Task not found")
        with tenancy.scope(task.workspace_id):  # the worker runs as the task's workspace (data, AI model, plan limits)
            Runner(db, task).run()
        return task.status
    finally:
        db.close()


def on_approval_executed(db: Session, approval_id: str, op_state: str) -> None:
    from app.models import Approval
    a = db.get(Approval, approval_id)
    if not a or not a.task_id:
        return
    t = db.get(Task, a.task_id)
    if not t:
        return
    if a.approval_type == "ENABLE":
        t.status = "ENABLED" if op_state == "SUCCEEDED" else "ENABLE_FAILED"
    else:
        t.status = "EXECUTED_PAUSED" if (op_state == "SUCCEEDED" and a.payload.get("kind") in
                                         ("BUILD_CAMPAIGN", "ADD_AD_GROUP", "ADD_AD", "EDIT_AD", "ADD_KEYWORDS")) else \
            ("EXECUTED" if op_state == "SUCCEEDED" else "EXECUTION_FAILED")


def _cs() -> str:
    from app.services.currency import cs
    return cs()


def task_money(db: Session, t) -> str:
    """The currency a task's amounts must be in: its campaign's Google Ads account, else the business's linked account, else USD."""
    from app.services import currency
    if getattr(t, "campaign_id", None):
        camp = db.get(Campaign, t.campaign_id)
        acct = db.get(GoogleAdsAccount, camp.google_ads_account_id) if camp else None
        if acct is not None and acct.currency_code:
            return acct.currency_code.upper()
    b = db.get(Business, t.business_id) if getattr(t, "business_id", None) else None
    return currency.money_currency(db, b) if b is not None else currency.DEFAULT


def _currency_review(t: Task) -> dict | None:
    """What a task stopped for currency offers: the business's conversion when the business budget is unconfirmed (builds), else the
    conversion of the task's own figure. None when the task is not stopped for currency."""
    from sqlalchemy.orm import object_session
    from app.services import currency
    f = t.fields or {}
    db = object_session(t)
    if db is None or t.status != "AWAITING_BUDGET_DECISION" or not f.get("currency_stop"):
        return None
    money = task_money(db, t)
    b = db.get(Business, t.business_id) if t.business_id else None
    if t.task_type == "BUILD_CAMPAIGN" and b is not None:
        rv = currency.review(db, b)
        if rv:
            return {**rv, "kind": "business", "business_id": b.id}
    field = "monthly_budget" if f.get("monthly_budget") else "max_cpc"
    rv = currency._review(f.get(field), f.get("budget_currency") or currency.DEFAULT, money)
    return {**rv, "kind": "task", "field": field} if rv else None


def confirm_task_currency(db: Session, actor: User, task_id: str, body: dict) -> Task:
    """A person confirms a stopped task's own figure in the account's currency; any other figure on it moves by today's rate."""
    from app.services import currency
    auth_service.require(actor, "tasks.run")
    t = db.get(Task, task_id)
    if not t:
        raise NotFound("Task not found")
    auth_service.require_client_access(db, actor, t.client_id)
    rv = _currency_review(t)
    if rv is None:
        raise ValidationFailed("This task is not waiting for a currency confirmation")
    if rv["kind"] == "business":
        raise ValidationFailed(f"Confirm the client's budget in {rv['to']} first")
    amount = float(body.get("monthly_budget") or body.get("amount") or 0)
    if amount <= 0:
        raise ValidationFailed("Enter an amount above zero.")
    f = dict(t.fields or {})
    have, money = rv["from"], rv["to"]
    f[rv["field"]] = amount
    if rv["field"] == "monthly_budget" and f.get("max_cpc"):
        cpc = currency.amount_in(f["max_cpc"], have, money)
        if cpc is None:
            raise ValidationFailed(f"No exchange rate is available to convert the maximum CPC to {money}. Edit the task's maximum CPC.")
        f["max_cpc"] = cpc
    f["budget_currency"] = money
    f.pop("currency_stop", None)
    t.fields, t.status, t.error = f, "QUEUED", ""
    activity.log(db, "task.currency_confirmed", actor=actor, entity="task", entity_id=t.id, client_id=t.client_id,
                 details={"from": have, "to": money, "field": rv["field"], "old_amount": rv["amount"], "new_amount": amount,
                          "rate": rv.get("rate"), "as_of": rv.get("as_of"), "source": rv.get("source"), "note": str(body.get("note") or "")[:500]})
    return t


def _task_currency(t: Task) -> str:
    from sqlalchemy.orm import object_session
    from app.services import currency
    f = t.fields or {}
    if f.get("budget_currency"):
        return str(f["budget_currency"]).upper()
    db = object_session(t)
    b = db.get(Business, t.business_id) if db is not None and t.business_id else None
    return currency.money_currency(db, b) if b is not None else currency.DEFAULT


def serialize(t: Task) -> dict:
    return {"id": t.id, "currency": _task_currency(t), "currency_review": _currency_review(t), "client_id": t.client_id, "business_id": t.business_id, "task_type": t.task_type,
            "campaign_id": t.campaign_id, "ad_group_id": t.ad_group_id, "ad_id": t.ad_id, "fields": t.fields,
            "human_plan": t.human_plan, "note": t.note, "status": t.status, "current_step": t.current_step, "steps": t.steps,
            "error": t.error, "intake": t.intake, "approval_id": t.approval_id, "plan_id": t.plan_id, "source_type": t.source_type,
            "draft_attempts": (t.fields or {}).get("draft_attempts") or [],
            "created_at": t.created_at.isoformat(), "updated_at": t.updated_at.isoformat()}
