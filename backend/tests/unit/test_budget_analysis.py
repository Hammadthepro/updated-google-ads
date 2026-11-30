"""Budget analysis after drafting: from the selected keywords' measured metrics only; provisional when they are missing; ranges, not
guarantees; capped by the client's limit."""
from __future__ import annotations

from app.services import budget_analysis as B

CVR = (0.04, 0.08, 0.12)


def _draft(*groups):
    return {"campaign_name": "C", "ad_groups": [{"name": n, "keywords": [{"text": t, "match_type": "PHRASE"} for t in ts]} for n, ts in groups]}


def _row(k, vol=None, cpc=None, hi=None, lo=None, src="dataforseo:google_ads_search_volume"):
    return {"keyword": k, "avg_monthly_searches": vol, "cpc": cpc, "high_top_of_page_bid_micros": hi, "low_top_of_page_bid_micros": lo,
            "metric_source": src if vol is not None else "not measured", "retrieved_at": "2026-11-20T10:00:00Z", "competition": "HIGH"}


def test_uses_only_the_keywords_selected_into_the_draft_with_their_measured_values():
    table = [_row("drain cleaning", 1000, 5.0), _row("drain cleaning cost", 500, 3.0), _row("plumber jobs", 9000, 1.0)]
    a = B.analyse(draft=_draft(("Drain", ["drain cleaning", "drain cleaning cost"])), table=table, cvr_range=CVR, cvr_basis="assumption",
                  weekly_target=0, budget_limit=None, supplied_budget=None)
    assert [r["keyword"] for r in a["keywords"]] == ["drain cleaning", "drain cleaning cost"]  # 'plumber jobs' was not selected
    assert a["monthly_searches"] == 1500 and {k: a["coverage"][k] for k in ("selected", "measured_volume", "measured_cpc", "measured_share")} == \
        {"selected": 2, "measured_volume": 2, "measured_cpc": 2, "measured_share": 1.0}
    assert all(k["usable_for_forecast"] for k in a["coverage"]["keywords"])  # which selected keywords carry measurement coverage
    assert a["average_cpc"] == round((5 * 1000 + 3 * 500) / 1500, 2) and "measured CPC" in a["average_cpc_basis"]
    assert a["click_opportunity"]["expected"] == 75 and a["ctr_assumption"]["basis"].startswith("assumption")
    assert a["recommended_monthly_budget"] == 350.0 and a["recommended_daily_budget"] == round(350 / 30.4, 2)  # 75 clicks × $4.33 → $325 ↑ $350
    assert not a["provisional"] and a["sources"] == ["dataforseo:google_ads_search_volume"]
    assert "These are the 2 keywords selected" in a["explanation"] and "recommended budget is $350/month" in a["explanation"]


def test_goal_driven_budget_is_limited_by_traffic_and_capped_by_the_client_limit():
    table = [_row(f"kw {i}", 2000, 4.0) for i in range(5)]
    d = _draft(("G", [f"kw {i}" for i in range(5)]))
    a = B.analyse(draft=d, table=table, cvr_range=CVR, cvr_basis="x", weekly_target=5, budget_limit=None, supplied_budget=None)
    # 5/week × 4.345 = 21.7 leads ÷ 8% = 272 clicks × $4 = $1,086 (< $2,000 opportunity) → $1,100
    assert a["budget_for_goal"] == round(5 * 4.345 / 0.08 * 4.0, 2) and a["recommended_monthly_budget"] == 1100.0
    assert a["estimates"]["weekly_conversions"]["low"] < 5 < a["estimates"]["weekly_conversions"]["high"]
    assert a["estimates"]["cost_per_conversion"]["expected"] == round(1100 / round(1100 / 4.0 * 0.08, 1), 2)
    capped = B.analyse(draft=d, table=table, cvr_range=CVR, cvr_basis="x", weekly_target=5, budget_limit=800, supplied_budget=None)
    assert capped["recommended_monthly_budget"] == 800 and capped["capped_by_limit"] and any("limit" in n for n in capped["notes"])
    thin = B.analyse(draft=_draft(("G", ["kw 0"])), table=table[:1], cvr_range=CVR, cvr_basis="x", weekly_target=20, budget_limit=None, supplied_budget=None)
    assert thin["recommended_monthly_budget"] == 400.0 and any("more clicks than" in n for n in thin["notes"])


def test_unmeasured_keywords_are_never_given_values_and_make_the_recommendation_provisional():
    table = [_row("a", 300, 2.0)] + [_row(x) for x in "bcde"]
    a = B.analyse(draft=_draft(("G", list("abcde"))), table=table, cvr_range=CVR, cvr_basis="x", weekly_target=2, budget_limit=None, supplied_budget=None)
    unmeasured = [r for r in a["keywords"] if r["keyword"] != "a"]
    assert all(r["avg_monthly_searches"] is None and r["cpc"] is None and not r["measured"] for r in unmeasured)
    assert a["provisional"] and a["confidence"] == "low" and "Only 1 of 5" in a["provisional_reasons"][0] and "PROVISIONAL" in a["explanation"]
    none = B.analyse(draft=_draft(("G", ["x", "y"])), table=[], cvr_range=CVR, cvr_basis="x", weekly_target=2, budget_limit=None, supplied_budget=None)
    assert none["provisional"] and none["recommended_monthly_budget"] is None and none["estimates"] == {}
    assert none["forecast_status"] == "unavailable" and any("0 of the 2 selected keywords has a usable CPC" in r for r in none["provisional_reasons"])


def test_bid_range_midpoint_is_used_when_only_bids_are_measured_and_history_replaces_cpc():
    r = B.keyword_cpc({"high_top_of_page_bid_micros": 6_000_000, "low_top_of_page_bid_micros": 2_000_000})
    assert r == (4.0, "top_of_page_bid_range") and B.keyword_cpc(None) == (None, "not_measured")
    a = B.analyse(draft=_draft(("G", ["a"])), table=[_row("a", 100, 9.0)], cvr_range=CVR, cvr_basis="x", weekly_target=0, budget_limit=None,
                  supplied_budget=None, history={"clicks": 400, "cost": 1200.0, "conversions": 20})
    assert a["average_cpc"] == 3.0 and a["history_used"] and "history" in a["average_cpc_basis"]


def test_us_wide_volumes_are_context_not_demand_in_a_new_york_campaign():
    table = [{**_row("a", 1000, 4.0), "planner_location": "United States"}, {**_row("b", 200, 3.0), "planner_location": "New York,New York,United States"}]
    a = B.analyse(draft=_draft(("G", ["a", "b"])), table=table, cvr_range=CVR, cvr_basis="x", weekly_target=2, budget_limit=None,
                  supplied_budget=None, targeting="New York, NY")
    scope = {k["keyword"]: k["volume_scope"] for k in a["coverage"]["keywords"]}
    assert scope == {"a": "national", "b": "target_area"}
    assert a["monthly_searches"] == 200 and a["national_context"]["monthly_searches"] == 1000  # never added to New York demand


def test_missing_cpc_keeps_a_keyword_in_the_campaign_but_out_of_the_forecast():
    table = [{**_row("a", 500, 4.0), "selection_status": "eligible"},
             {**_row("b", 300), "selection_status": "eligible"},  # volume measured, no historical CPC and no bids returned
             {**_row("c"), "selection_status": "eligible"}]       # nothing measured
    a = B.analyse(draft=_draft(("G", ["a", "b", "c"])), table=table, cvr_range=CVR, cvr_basis="x", weekly_target=2, budget_limit=None, supplied_budget=1500)
    by = {k["keyword"]: k for k in a["breakdown"]["keywords"]}
    assert all(k["campaign_eligibility"] == "eligible" for k in by.values())  # campaign eligibility is independent
    assert by["a"]["included"] and not by["b"]["included"] and not by["c"]["included"]
    assert "not in the forecast" in by["b"]["excluded_reason"] and by["c"]["excluded_reason"] == "no measured search volume"
    assert by["b"]["spend_contribution"] is None and by["b"]["historical_avg_cpc"] is None and by["b"]["planning_cpc"] is None  # nothing invented
    assert a["breakdown"]["forecast_keywords"] == ["a"]  # exactly which keywords the calculation used
