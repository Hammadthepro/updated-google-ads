"""FMD Cabinets: the team could not see how $1,500 -> $4,500 and 2.3 leads/week were calculated. Every figure is now traceable per
keyword and ad group, Keyword Planner bids are never called an average CPC, and the split is by evidence, not 20% each."""
from app.services import budget_analysis as ba

DRAFT = {"ad_groups": [
    {"name": "Kitchen Cabinets", "keywords": [{"text": "kitchen cabinets anaheim", "match_type": "EXACT"},
                                              {"text": "kitchen cabinets anaheim", "match_type": "PHRASE"},
                                              {"text": "custom kitchen cabinets", "match_type": "PHRASE"}]},
    {"name": "Bathroom Vanities", "keywords": [{"text": "bathroom vanity store", "match_type": "PHRASE"}]},
    {"name": "Cabinet Refacing", "keywords": [{"text": "cabinet refacing near me", "match_type": "PHRASE"}]}]}
TABLE = [
    {"keyword": "kitchen cabinets anaheim", "avg_monthly_searches": 880, "low_top_of_page_bid_micros": 2_000_000, "high_top_of_page_bid_micros": 6_000_000,
     "competition": "HIGH", "keyword_class": "local_service", "metric_source": "keyword_planner", "planner_location": ["geoTargetConstants/1013962"],
     "planner_language": "languageConstants/1000", "retrieved_at": "2026-11-20T10:00:00Z"},
    {"keyword": "custom kitchen cabinets", "avg_monthly_searches": 1300, "cpc": 3.1, "keyword_class": "high_intent_commercial",
     "metrics": {"avg_monthly_searches": {"source": "dataforseo:search_volume", "location": "Anaheim,California,United States", "language": "en"}}},
    {"keyword": "bathroom vanity store", "avg_monthly_searches": 210, "cpc": 1.9, "keyword_class": "transactional"},
    {"keyword": "cabinet refacing near me", "avg_monthly_searches": None}]


def _run(**kw):
    return ba.analyse(draft=DRAFT, table=TABLE, cvr_range=(0.03, 0.06, 0.10), cvr_basis="planning assumption", weekly_target=7,
                      budget_limit=None, supplied_budget=1500, **kw)


def test_every_keyword_shows_its_inputs_derivation_and_contribution():
    b = _run()["breakdown"]
    k = {x["keyword"]: x for x in b["keywords"]}
    kp = k["kitchen cabinets anaheim"]
    assert kp["planning_cpc"] == 4.0 and "top-of-page bid range" in kp["planning_cpc_derivation"] and "NOT an observed average CPC" in kp["planning_cpc_derivation"]
    assert kp["historical_avg_cpc"] is None and kp["match_types"] == ["EXACT", "PHRASE"] and kp["geo"] and kp["language"]
    assert kp["forecast_clicks"] == round(880 * 0.05, 1) and kp["spend_contribution"] == round(880 * 0.05 * 4.0, 2) and kp["included"]
    assert "DataForSEO" in k["custom kitchen cabinets"]["planning_cpc_derivation"] and k["custom kitchen cabinets"]["geo"].startswith("Anaheim")
    assert not k["cabinet refacing near me"]["included"] and k["cabinet refacing near me"]["excluded_reason"] == "no measured search volume"


def test_ad_groups_formulas_scenarios_and_the_current_budget_are_explained():
    a = _run()
    b = a["breakdown"]
    g = {x["ad_group"]: x for x in b["ad_groups"]}
    assert g["Kitchen Cabinets"]["search_demand"] == 2180 and g["Kitchen Cabinets"]["planning_cpc_range"] == [3.1, 4.0]
    assert g["Cabinet Refacing"]["keywords_in_model"] == 0 and g["Cabinet Refacing"]["confidence"] == "low"
    pct = {x["ad_group"]: x["percent"] for x in a["allocation"]}
    assert pct["Kitchen Cabinets"] > pct["Bathroom Vanities"] > 0 and len(set(pct.values())) > 1  # never an equal split
    assert abs(sum(pct.values()) - 100) < 0.2 and "test share" in a["allocation"][2]["basis"]
    assert any("Leads = clicks bought" in f for f in b["formulas"]) and any("Daily budget" in f for f in b["formulas"])
    s = b["scenarios"]
    assert s["low"]["budget_for_target"] > s["base"]["budget_for_target"] > s["high"]["budget_for_target"]
    vs = b["vs_current"]
    assert vs["current_budget"] == 1500 and vs["current_leads_per_week"] < 7 and "clicks/month" in vs["explanation"]
    assert vs["clicks_needed_for_target"] == round(7 * ba.WEEKS_PER_MONTH / 0.06)


def test_no_measured_data_gives_an_equal_split_that_says_so():
    alloc = ba.allocate(DRAFT, [{"keyword": "x", "avg_monthly_searches": None}])
    assert all("no measured basis" in a["basis"] for a in alloc)
