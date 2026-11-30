"""Regression for the Napollo campaign failure (2026-11): 68 eligible keywords, 0 measured; Keyword Planner said the authorized Google user
cannot access the selected account although its connection test had passed; DataForSEO's state was unclear; AI drafting failed with
finish reason `length`; the all-day schedule was recommended but approval was blocked for missing business hours; ad group keyword
counts did not reconcile; generic search results were counted as verified competitors.

The real task lives in the owner's database (not reachable from the development sandbox): this is a reconstruction from the reported
symptoms. Every provider is a test double in its documented response shape; nothing reaches the network and no metric is invented.
`python -m app.cli research-trace TASK_ID` runs the same trace on the real task."""
from __future__ import annotations

import uuid

import httpx
import pytest

from app.adapters import registry
from app.adapters.base import PermissionDenied
from app.db.session import session_scope
from app.models import Audit
from app.services import integrations_service as isvc
from app.services import research_trace
from tests.conftest import ADMIN, Api
from tests.integration.test_dataforseo import FakeD4S, adapter, env

SERVICES = [("Custom Software Development", "https://www.napollo.example/software-development"),
            ("Mobile App Development", "https://www.napollo.example/mobile-apps"),
            ("Google Ads Management", "https://www.napollo.example/google-ads")]


class NoAccountAccess:
    """Keyword Planner as the real adapter reports USER_PERMISSION_DENIED: OAuth worked, the user cannot reach this customer."""
    source = "LIVE"

    def __init__(self, inner):
        self.inner, self.customers = inner, []

    def generate_ideas(self, customer_id, *a, **k):
        self.customers.append(customer_id)
        raise PermissionDenied("The authorised Google user cannot access this Google Ads account. Check the customer ID and the manager (login) ID.",
                               adapter="keyword_planner", details={"reason": "USER_PERMISSION_DENIED", "code": "USER_PERMISSION_DENIED",
                                                                   "cause": "account_access"})

    def __getattr__(self, n):
        return getattr(self.inner, n)


@pytest.fixture
def napollo():
    with session_scope() as db:
        before = dict((isvc._row(db, "keyword_planner").settings or {})) if isvc._row(db, "keyword_planner") else {}
        isvc.save(db, "keyword_planner", settings={"research_customer_id": "1110000004"}, secrets={}, user_id=None)
    isvc.invalidate()
    planner = NoAccountAccess(registry.get("keyword_research"))
    registry.override("keyword_research", planner)
    api = Api(ADMIN)
    name = f"Napollo Software Design {uuid.uuid4().hex[:4]}"
    cid = api.post("/clients", {"name": name, "owner_contact": "o@napollo.example", "backup_contact": "b@napollo.example",
                                "tag_access_contact": "w@napollo.example"}).json()["id"]
    bid = api.post(f"/clients/{cid}/businesses", {
        "name": name, "business_type": "software_company", "website_url": "https://www.napollo.example/", "phone": "(212) 555-0142",
        "address": "123 Example Street, New York, NY 10001", "lead_form_url": "https://www.napollo.example/contact",
        "thank_you_url": "https://www.napollo.example/thank-you/", "verified_claims": ["Founded in 2008"],
        "services": [{"name": n, "landing_page_url": u} for n, u in SERVICES]}).json()["id"]
    yield {"api": api, "client_id": cid, "business_id": bid, "planner": planner}
    from app.models import Business
    with session_scope() as db:  # release the fixture site's domain: onboarding refuses a website another client already has
        db.get(Business, bid).website_url = f"https://released-{uuid.uuid4().hex[:8]}.example/"
    registry._overrides.pop("dataforseo", None)
    registry._overrides.pop("keyword_research", None)
    from tests.conftest import install_fakes
    install_fakes()
    with session_scope() as db:
        isvc.save(db, "keyword_planner", settings=before or {"research_customer_id": "1110000004"}, secrets={}, user_id=None)
    isvc.invalidate()


def _build(n, **fields):
    t = n["api"].post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": n["client_id"], "business_id": n["business_id"],
                                            "fields": {"monthly_budget": 3000, **fields}}).json()
    assert "id" in t, t
    with session_scope() as db:
        kw = db.query(Audit).filter(Audit.task_id == t["id"], Audit.audit_type == "KEYWORD").one().result
    return t, kw


# ------------------------------------------------------------------ 1. Keyword Planner and DataForSEO, traced end to end
def test_account_access_refusal_and_unverified_dataforseo_are_both_named_and_nothing_is_invented(napollo):
    from app.models import ProviderCache
    with session_scope() as db:
        db.query(ProviderCache).filter(ProviderCache.provider == "dataforseo").delete()

    def unverified(path, body, n):
        if path != "appendix/user_data":
            return httpx.Response(200, json=env(None, status=40104, message="Please verify your account before using the API."))
        return None
    registry.override("dataforseo", adapter(FakeD4S(fail=unverified)))
    t, kw = _build(napollo)
    kp = kw["keyword_planner"]
    assert napollo["planner"].customers and set(napollo["planner"].customers) == {"1110000004"}  # the resolved advertiser was asked
    assert kp["available"] is False and kp["access_problem"] == "account_access" and kp["access_level"] is None
    assert "authentication succeeded" in kp["access_note"] and "1110000004" in kp["access_note"] and "not the API access level" in kp["access_note"]
    assert kw["dataforseo"]["metrics"]["blocked_by"] == "account_verification_required"
    assert all(r["avg_monthly_searches"] is None and r["cpc"] is None for r in kw["keywords"])  # never zero-filled
    with session_scope() as db:
        tr = research_trace.trace(db, t["id"])
    causes = [d["cause"] for d in tr["diagnosis"]]
    assert "keyword_planner_account_access" in causes and "keyword_planner_api_access_level" not in causes
    assert "dataforseo_account_verification_required" in causes and tr["metrics_complete"] is False
    steps = {s["step"]: s for s in tr["steps"]}
    assert steps["Advertiser account used by the run"]["evidence"]["recorded"]["customer_id"] == "1110000004"
    assert "does not prove access" in steps["OAuth identity"]["detail"]
    r = napollo["api"].get(f"/tasks/{t['id']}/research-trace")
    assert r.status_code == 200 and r.json()["diagnosis"] == tr["diagnosis"]


def test_dataforseo_measures_when_keyword_planner_is_refused_with_full_provenance(napollo):
    fake = FakeD4S()
    registry.override("dataforseo", adapter(fake))
    t, kw = _build(napollo)
    assert kw["keyword_planner"]["access_problem"] == "account_access"
    assert any(c[1].startswith("keywords_data/google_ads/search_volume") for c in fake.calls)  # DataForSEO was really called
    measured = [r for r in kw["keywords"] if r["avg_monthly_searches"] is not None]
    assert measured
    for r in measured:  # each number comes from a provider response, with its source, location, language and timestamp
        m = r["metrics"]["avg_monthly_searches"]
        assert m["source"].startswith("dataforseo") and m["retrieved_at"] and m["location"] and m["language"] == "en"
    with session_scope() as db:
        tr = research_trace.trace(db, t["id"])
    steps = {s["step"]: s for s in tr["steps"]}
    assert steps["DataForSEO in the run"]["state"] == "ok" and steps["Keyword metrics mapping"]["state"] == "ok"
    assert "keyword_planner_account_access" in [d["cause"] for d in tr["diagnosis"]] and tr["metrics_complete"] is True
    assert t.get("plan_id"), (t["status"], t.get("error"))
    if True:
        a = napollo["api"].get(f"/plans/{t['plan_id']}/appendix").json()
        rows = [x for x in a["keywords"]["rows"] if x["search_volume"] is not None]
        assert rows and all("DataForSEO" in x["volume_period"] and "not measured" not in (x["geo"] or "") and x["language"] == "en" for x in rows)
        assert a["keywords"]["keyword_planner"]["customer"]["customer_id"] == "1110000004"
        assert a["keywords"]["keyword_planner"]["access_problem"] == "account_access"


def test_a_fallback_research_customer_that_was_never_discovered_is_not_assumed_valid(napollo):
    with session_scope() as db:
        isvc.save(db, "keyword_planner", settings={"research_customer_id": "5550001111"}, secrets={}, user_id=None)
    isvc.invalidate()
    from app.models import Business
    from app.services import research_customer
    with session_scope() as db:
        r = research_customer.resolve(db, db.get(Business, napollo["business_id"]))
    assert r["status"] == "invalid" and r["customer_id"] is None and "5550001111" in r["message"] and "unproven" in r["message"]


# ------------------------------------------------------------------ 3. schedule contradiction and keyword counts
def test_explicit_all_day_schedule_passes_validation_and_the_ai_note_alone_never_does(napollo):
    registry.override("dataforseo", adapter(FakeD4S()))
    t, _ = _build(napollo)  # the client has no business hours recorded
    api = napollo["api"]
    from app.models import ValidationRun
    with session_scope() as db:  # no business hours: the explicit all-day default is represented and passes validation
        vr = db.query(ValidationRun).filter(ValidationRun.task_id == t["id"]).order_by(ValidationRun.created_at.desc()).first()
        assert "NO_AD_SCHEDULE" not in {e["code"] for e in vr.errors}
    detail = api.get(f"/tasks/{t['id']}").json()
    assert detail["ad_schedule"]["blocking"] is False and detail["ad_schedule"]["has_business_hours"] is False
    assert detail["ad_schedule"]["mode"] == "all_hours" and "default" in detail["ad_schedule"]["label"]
    r = api.post(f"/tasks/{t['id']}/ad-schedule", {"mode": "business_hours"})
    assert r.status_code == 422 and "No readable business hours" in r.text
    r = api.post(f"/tasks/{t['id']}/ad-schedule", {"mode": "all_hours"})
    assert r.status_code == 200, r.text
    after = api.get(f"/tasks/{t['id']}").json()
    assert after["ad_schedule"]["blocking"] is False and after["ad_schedule"]["mode"] == "all_hours"
    with session_scope() as db:
        vr = db.query(ValidationRun).filter(ValidationRun.task_id == t["id"]).order_by(ValidationRun.created_at.desc()).first()
        assert "NO_AD_SCHEDULE" not in {e["code"] for e in vr.errors}  # other real blockers, if any, are kept
    if after.get("approval_id") and t.get("approval_id"):
        assert after["approval_id"] != t["approval_id"]  # a new approval version, the old one superseded


def test_ad_group_keyword_counts_reconcile_with_the_summary(napollo):
    registry.override("dataforseo", adapter(FakeD4S()))
    t, _ = _build(napollo)
    api = napollo["api"]
    a = api.get(f"/plans/{t['plan_id']}/appendix").json()
    plan = api.get(f"/plans/{t['plan_id']}").json()
    tot = a["keyword_totals"]
    groups = plan["draft"]["ad_groups"]
    assert tot["ad_groups"] == len(groups) and tot["criteria"] == sum(len(g["keywords"]) for g in groups)
    structure = {r["ad_group"]: r["keyword_count"] for r in plan["ad_group_structure"]["ad_groups"]}
    assert {g["ad_group"]: g["keywords"] for g in tot["per_group"]} == structure  # the same rule as the 5-20 check
    assert tot["keywords"] == sum(structure.values())


# ------------------------------------------------------------------ 4. budget forecast only from evidence
def _unverified(path, body, n):
    if path != "appendix/user_data":
        return httpx.Response(200, json=env(None, status=40104, message="Please verify your account before using the API."))
    return None


def test_without_any_measured_metric_no_budget_is_invented_and_the_forecast_is_unavailable(napollo):
    from app.models import ProviderCache
    with session_scope() as db:  # earlier tests' DataForSEO answers would be served from the cache: this run must have none
        db.query(ProviderCache).filter(ProviderCache.provider == "dataforseo").delete()
    registry.override("dataforseo", adapter(FakeD4S(fail=_unverified)))
    t = napollo["api"].post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": napollo["client_id"],
                                                  "business_id": napollo["business_id"], "fields": {"weekly_target": 5}}).json()
    assert t["status"] == "AWAITING_BUDGET_DECISION", (t["status"], t.get("error"))
    assert "Forecast unavailable — research incomplete" in t["error"] and "Keyword Planner" in t["error"] and "DataForSEO" in t["error"]
    assert not (t.get("fields") or {}).get("monthly_budget")  # nothing computed from default assumptions
    from app.models import FeasibilityResult
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        pd = fr.summary["post_draft"]
        assert pd["forecast_status"] == "unavailable" and pd["recommended_monthly_budget"] is None and pd["estimates"] == {}
        assert pd["forecast_headline"] == "Forecast unavailable — research incomplete" and pd["provider_failures"]
    # the team enters the client's budget: the task continues with it, still without a forecast
    r = napollo["api"].post(f"/tasks/{t['id']}/budget-decision?sync=true", {"decision": "ADJUST", "monthly_budget": 2000, "note": "client budget"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["status"] in ("VALIDATION_FAILED", "AWAITING_APPROVAL") and float(after["fields"]["monthly_budget"]) == 2000
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        assert fr.summary["post_draft"]["forecast_status"] == "unavailable" and fr.summary["post_draft"]["estimates"] == {}


def test_with_measured_metrics_the_forecast_shows_its_evidence_and_assumptions(napollo):
    registry.override("dataforseo", adapter(FakeD4S()))
    t = napollo["api"].post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": napollo["client_id"],
                                                  "business_id": napollo["business_id"], "fields": {"weekly_target": 5}}).json()
    from app.models import FeasibilityResult
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        pd = fr.summary["post_draft"]
    # the fake DataForSEO answers for the whole United States (location 2840) while the campaign targets New York: those volumes are
    # national context, never New York demand (Software Pro regression), so no budget is derived from them
    assert pd["average_cpc"] and pd["average_cpc_basis"].startswith("measured CPC")  # from DataForSEO's real answers
    assert pd["conversion_rate_assumption"]["basis"] and pd["ctr_assumption"]["basis"].startswith("assumption")
    assert pd["national_context"] and pd["national_context"]["keywords"] > 0 and pd["monthly_searches"] == 0
    assert all(k["volume_scope"] in ("national", "other_area") for k in pd["coverage"]["keywords"] if k["volume"] is not None)
    assert not pd["recommended_monthly_budget"] and pd["forecast_status"] == "provisional"


# ------------------------------------------------------------------ 5. campaign accuracy before drafting
def test_landing_pages_must_be_real_site_pages_and_consultation_keywords_need_an_offering():
    from app.adapters.ai.schemas import CampaignSpec
    from app.services import drafting
    from app.services import keyword_classify as kc
    services = [{"name": "Kitchen Cabinets", "landing_page": ""}]
    check = drafting._spec_check(services, ["https://www.fmdcabinets.example/", "https://www.fmdcabinets.example/kitchen-cabinets/"])
    spec = lambda url: CampaignSpec.model_validate({"campaign_name": "c", "bidding_strategy": "MAXIMIZE_CLICKS",  # noqa: E731
                                                     "ad_groups": [{"name": "Kitchen Cabinets", "service": "Kitchen Cabinets", "landing_page": url}]})
    assert check(spec("https://www.fmdcabinets.example/kitchen-cabinets"))  == []  # a real page (trailing slash ignored)
    errs = check(spec("https://www.fmdcabinets.example/kitchen-cabinets-anaheim-search"))  # an invented path
    assert errs and "not a page found on the website" in errs[0]
    S = ["Kitchen Cabinets", "Bathroom Vanities"]
    r = kc.classify("free design consultation", label="GENERIC", service=None, services=S, excluded=[], areas=set(), brand=set(),
                    competitors=set(), measured=True)
    assert r["selection_status"] == "rejected" and "consultation" in r["rejection_reason"]
    r = kc.classify("kitchen cabinets cost", label="GENERIC", service=None, services=S, excluded=[], areas=set(), brand=set(),
                    competitors=set(), measured=True)
    assert r["selection_status"] == "eligible"  # commercial price research stays


def test_google_validation_errors_name_the_plan_item_and_a_next_step():
    from app.adapters.base import InvalidInput
    from app.services import validation
    ops = [{"resource": "campaign", "op": "create", "fields": {"name": "FMD | Kitchen Cabinets | Search"}},
           {"resource": "ad_group_criterion", "op": "create", "fields": {"keyword": {"text": "kitchen cabinets anaheim", "match_type": "EXACT"}}}]
    exc = InvalidInput("Google Ads rejected the request: url_field_error.INVALID_URL", adapter="RealGoogleAdsAdapter", details={"google_ads": {
        "errors": [{"code": "url_field_error.INVALID_URL", "message": "The URL is not a valid URL.", "trigger": "",
                    "field_path": "mutate_operations[0].campaign_operation.create.final_url_suffix"},
                   {"code": "keyword_error.INVALID_KEYWORD_TEXT", "message": "Invalid keyword text.", "trigger": "",
                    "field_path": "mutate_operations[1].ad_group_criterion_operation.create.keyword.text"}],
        "request_id": "req-9", "grpc_status": "INVALID_ARGUMENT"}})
    errs = validation.adapter_errors(exc, ops, "RealGoogleAdsAdapter")
    assert len(errs) == 2 and all(e["code"] == "ADAPTER_VALIDATION" for e in errs)
    assert "url_field_error.INVALID_URL" in errs[0]["message"] and "(in campaign “FMD | Kitchen Cabinets | Search”)" in errs[0]["message"]
    assert "Next step: fix the final URL" in errs[0]["message"] and "kitchen cabinets anaheim" in errs[1]["message"]
    plain = validation.adapter_errors(InvalidInput("Google Ads rejected the request (RpcError: deadline)", adapter="x"), ops, "RealGoogleAdsAdapter")
    assert "RpcError" in plain[0]["message"]  # never reduced to a generic sentence


def test_the_budget_breakdown_is_recomputed_from_stored_data_without_saving(napollo):
    registry.override("dataforseo", adapter(FakeD4S()))
    t, _ = _build(napollo, weekly_target=5)
    from app.models import FeasibilityResult
    with session_scope() as db:
        n_before = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).count()
    r = napollo["api"].get(f"/tasks/{t['id']}/budget-breakdown")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["breakdown"]["keywords"] and b["breakdown"]["ad_groups"] and b["breakdown"]["formulas"] and b["allocation"]
    assert all(k["included"] == (k["avg_monthly_searches"] is not None and k["planning_cpc"] is not None) for k in b["breakdown"]["keywords"])
    assert b["breakdown"]["vs_current"]["current_budget"] == 3000 and b["recomputed_from"].startswith("stored")
    with session_scope() as db:
        assert db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).count() == n_before  # nothing saved
