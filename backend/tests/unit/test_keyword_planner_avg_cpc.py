"""Keyword Planner historical average CPC (average_cpc_micros), traced from Google's response to the report, and re-classification of
stored keyword research. Uses the real google-ads v26 protobuf messages (the client runs with use_proto_plus=False)."""
from __future__ import annotations

from types import SimpleNamespace

from google.ads.googleads.v26.common.types import keyword_plan_common as kpc
from google.ads.googleads.v26.services.types import keyword_plan_idea_service as kpis

from app.adapters.keyword_research import GoogleKeywordPlannerAdapter, idea_row
from app.services import audits, budget_analysis, keyword_classify, research_appendix

PB = kpc.KeywordPlanHistoricalMetrics.pb()


def _row(text, **metrics):
    return idea_row(text, PB(**metrics), retrieved_at="2026-11-24T07:59:19", location=["geoTargetConstants/2840"],
                    language="languageConstants/1000", network="GOOGLE_SEARCH", seeds=["ai"])


def test_average_cpc_is_read_only_when_google_returns_it_and_competition_is_a_name():
    omitted = _row("artificial learning", avg_monthly_searches=246000, competition=2, low_top_of_page_bid_micros=2_140_000,
                   high_top_of_page_bid_micros=8_230_000)
    assert omitted["average_cpc_micros"] is None and omitted["cpc"] is None  # absent: never 0, never "$0.00"
    assert "average_cpc_micros" in omitted["metrics_unavailable"] and omitted["competition"] == "LOW"  # not "2"
    returned = _row("ai development company", avg_monthly_searches=1900, competition=4, average_cpc_micros=12_340_000)
    assert returned["cpc"] == 12.34 and returned["cpc_kind"] == "historical_average_cpc" and returned["competition"] == "HIGH"
    assert _row("x")["avg_monthly_searches"] is None  # an empty message reads as "not returned", not zero searches


def test_the_request_asks_for_the_historical_average_cpc():
    sent = {}

    class Svc:
        def generate_keyword_ideas(self, request):
            sent["req"] = request
            return [SimpleNamespace(text="ai development company", keyword_idea_metrics=PB(avg_monthly_searches=10, average_cpc_micros=5_000_000))]
    client = SimpleNamespace(get_service=lambda name: Svc(), get_type=lambda name: kpis.GenerateKeywordIdeasRequest.pb()(),
                             enums=SimpleNamespace(KeywordPlanNetworkEnum=SimpleNamespace(GOOGLE_SEARCH=2)))
    ads = SimpleNamespace(_factory=True, client=lambda login=None: client, _read=lambda fn: fn(), _login_for=lambda cid: "")
    rows = GoogleKeywordPlannerAdapter(ads).generate_ideas("5119855491", ["ai development"])
    assert sent["req"].historical_metrics_options.include_average_cpc is True
    assert rows[0]["cpc"] == 5.0


def test_report_and_budget_distinguish_historical_cpc_bid_estimates_and_planning_cpc():
    kp = {"available": True, "average_cpc": {"requested": True}}
    with_cpc = {**_row("ai development company", avg_monthly_searches=1900, average_cpc_micros=12_340_000), "metrics": {}}
    without = {**_row("ai consulting firm", avg_monthly_searches=500, low_top_of_page_bid_micros=2_000_000, high_top_of_page_bid_micros=6_000_000),
               "metrics": {}}
    out = research_appendix._keywords({"keywords": [with_cpc, without], "keyword_planner": kp}, {}, "New York, NY")
    rows = {r["keyword"]: r for r in out["rows"]}
    assert rows["ai development company"]["avg_cpc"] == 12.34 and "historical average CPC" in rows["ai development company"]["avg_cpc_kind"]
    w = rows["ai consulting firm"]
    assert w["avg_cpc"] is None and w["avg_cpc_note"].startswith("Not returned: Google gave no historical average CPC")
    assert w["planning_cpc"] == 4.0 and "NOT an observed CPC" in w["planning_cpc_basis"]
    assert out["average_cpc"] == {**out["average_cpc"], "requested": True, "returned": 1, "keywords": 2}
    sel = budget_analysis.selected_keywords({"ad_groups": [{"name": "AI", "keywords": [{"text": "ai development company", "match_type": "EXACT"},
                                                                                         {"text": "ai consulting firm", "match_type": "EXACT"}]}]},
                                            [with_cpc, without])
    by = {r["keyword"]: r for r in sel}
    assert by["ai development company"]["historical_avg_cpc"] == 12.34 and "Keyword Planner (average_cpc_micros)" in by["ai development company"]["planning_cpc_derivation"]
    assert by["ai consulting firm"]["historical_avg_cpc"] is None and "NOT an observed average CPC" in by["ai consulting firm"]["planning_cpc_derivation"]


def test_stored_research_from_an_older_classifier_is_reclassified_when_reused():
    def row(k):
        return {"keyword": k, "label": "GENERIC", "service": None, "ad_group": "Generic", "avg_monthly_searches": 246000, "selected": True,
                "affordable": True, "metrics": {}, "selection_status": "eligible", "keyword_class": "high_intent_commercial"}
    stored = {"keywords": [row("artificial learning"), row("and machine learning"), row("ai development company")]}  # no version: old
    inputs = {"names": ["AI & Machine Learning Development", "Custom Software Development"], "brand": [], "competitors": [], "excluded": [],
              "area_ctx": {"city": "New York", "service_areas": [], "address": "420 Lexington Ave, New York, NY", "states": []}}
    assert audits.reclassify(stored, inputs) is True
    st = {t["keyword"]: t["selection_status"] for t in stored["keywords"]}
    assert st == {"artificial learning": "research_only", "and machine learning": "rejected", "ai development company": "eligible"}
    assert stored["classifier_version"] == keyword_classify.VERSION and stored["reclassified"]["changed"] == 2
    assert stored["clusters"] == {"Generic": ["ai development company"]}
    assert audits.reclassify(stored, inputs) is False  # current version: left alone
