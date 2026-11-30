"""End-to-end trace of one task's keyword research, read from persisted records only (no provider is called):

business / client -> the advertiser account research resolves to now and the one recorded in the run -> the manager (login customer)
-> the authorized OAuth identity -> the Google Ads API access level (last Keyword Planner test) -> what Keyword Planner was asked and
answered -> whether DataForSEO was configured, verified, funded and called, and what it answered -> how many keyword rows hold
measured metrics and from which source -> whether the plan version persisted them.

Each step says ok / problem / unknown with the evidence, and `diagnosis` names the cause(s) of missing metrics. Successful OAuth is
never read as authorization to a specific customer account, and an API access-level refusal is kept apart from an account-access one.
Used by `cli research-trace TASK_ID` and GET /tasks/{id}/research-trace."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.models import Audit, Business, CampaignPlan, GoogleAdsAccount, ResearchEvent, Task
from app.services import integrations_service as isvc

METRICS = ("avg_monthly_searches", "competition", "low_top_of_page_bid_micros", "high_top_of_page_bid_micros")


def _step(name: str, state: str, detail: str, **evidence) -> dict:
    return {"step": name, "state": state, "detail": detail, "evidence": evidence}


def _integration(db: Session, provider: str) -> dict:
    row = isvc._row(db, provider)
    if row is None:
        return {"status": "NOT_CONNECTED", "connected_account": "", "last_test_ok": None, "last_test_at": None, "steps": [], "last_error": ""}
    return {"status": row.status, "connected_account": row.connected_account or "", "last_test_ok": row.last_test_ok,
            "last_test_at": row.last_test_at.isoformat() if row.last_test_at else None, "steps": row.last_test_steps or [],
            "last_error": row.last_error or ""}


def _source_of(r: dict) -> str:
    srcs = {(r.get("metrics") or {}).get(m, {}).get("source") for m in METRICS} - {None}
    if r.get("avg_monthly_searches") is None and not srcs:
        return "unmeasured"
    return sorted(srcs)[0] if srcs else "measured (source not recorded)"


def trace(db: Session, task_id: str) -> dict:
    from app.services import research_customer
    t = db.get(Task, task_id)
    if t is None:
        raise NotFound("Task not found")
    biz = db.get(Business, t.business_id) if t.business_id else None
    steps: list[dict] = []
    causes: list[str] = []
    steps.append(_step("Business and client", "ok" if biz else "problem",
                       f"business {biz.name} ({biz.id}), client {t.client_id}" if biz else "the task has no business", task=t.id, task_type=t.task_type,
                       status=t.status))

    kw_audit = db.scalar(select(Audit).where(Audit.task_id == t.id, Audit.audit_type == "KEYWORD").order_by(Audit.created_at.desc()))
    kw = (kw_audit.result if kw_audit and isinstance(kw_audit.result, dict) else {}) or {}
    planner = kw.get("keyword_planner") or {}
    recorded = planner.get("customer") or {}

    # 1. the advertiser account: what the run used (recorded) and what research would resolve to today
    now = research_customer.resolve(db, biz) if biz else {"status": "missing", "message": "no business"}
    acct_id = recorded.get("customer_id") or now.get("customer_id")
    acct = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == acct_id)) if acct_id else None
    if recorded:
        state = "ok" if recorded.get("status") == "resolved" else "problem"
        steps.append(_step("Advertiser account used by the run", state,
                           f"{recorded.get('customer_id') or 'none'} ({(recorded.get('source') or recorded.get('status') or '').replace('_', ' ')})"
                           + (f": {recorded.get('message')}" if recorded.get("message") else ""), recorded=recorded))
    else:
        steps.append(_step("Advertiser account used by the run", "unknown",
                           "This run predates per-request account recording: the account it used is not stored. Re-run research to record it."))
    steps.append(_step("Advertiser account research resolves to now", "ok" if now.get("status") == "resolved" else "problem",
                       f"{now.get('customer_id') or 'none'} — {now.get('status')}" + (f": {now.get('message')}" if now.get("message") else ""),
                       resolved=now))
    if acct is not None:
        from app.services import account_monitoring
        eligible, why = account_monitoring.eligibility(acct)
        steps.append(_step("Account in the discovered hierarchy", "ok" if eligible else "problem",
                           f"{acct.customer_id} {acct.descriptive_name!r}, status {acct.status}, level {acct.level}" + (f" — {why}" if why else ""),
                           login_customer_id=acct.login_customer_id, parent=acct.parent_customer_id, discovery_error=acct.discovery_error))
    elif acct_id:
        steps.append(_step("Account in the discovered hierarchy", "problem",
                           f"{acct_id} is not among the accounts discovered under the manager, so nothing shows the authorized user can reach it "
                           "(a fallback ID is not assumed valid)."))
        causes.append("account_not_discovered")

    # 2. manager (login customer) and the OAuth identity
    from app.services import mcc_service
    mgr = mcc_service.effective_manager(db)
    login = (acct.login_customer_id if acct is not None and acct.login_customer_id else mgr.get("customer_id")) or ""
    steps.append(_step("Manager (login customer)", "ok" if login else "problem", login or "no manager selected",
                       source="account discovery" if acct is not None and acct.login_customer_id else mgr.get("source")))
    ads = _integration(db, "google_ads")
    steps.append(_step("OAuth identity", "ok" if ads["status"] == "CONNECTED" else "problem",
                       f"{ads['connected_account'] or 'unknown Google user'} — integration {ads['status']}. Authentication alone does not "
                       "prove access to a specific customer account.", last_test_ok=ads["last_test_ok"], last_test_at=ads["last_test_at"]))

    # 3. Google Ads API access level, from the last Keyword Planner connection test
    kp_int = _integration(db, "keyword_planner")
    kp_fail = next((s for s in kp_int["steps"] if s.get("status") == "FAILED"), None)
    if kp_fail:
        level = "explorer / project not approved" if kp_fail.get("needs_approval") else "test failed"
        steps.append(_step("API access level (Keyword Planner test)", "problem", f"{kp_fail.get('name')}: {kp_fail.get('detail')}", level=level,
                           tested_at=kp_int["last_test_at"]))
    elif kp_int["last_test_ok"]:
        ok_step = next((s for s in kp_int["steps"] if s.get("name") == "Generate keyword ideas"), {})
        steps.append(_step("API access level (Keyword Planner test)", "ok", ok_step.get("detail") or "last test passed",
                           tested_at=kp_int["last_test_at"],
                           note="The test proves the access level for the account it tested; research may run under a different advertiser."))
    else:
        steps.append(_step("API access level (Keyword Planner test)", "unknown", "Keyword Planner has not been tested"))

    # 4. Keyword Planner request and response in the run
    events = list(db.scalars(select(ResearchEvent).where(ResearchEvent.run_id == t.id, ResearchEvent.data["provider"].astext.in_(
        ["keyword_planner", "dataforseo"])).order_by(ResearchEvent.seq)))
    kp_events = [{"kind": e.kind, "title": e.title, "level": e.level, "at": e.created_at.isoformat()} for e in events
                 if (e.data or {}).get("provider") == "keyword_planner"]
    if not kw_audit:
        steps.append(_step("Keyword Planner in the run", "unknown", "No keyword research is stored for this task"))
    elif planner.get("available"):
        steps.append(_step("Keyword Planner in the run", "ok", "called and returned ideas", events=kp_events))
    else:
        level = planner.get("access_level")
        cause = planner.get("access_problem") or ("api_access_level" if level in ("explorer", "project_not_authorized", "api_disabled") else "")
        if cause == "account_access":
            causes.append("keyword_planner_account_access")
        elif cause == "api_access_level":
            causes.append("keyword_planner_api_access_level")
        elif planner.get("customer_status") and planner.get("customer_status") != "resolved":
            causes.append("keyword_planner_no_account")
        else:
            causes.append("keyword_planner_failed")
        steps.append(_step("Keyword Planner in the run", "problem",
                           planner.get("access_note") or planner.get("reason") or "not used",
                           cause=cause or planner.get("customer_status") or "unspecified", failed_services=planner.get("failed_services"),
                           events=kp_events))

    # 5. DataForSEO: configured, verified/funded (last test), called, answered
    d4s_int = _integration(db, "dataforseo")
    d4s_fail = next((s for s in d4s_int["steps"] if s.get("status") == "FAILED"), None)
    steps.append(_step("DataForSEO configuration", "ok" if d4s_int["last_test_ok"] else ("problem" if d4s_fail or d4s_int["status"] != "CONNECTED" else "unknown"),
                       (f"last test failed — {d4s_fail.get('name')}: {d4s_fail.get('detail')}" if d4s_fail else
                        f"integration {d4s_int['status']}" + (", last test passed" if d4s_int["last_test_ok"] else "")),
                       tested_at=d4s_int["last_test_at"]))
    d4s = kw.get("dataforseo") or {}
    d4s_events = [{"kind": e.kind, "title": e.title, "level": e.level, "at": e.created_at.isoformat()} for e in events
                  if (e.data or {}).get("provider") == "dataforseo"]
    if kw_audit and not d4s.get("used"):
        steps.append(_step("DataForSEO in the run", "problem", f"not called: {d4s.get('reason') or 'not configured'}", events=d4s_events))
        causes.append("dataforseo_not_called")
    elif kw_audit:
        m = d4s.get("metrics") or {}
        blocked = m.get("blocked_by")
        state = "problem" if blocked or not m.get("with_volume") else "ok"
        steps.append(_step("DataForSEO in the run", state,
                           (f"blocked: {blocked}" if blocked else f"{m.get('with_volume', 0)} of {m.get('requested', 0)} keyword(s) measured")
                           + f"; {m.get('requests_sent', 0)} request(s) sent, {m.get('served_from_cache', 0)} from cache",
                           where=d4s.get("where"), errors=(d4s.get("errors") or [])[:5], cost_usd=m.get("cost_usd"), events=d4s_events))
        if blocked:
            causes.append(f"dataforseo_{blocked}")
        elif not m.get("with_volume"):
            causes.append("dataforseo_no_volume")

    # 6. metrics mapping and persistence
    rows = kw.get("keywords") or []
    by_src = Counter(_source_of(r) for r in rows)
    eligible = [r for r in rows if r.get("selection_status") in ("selected", "eligible") or r.get("eligible")]
    measured = [r for r in rows if r.get("avg_monthly_searches") is not None]
    zero_filled = [r["keyword"] for r in rows if r.get("avg_monthly_searches") == 0 and _source_of(r) == "unmeasured"]
    steps.append(_step("Keyword metrics mapping", "ok" if measured and not zero_filled else "problem",
                       f"{len(measured)} of {len(rows)} keyword row(s) carry a measured search volume ({len(eligible)} eligible)",
                       by_source=dict(by_src), zero_filled_without_source=zero_filled[:10]))
    plan = db.scalar(select(CampaignPlan).where(CampaignPlan.task_id == t.id).order_by(CampaignPlan.version.desc()))
    if plan is not None:
        pk = ((plan.evidence or {}).get("keywords") or {})
        prow = pk.get("rows") or []
        pm = sum(1 for r in prow if r.get("search_volume") is not None)
        steps.append(_step("Metrics persisted in the plan", "ok" if pm == len(measured) else "problem",
                           f"plan v{plan.version}: {pm} measured row(s) in its evidence vs {len(measured)} in the stored research", plan_id=plan.id))
    if rows and not measured and not causes:
        causes.append("no_provider_returned_metrics")
    messages = {
        "account_not_discovered": "The research account is not a discovered advertiser under the manager; Google Ads access to it is unproven.",
        "keyword_planner_account_access": "Keyword Planner: OAuth worked, but the authorized Google user cannot access the selected advertiser "
                                          "through this manager (account access, not the API access level).",
        "keyword_planner_api_access_level": "Keyword Planner: refused by the Google Cloud project's API access level (Explorer / not approved). "
                                            "Not an account problem; apply for Basic or Standard access.",
        "keyword_planner_no_account": "Keyword Planner was not called: no advertiser account resolved for this client.",
        "keyword_planner_failed": "Keyword Planner failed for another reason (see its step).",
        "dataforseo_not_called": "DataForSEO was not called (not configured or disabled).",
        "dataforseo_account_verification_required": "DataForSEO refused: the account must be verified (status 40104).",
        "dataforseo_insufficient_funds": "DataForSEO refused: the account has insufficient funds.",
        "dataforseo_auth_failure": "DataForSEO refused the credentials.",
        "dataforseo_no_volume": "DataForSEO answered but returned no search volume for the requested keywords.",
        "no_provider_returned_metrics": "No provider returned metrics.",
    }
    return {"task_id": t.id, "steps": steps, "diagnosis": [{"cause": c, "message": messages.get(c, c.replace("_", " "))} for c in dict.fromkeys(causes)],
            "metrics_complete": bool(rows) and len(measured) > 0}
