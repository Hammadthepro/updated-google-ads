"""Cross-industry pipeline invariants (local services, B2B software, e-commerce, veterinary) and the keyword MEASUREMENT layer.

These are not client-specific cases: every industry runs the same pipeline and must satisfy the same contracts —
  * the keywords in the draft are measured (Keyword Planner historical metrics) in the campaign's measurement geography, separately from
    idea generation, and missing metrics stay missing (never zero, never invented);
  * every measurement carries a readable location and its scope relative to the targeting (national volumes are never local demand);
  * the budget analysis covers exactly the drafted keywords, and the stored and recomputed analyses reconcile;
  * no job-seeking / DIY-educational keyword enters a campaign;
  * a research question is answered only when its required evidence exists.
"""
from __future__ import annotations

import pytest
from google.ads.googleads.v26.services.types import keyword_plan_idea_service as kpis

from app.adapters import registry
from app.adapters.keyword_research import GoogleKeywordPlannerAdapter
from app.db.session import session_scope
from app.models import Audit, CampaignPlan, FeasibilityResult
from app.services import budget_analysis, keyword_classify, keyword_measurement
from tests.conftest import ADMIN, Api, inject

LOCAL = ("1 Main St, Columbus, OH")
INDUSTRIES = {
    "local_services": {"business_type": "home_services", "website_url": "https://www.northsideplumbing.example/", "address": LOCAL,
                       "services": [{"name": "Drain Cleaning", "landing_page_url": "https://www.northsideplumbing.example/drain-cleaning"}]},
    "b2b_software": {"business_type": "software_development", "website_url": "https://www.softwaredeveloperspro.example/",
                     "address": "350 Fifth Ave, New York, NY 10118",
                     "services": [{"name": "Custom Software Development",
                                   "landing_page_url": "https://www.softwaredeveloperspro.example/services/custom-software-development"},
                                  {"name": "Cloud DevOps", "landing_page_url": "https://www.softwaredeveloperspro.example/services/cloud-devops"}]},
    "ecommerce": {"business_type": "ecommerce", "website_url": "https://www.cleanleash.example/", "address": "88 Market St, Austin, TX",
                  "lead_form_url": "https://www.cleanleash.example/contact",
                  "services": [{"name": "Self Cleaning Leash", "landing_page_url": "https://www.cleanleash.example/products/self-cleaning-leash"}]},
    "veterinary": {"business_type": "veterinary", "website_url": "https://www.northsideplumbing.example/", "address": "40 Elm St, Dayton, OH",
                   "verified_claims": [], "services": [{"name": "Pet Dental Cleaning",
                                                        "landing_page_url": "https://www.northsideplumbing.example/drain-cleaning"}]},
}
BAD_INTENT = (" jobs", " job ", "salary", "career", " course", "training", "how to", "diy ")


_CREATED: list[str] = []


@pytest.fixture(autouse=True)
def _release_websites():
    """The app allows one client per website: after each test the borrowed regression sites are released, so other tests that onboard
    the same sites are unaffected (the tasks, plans and research stay)."""
    yield
    from app.models import Business
    with session_scope() as db:
        for bid in _CREATED:
            b = db.get(Business, bid)
            if b is not None:
                b.website_url = f"https://x-industry-{bid[:8]}.invalid/"
    _CREATED.clear()


def _setup(admin, industry: str):
    spec = INDUSTRIES[industry]
    c = admin.post("/clients", {"name": f"X-Industry {industry}", "owner_contact": "o@x.example"}).json()["id"]
    base = {"name": f"X-Industry {industry}", "phone": "(555) 201-4400", "verified_claims": ["Licensed & Insured"], **spec}
    r = admin.post(f"/clients/{c}/businesses", base)
    assert r.status_code in (200, 201), r.text
    b = r.json()["id"]
    _CREATED.append(b)
    acct = next(a for a in admin.post("/ads-accounts/discover").json() if a["customer_id"] == "1110000004")
    assert admin.post(f"/ads-accounts/{acct['id']}/link", {"client_id": c}).status_code == 200
    return c, b


@pytest.mark.parametrize("industry", list(INDUSTRIES))
def test_every_industry_gets_measured_reconciled_and_intent_clean_campaigns(industry):
    admin = Api(ADMIN)
    c, b = _setup(admin, industry)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"monthly_budget": 1500, "weekly_target": 3}}).json()
    assert t["status"] in ("AWAITING_APPROVAL", "VALIDATION_FAILED"), (industry, t["status"], t["error"])
    with session_scope() as db:
        plan = db.get(CampaignPlan, t["plan_id"])
        kw = db.query(Audit).filter(Audit.task_id == t["id"], Audit.audit_type == "KEYWORD").order_by(Audit.created_at.desc()).first().result
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        draft_kws = {k["text"].lower() for g in plan.draft["ad_groups"] for k in g["keywords"]}
        an = fr.summary["post_draft"]
    # measurement geography: the campaign's own area (the business address), resolved — never silently national
    geo = kw["measurement_geo"]
    assert geo["scope"] == "target_area" and geo["labels"] and not any(x.startswith("geoTargetConstants/") for x in geo["labels"])
    # the drafted keywords were measured as a separate step, with an auditable report
    fm = kw["final_measurement"]
    assert fm["operation"] == "GenerateKeywordHistoricalMetrics" and fm["draft_keywords"] == len(draft_kws)
    assert {r["keyword"] for r in an["keywords"]} == draft_kws  # the budget is built from exactly the final keywords
    for r in an["keywords"]:
        if r["avg_monthly_searches"] is not None:
            assert r["geo"] and not r["geo"].startswith("geoTargetConstants/"), r  # readable location on every measurement
        if r["planning_cpc"] is not None:  # never an invented CPC: a historical CPC or a bid-derived estimate, labelled
            assert r["historical_avg_cpc"] is not None or r["high_top_of_page_bid"] is not None, r
        assert not any(b in f" {r['keyword']} " for b in BAD_INTENT), r["keyword"]  # no job-seeking / educational keyword in a campaign
    research = {x["keyword"]: x for x in kw["keywords"]}
    for k in draft_kws:
        row = research[k]
        assert row.get("keyword_class") not in keyword_classify.REJECTED_CLASSES, (k, row.get("keyword_class"))
        if row["avg_monthly_searches"] is None:  # missing, with the reason — never 0
            assert row.get("measurement_attempt") or row.get("unmeasured_reason"), row
    # stored and recomputed analyses agree (the enriched research is what was stored)
    api = admin.get(f"/tasks/{t['id']}/budget-breakdown").json()
    assert api["reconciliation"]["same"] is True, api["reconciliation"]
    # the research-question contract: demand is answered only by measured volume
    app = admin.get(f"/plans/{t['plan_id']}/appendix").json()
    q = {x["key"]: x for x in (app.get("evidence_summary") or app.get("appendix", {}).get("evidence_summary") or {}).get("questions", [])}
    if q:
        measured = [x for x in app.get("keywords", app.get("appendix", {}).get("keywords", {})).get("rows", [])
                    if (x["in_plan"] or x["selected_by_research"]) and x["search_volume"] is not None]
        assert (q["demand"]["status"] == "Answered") == bool(measured), q["demand"]


def test_missing_metrics_and_provider_failure_never_become_numbers():
    """Google returns nothing for a keyword -> "not returned" (missing, not zero); a provider failure leaves the rows as they were and is
    reported; the same area is never asked twice."""
    geo = {"location_ids": ["geoTargetConstants/1012345"], "labels": ["Columbus, Ohio, United States"], "scope": "target_area"}
    rows = {"drain cleaning columbus": {"keyword": "drain cleaning columbus", "avg_monthly_searches": None},
            "zzz rare drain term": {"keyword": "zzz rare drain term", "avg_monthly_searches": None}}
    rep = keyword_measurement.enrich(rows, "1110000004", geo, table=True, purpose="test")
    hit, miss = rows["drain cleaning columbus"], rows["zzz rare drain term"]
    assert rep["requested"] == 2 and rep["returned"] == 1 and rep["not_returned"] == 1
    assert hit["avg_monthly_searches"] > 0 and hit["measurement_scope"] == "target_area" and hit["location_names"] == geo["labels"]
    assert hit["metrics"]["avg_monthly_searches"]["operation"] == "GenerateKeywordHistoricalMetrics" and hit["forecast_eligible"]
    assert miss["avg_monthly_searches"] is None and miss["measurement_attempt"]["result"] == "not returned"
    assert "missing, not zero" in miss["unmeasured_reason"]
    again = keyword_measurement.enrich(rows, "1110000004", geo, table=True, purpose="test")
    assert again["requested"] == 0  # already asked for this area
    inject("keyword_research", "permission_denied", method="historical_metrics", times=1)
    fresh = {"water heater repair": {"keyword": "water heater repair", "avg_monthly_searches": None}}
    rep = keyword_measurement.enrich(fresh, "1110000004", geo, table=True, purpose="test")
    assert rep["error"] and fresh["water heater repair"]["avg_monthly_searches"] is None and "measurement_attempt" not in fresh["water heater repair"]


def test_measurement_scope_decides_what_counts_as_local_demand():
    """The old contract stored raw geo target constants ("geoTargetConstants/2840"), which the budget could not read as national. Now the
    scope is recorded at measurement time; older rows are still read correctly."""
    draft = {"ad_groups": [{"name": "Drains", "keywords": [{"text": "drain cleaning", "match_type": "EXACT"},
                                                           {"text": "drain cleaning near me", "match_type": "PHRASE"}]}]}
    table = [{"keyword": "drain cleaning", "avg_monthly_searches": 1000, "cpc": 5.0, "planner_location": ["geoTargetConstants/2840"]},
             {"keyword": "drain cleaning near me", "avg_monthly_searches": 90, "cpc": 6.0, "planner_location": ["geoTargetConstants/1012345"],
              "location_names": ["Columbus, Ohio, United States"], "measurement_scope": "target_area"}]
    rows = {r["keyword"]: r for r in budget_analysis.selected_keywords(draft, table)}
    assert rows["drain cleaning"]["geo"] == "United States"  # was the raw resource name
    a = budget_analysis.analyse(draft=draft, table=table, cvr_range=(0.03, 0.06, 0.1), cvr_basis="x", weekly_target=2, budget_limit=None,
                                supplied_budget=1500, targeting="Columbus, OH")
    by = {r["keyword"]: r for r in a["keywords"]}
    assert by["drain cleaning"]["demand_scope"] == "national" and by["drain cleaning near me"]["demand_scope"] == "target_area"
    assert a["coverage"]["measured_volume"] == 1  # only the target-area volume is local demand


def test_research_geo_resolves_targeted_areas_and_labels_national_fallback():
    from types import SimpleNamespace
    biz = SimpleNamespace(address="1 Main St, Columbus, OH", default_radius_miles=20, targeting_mode="AREAS",
                          service_areas=[{"label": "Dublin, OH", "city": "Dublin", "state": "OH"}, {"label": "Nowhere, OH", "city": "Nowhere", "state": "OH"}],
                          zip_codes=[])
    g = keyword_measurement.research_geo(biz, {})
    assert g["scope"] == "target_area" and g["labels"] == ["Dublin, OH,United States"] and g["unresolved"] == ["Nowhere, OH"]
    none = keyword_measurement.research_geo(SimpleNamespace(address="", default_radius_miles=None, targeting_mode=None, service_areas=[], zip_codes=[]), {})
    assert none["scope"] == "national" and none["labels"] == ["United States"] and "labelled" in none["note"]


def test_real_v26_historical_metrics_request_and_response():
    """GenerateKeywordHistoricalMetrics against the real v26 protobuf types: the request carries the keywords, geography, language and the
    average-CPC option; a result without metrics stays missing; close variants map to the measured result."""
    sent = {}
    resp = kpis.GenerateKeywordHistoricalMetricsResponse.pb()()
    a = resp.results.add()
    a.text, a.keyword_metrics.avg_monthly_searches, a.keyword_metrics.average_cpc_micros = "dog leash", 880, 1_250_000
    a.keyword_metrics.high_top_of_page_bid_micros = 2_000_000
    a.close_variants.append("dog leashes")
    b = resp.results.add()
    b.text = "zzz leash"  # Google returned the keyword without metrics

    class Svc:
        def generate_keyword_historical_metrics(self, request):
            sent["req"] = request
            return resp

    class Enums:
        class KeywordPlanNetworkEnum:
            GOOGLE_SEARCH = 2

    client = type("C", (), {"get_service": lambda self, n: Svc(), "get_type": lambda self, n: getattr(kpis, n).pb()(), "enums": Enums})()
    ads = type("A", (), {"_factory": True, "client": lambda self, login=None: client, "_read": lambda self, fn: fn()})()
    out = GoogleKeywordPlannerAdapter(ads).historical_metrics("1110000004", ["dog leash", "dog leashes", "zzz leash"],
                                                              location_ids=["geoTargetConstants/1026201"])
    req = sent["req"]
    assert list(req.keywords) == ["dog leash", "dog leashes", "zzz leash"] and list(req.geo_target_constants) == ["geoTargetConstants/1026201"]
    assert req.historical_metrics_options.include_average_cpc is True and req.language == "languageConstants/1000"
    rows = {r["keyword"]: r for r in out}
    assert rows["dog leash"]["avg_monthly_searches"] == 880 and rows["dog leash"]["cpc"] == 1.25 and rows["dog leash"]["close_variants"] == ["dog leashes"]
    assert rows["zzz leash"]["avg_monthly_searches"] is None and rows["zzz leash"]["cpc"] is None  # absent, not zero
    # the close variant is measured through its group
    geo = {"location_ids": ["geoTargetConstants/1026201"], "labels": ["Austin, Texas, United States"], "scope": "target_area"}
    real = registry.get("keyword_research")
    target = {"dog leashes": {"keyword": "dog leashes", "avg_monthly_searches": None}}
    try:
        registry._overrides["keyword_research"] = type("K", (), {"historical_metrics": lambda self, *a, **k: out})()  # type: ignore[attr-defined]
        keyword_measurement.enrich(target, "1110000004", geo, table=False, purpose="test")
    finally:
        registry._overrides.pop("keyword_research", None)  # type: ignore[attr-defined]
    assert target["dog leashes"]["avg_monthly_searches"] == 880 and target["dog leashes"]["measurement_attempt"]["measured_as"] == "dog leash"
    assert real is not None
