"""Budget analysis of a FINISHED campaign draft (runs after drafting, before the AI review and approval).

The recommendation is built from the keywords actually selected into the draft and their measured metrics, not from the research list:

    selected keywords  →  measured monthly searches and CPC (per keyword, with source and retrieval time)
                       →  click opportunity  (searches × expected click-through rate: an ASSUMPTION, shown as a range)
                       →  budget needed for the weekly goal  (goal ÷ conversion-rate assumption × average CPC)
                       →  recommended monthly and daily budget, capped by the opportunity and by the client's budget limit
                       →  estimated conversions and cost per conversion as RANGES (estimates, never guarantees)

Nothing is invented: a keyword without a measured value shows it as not measured. When too few of the selected keywords are measured
(or no CPC is measured at all), the recommendation is PROVISIONAL and says why. When NO selected keyword has a measured metric (and no
account history exists), there is no forecast at all: forecast_status "unavailable" ("Forecast unavailable — research incomplete"),
with the provider failures that caused it; no budget, clicks, conversions or cost per lead are computed from assumptions alone.
Keywords that the campaign's structure checks exclude (blocked by one of its own negatives) are not counted. The team accepts it (by approving the version) or changes
the budget (a new version through the plan editor) before anything is published.
"""
from __future__ import annotations

import math

from app.services.currency import cs as _cs
from app.core.util import normalize_term

WEEKS_PER_MONTH = 4.345
DAYS_PER_MONTH = 30.4
DEFAULT_CTR = (0.03, 0.05, 0.08)  # (low, expected, high) expected click-through rate on the searches: an assumption, configurable


def _f(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def keyword_cpc(row: dict | None) -> tuple[float | None, str]:
    """Measured average CPC of one keyword: the measured CPC, else the midpoint of the measured top-of-page bid range. Never estimated."""
    if not row:
        return None, "not_measured"
    cpc = _f(row.get("cpc"))
    if cpc and cpc > 0:
        return round(cpc, 2), "measured_cpc"
    lo, hi = _f(row.get("low_top_of_page_bid_micros")), _f(row.get("high_top_of_page_bid_micros"))
    if hi:
        return round(((lo or hi) + hi) / 2 / 1e6, 2), "top_of_page_bid_range"
    return None, "not_measured"


def geo_label(r: dict | None) -> str | None:
    """Where a row's metrics were measured, readable: its recorded location names, else Google geo target constants mapped to names
    (older research stored only "geoTargetConstants/2840"), else the recorded text."""
    if not r:
        return None
    if r.get("location_names"):
        return ", ".join(r["location_names"])
    loc = r.get("planner_location")
    if isinstance(loc, list):
        from app.adapters.keyword_research import GEO_NAMES
        return ", ".join(GEO_NAMES.get(x, x) for x in loc) or None
    return loc


def selected_keywords(draft: dict, table: list[dict]) -> list[dict]:
    """One row per unique keyword in the draft, joined to its research row (measured values, source, retrieval time)."""
    research = {normalize_term(r.get("keyword", "")): r for r in table or []}
    groups = draft.get("ad_groups") or ([draft] if "keywords" in draft else [])
    out: dict[str, dict] = {}
    for g in groups:
        for k in g.get("keywords", []):
            t = normalize_term(k.get("text", ""))
            if not t:
                continue
            if t in out:
                out[t]["match_types"] = sorted({*out[t]["match_types"], k.get("match_type", "")})
                continue
            r = research.get(t)
            cpc, cpc_basis = keyword_cpc(r)
            vol = _f((r or {}).get("avg_monthly_searches"))
            m_vol = ((r or {}).get("metrics") or {}).get("avg_monthly_searches") or {}
            lo_b = round(_f(r.get("low_top_of_page_bid_micros")) / 1e6, 2) if r and _f(r.get("low_top_of_page_bid_micros")) else None
            hi_b = round(_f(r.get("high_top_of_page_bid_micros")) / 1e6, 2) if r and _f(r.get("high_top_of_page_bid_micros")) else None
            src = str((m_vol.get("source") or (r or {}).get("metric_source") or "")).lower()
            out[t] = {"keyword": t, "ad_group": g.get("name", ""), "match_types": [k.get("match_type", "")],
                      "avg_monthly_searches": int(vol) if vol is not None else None, "cpc": cpc, "cpc_basis": cpc_basis,
                      "planning_cpc": cpc, "planning_cpc_derivation": (
                          ("historical average CPC reported by Google Keyword Planner (average_cpc_micros)" if (r or {}).get("cpc_kind") == "historical_average_cpc" else
                           "average CPC estimate from Google Ads keyword data via DataForSEO" if "dataforseo" in src else
                           "average CPC estimate reported by the keyword source") if cpc_basis == "measured_cpc" else
                          f"midpoint of the Keyword Planner top-of-page bid range ({_cs()}{lo_b or hi_b:,.2f}–{_cs()}{hi_b:,.2f}); an estimate of what a "
                          "top-of-page click may cost, NOT an observed average CPC" if cpc_basis == "top_of_page_bid_range" else
                          "no CPC or bid estimate returned: not used in the budget"),
                      "historical_avg_cpc": cpc if (r or {}).get("cpc_kind") == "historical_average_cpc" else None,
                      "historical_note": ("Google Keyword Planner historical average CPC" if (r or {}).get("cpc_kind") == "historical_average_cpc" else
                                          "Google returned no historical average CPC for this keyword; no account history"),
                      "geo": geo_label(r) or (", ".join(m_vol["location"]) if isinstance(m_vol.get("location"), list) else m_vol.get("location")),
                      "measurement_scope": (r or {}).get("measurement_scope"), "language": (r or {}).get("planner_language") or m_vol.get("language"),
                      "intent": (r or {}).get("keyword_class") or (r or {}).get("intent"),
                      "competition": (r or {}).get("competition"), "competition_index": (r or {}).get("competition_index"),
                      "low_top_of_page_bid": round(_f(r.get("low_top_of_page_bid_micros")) / 1e6, 2) if r and _f(r.get("low_top_of_page_bid_micros")) else None,
                      "high_top_of_page_bid": round(_f(r.get("high_top_of_page_bid_micros")) / 1e6, 2) if r and _f(r.get("high_top_of_page_bid_micros")) else None,
                      "metric_source": (r or {}).get("metric_source") or ("research" if r else "not in keyword research"),
                      "retrieved_at": (r or {}).get("retrieved_at"), "measured": vol is not None,
                      "campaign_eligibility": (r or {}).get("selection_status") or ("in the plan" if r else "not in keyword research")}
    return list(out.values())


HIGH_INTENT = ("high_intent_commercial", "transactional", "local_service")


def allocate(draft: dict, table: list[dict], priorities: dict[str, float] | None = None) -> list[dict]:
    """Budget share per ad group from evidence, not an equal split: each group's expected spend potential (measured searches × expected
    CTR × planning CPC of its keywords), weighted by its share of high-intent keywords (0.8–1.2) and an optional business priority.
    Groups without any measured keyword share what is left equally and are labelled so; with no measured data at all the split is equal
    and says it has no measured basis."""
    rows = selected_keywords(draft, table)
    groups = [g.get("name", "") for g in (draft.get("ad_groups") or [])]
    if not groups:
        return []
    exp_ctr = DEFAULT_CTR[1]
    pot, intent = {}, {}
    for g in groups:
        rs = [r for r in rows if r["ad_group"] == g]
        pot[g] = sum((r["avg_monthly_searches"] or 0) * exp_ctr * (r["planning_cpc"] or 0) for r in rs if r["measured"] and r["planning_cpc"])
        intent[g] = (sum(1 for r in rs if r.get("intent") in HIGH_INTENT) / len(rs)) if rs else 0.0
    weight = {g: pot[g] * (0.8 + 0.4 * intent[g]) * float((priorities or {}).get(g, 1.0)) for g in groups}
    total = sum(weight.values())
    if total <= 0:
        share = round(100 / len(groups), 1)
        return [{"ad_group": g, "percent": share, "basis": "no measured search volume or CPC for any ad group: equal split (no measured basis)"}
                for g in groups]
    measured = [g for g in groups if weight[g] > 0]
    unmeasured = [g for g in groups if weight[g] <= 0]
    reserve = 10.0 * len(unmeasured) / len(groups) if unmeasured else 0.0  # a small test budget for groups with no measured data
    out = []
    for g in groups:
        if g in measured:
            pct = (100 - reserve) * weight[g] / total
            basis = (f"expected spend potential {pot[g]:,.0f}/month from measured demand and planning CPC; "
                     f"{intent[g]:.0%} high-intent keywords" + (f"; priority ×{(priorities or {}).get(g)}" if (priorities or {}).get(g) else ""))
        else:
            pct = reserve / len(unmeasured)
            basis = "no measured keyword in this group: a small test share until data exists"
        out.append({"ad_group": g, "percent": round(pct, 1), "basis": basis})
    diff = round(100 - sum(x["percent"] for x in out), 1)
    if out and diff:
        out[max(range(len(out)), key=lambda i: out[i]["percent"])]["percent"] = round(out[max(range(len(out)), key=lambda i: out[i]["percent"])]["percent"] + diff, 1)
    return out


def _breakdown(rows: list[dict], *, ctr: tuple, cvr: tuple, monthly: float | None, supplied: float | None, weekly_target: float,
               avg_cpc: float | None, allocation: list[dict]) -> dict:
    """Every number of the recommendation, traceable: per keyword, per ad group, the formulas, scenarios, and the current budget."""
    lo_ctr, ctr_e, hi_ctr = ctr
    lo_cvr, cvr_e, hi_cvr = cvr
    kws = []
    for r in rows:
        included = bool(r["measured"] and r["planning_cpc"])
        clicks = (r["avg_monthly_searches"] or 0) * ctr_e if included else None
        kws.append({**{k: r.get(k) for k in ("keyword", "ad_group", "match_types", "avg_monthly_searches", "competition", "low_top_of_page_bid",
                                              "high_top_of_page_bid", "historical_avg_cpc", "planning_cpc", "planning_cpc_derivation", "geo",
                                              "language", "metric_source", "retrieved_at", "intent", "campaign_eligibility")},
                    "addressable_share": ctr_e if included else None, "forecast_clicks": round(clicks, 1) if clicks is not None else None,
                    "spend_contribution": round(clicks * r["planning_cpc"], 2) if clicks is not None else None, "included": included,
                    "excluded_reason": None if included else ("no measured search volume" if not r["measured"] else
                                                              "no historical CPC or bid estimate returned: in the campaign, not in the forecast")})
    alloc = {a["ad_group"]: a for a in allocation}
    groups = []
    for g in dict.fromkeys(r["ad_group"] for r in rows):
        ks = [k for k in kws if k["ad_group"] == g]
        inc = [k for k in ks if k["included"]]
        clicks = sum(k["forecast_clicks"] for k in inc)
        spend = sum(k["spend_contribution"] for k in inc)
        cpcs = [k["planning_cpc"] for k in inc]
        a = alloc.get(g) or {}
        budget = round(monthly * a.get("percent", 0) / 100, 2) if monthly else None
        g_cpc = (spend / clicks) if clicks else None
        bought = (budget / g_cpc) if (budget and g_cpc) else None
        groups.append({"ad_group": g, "selected_keywords": len(ks), "keywords_in_model": len(inc),
                       "search_demand": sum(k["avg_monthly_searches"] or 0 for k in inc),
                       "planning_cpc_range": [min(cpcs), max(cpcs)] if cpcs else None, "planning_cpc_weighted": round(g_cpc, 2) if g_cpc else None,
                       "expected_clicks_available": round(clicks), "expected_spend_available": round(spend, 2),
                       "allocation_percent": a.get("percent"), "allocation_basis": a.get("basis"), "allocated_budget": budget,
                       "clicks_bought": round(bought) if bought else None,
                       "conversion_rate_assumption": {"low": lo_cvr, "base": cvr_e, "high": hi_cvr},
                       "expected_leads": {k: round(bought * c, 1) for k, c in (("low", lo_cvr), ("base", cvr_e), ("high", hi_cvr))} if bought else None,
                       "expected_cpl": {k: round(budget / (bought * c), 2) for k, c in (("low", hi_cvr), ("base", cvr_e), ("high", lo_cvr))} if bought else None,
                       "confidence": "low" if not inc else "medium" if len(inc) < max(3, len(ks) // 2) else "high",
                       "limitations": ([f"{len(ks) - len(inc)} keyword(s) without measured volume or CPC are not in the model"] if len(inc) < len(ks) else [])})
    leads_month = weekly_target * WEEKS_PER_MONTH if weekly_target else 0
    def buys(budget: float | None, cpc: float | None, c: float) -> float | None:
        return round(budget / cpc * c, 1) if (budget and cpc) else None
    scenarios = {}
    if avg_cpc:
        for name, (cpc_f, c) in {"low": (1.2, lo_cvr), "base": (1.0, cvr_e), "high": (0.85, hi_cvr)}.items():
            cpc = avg_cpc * cpc_f
            budget_for_goal = round(leads_month / c * cpc, 2) if leads_month else None
            scenarios[name] = {"planning_cpc": round(cpc, 2), "conversion_rate": c, "budget_for_target": budget_for_goal,
                               "leads_per_week_at_recommended": round(buys(monthly, cpc, c) / WEEKS_PER_MONTH, 1) if buys(monthly, cpc, c) else None,
                               "leads_per_week_at_current": round(buys(supplied, cpc, c) / WEEKS_PER_MONTH, 1) if buys(supplied, cpc, c) else None}
    formulas = [
        "Planning CPC (per keyword) = Google Ads keyword data average CPC estimate, else the midpoint of the Keyword Planner top-of-page bid range",
        f"Forecast clicks (per keyword) = monthly searches × addressable share ({ctr_e:.0%} expected click-through on the searches; assumption, "
        f"range {lo_ctr:.0%}–{hi_ctr:.0%})",
        "Spend the demand can absorb = Σ forecast clicks × planning CPC",
        f"Budget for the target = (weekly target × {WEEKS_PER_MONTH} weeks) ÷ conversion rate × average planning CPC",
        "Recommended monthly budget = the smaller of the two, rounded up to the next 50, capped at the client's limit",
        f"Daily budget = monthly ÷ {DAYS_PER_MONTH}",
        "Clicks bought = monthly budget ÷ average planning CPC",
        "Leads = clicks bought × conversion rate (low / base / high assumption)",
        "Cost per lead = monthly budget ÷ leads",
    ]
    vs = None
    if supplied and avg_cpc:
        cur_clicks = supplied / avg_cpc
        need_clicks = (leads_month / cvr_e) if leads_month else None
        vs = {"current_budget": supplied, "current_clicks": round(cur_clicks), "current_leads_per_week": round(cur_clicks * cvr_e / WEEKS_PER_MONTH, 1),
              "target_leads_per_week": weekly_target or None, "clicks_needed_for_target": round(need_clicks) if need_clicks else None,
              "recommended_budget": monthly,
              "explanation": (f"At {_cs()}{supplied:,.0f}/month and an average planning CPC of {_cs()}{avg_cpc:,.2f}, about {cur_clicks:,.0f} clicks/month are "
                              f"bought; at the {cvr_e:.0%} base conversion-rate assumption that is about {cur_clicks * cvr_e / WEEKS_PER_MONTH:,.1f} leads/week"
                              + (f" against a target of {weekly_target:g}/week, which needs about {need_clicks:,.0f} clicks/month "
                                 f"({_cs()}{need_clicks * avg_cpc:,.0f}/month at that CPC)" if need_clicks else "")
                              + (f". The recommendation of {_cs()}{monthly:,.0f}/month is the smaller of that and what the measured demand can absorb."
                                 if monthly else ". No recommendation could be computed."))}
    within = _within_budget(groups, supplied, avg_cpc, cvr, weekly_target, leads_month) if supplied else None
    higher = None
    if supplied and monthly and monthly > supplied and avg_cpc:
        alt = _within_budget(groups, monthly, avg_cpc, cvr, weekly_target, leads_month)
        higher = {"monthly_budget": monthly, "requires_team_approval": True,
                  "leads_per_week": alt["leads_per_week"] if alt else None, "groups": alt["groups"] if alt else [],
                  "difference_leads_per_week": ({k: round((alt["leads_per_week"][k] or 0) - (within["leads_per_week"][k] or 0), 1)
                                                for k in ("low", "base", "high")} if alt and within else None),
                  "why": (f"{_cs()}{monthly:,.0f}/month buys about {monthly / avg_cpc:,.0f} clicks/month instead of {supplied / avg_cpc:,.0f} at the same "
                          f"{_cs()}{avg_cpc:,.2f} average planning CPC; the extra clicks come from the same keywords' measured demand. It is an option: "
                          "the team's budget is not changed unless the team approves it."),
                  "note": "Optional scenario. The campaign keeps the team's budget unless an authorized person changes it."}
    return {"keywords": kws, "ad_groups": groups, "formulas": formulas, "scenarios": scenarios, "vs_current": vs,
            "within_budget": within, "higher_budget": higher, "calculation_version": CALC_VERSION,
            "forecast_keywords": [k["keyword"] for k in kws if k["included"]],
            "excluded_from_forecast": [{"keyword": k["keyword"], "reason": k["excluded_reason"]} for k in kws if not k["included"]],
            "assumptions": {"addressable_share": {"low": lo_ctr, "base": ctr_e, "high": hi_ctr, "basis": "assumption (setting budget.expected_ctr)"},
                            "conversion_rate": {"low": lo_cvr, "base": cvr_e, "high": hi_cvr}}}


CALC_VERSION = "budget-2026-11-24.3"  # one versioned calculation for the workflow, the report, the plan and the decision screen


def _within_budget(groups: list[dict], budget: float | None, avg_cpc: float | None, cvr: tuple, weekly_target: float, leads_month: float) -> dict | None:
    """What a given monthly budget buys, two ways: the evidence-based allocation (each group's share), and a PRIORITISED allocation that
    funds the groups with the lowest cost per lead first, up to what their measured demand can absorb. Plus the plain diagnosis of the gap."""
    if not budget or not avg_cpc:
        return None
    lo_cvr, cvr_e, hi_cvr = cvr
    out_groups = []
    for g in groups:
        share = (g.get("allocation_percent") or 0) / 100
        alloc = round(budget * share, 2)
        cpc = g.get("planning_cpc_weighted")
        cap = g.get("expected_spend_available") or 0
        spend = min(alloc, cap) if cap else (alloc if cpc else 0)
        clicks = spend / cpc if cpc else 0
        out_groups.append({"ad_group": g["ad_group"], "allocated": alloc, "spendable": round(spend, 2), "planning_cpc": cpc,
                           "clicks": round(clicks), "leads": {k: round(clicks * c / WEEKS_PER_MONTH, 2) for k, c in (("low", lo_cvr), ("base", cvr_e), ("high", hi_cvr))},
                           "unspendable": round(alloc - spend, 2) if cap and alloc > cap else 0.0})
    total = {k: round(sum(g["leads"][k] for g in out_groups), 1) for k in ("low", "base", "high")}
    # prioritised: cheapest clicks (same conversion assumption => lowest cost per lead) first, each up to its measured demand
    left, prio = budget, []
    for g in sorted([g for g in groups if g.get("planning_cpc_weighted")], key=lambda g: g["planning_cpc_weighted"]):
        spend = min(left, g.get("expected_spend_available") or 0)
        if spend <= 0:
            continue
        left -= spend
        clicks = spend / g["planning_cpc_weighted"]
        prio.append({"ad_group": g["ad_group"], "spend": round(spend, 2), "clicks": round(clicks), "planning_cpc": g["planning_cpc_weighted"],
                     "leads_base": round(clicks * cvr_e / WEEKS_PER_MONTH, 2)})
    prio_leads = round(sum(p["leads_base"] for p in prio), 1)
    demand_spend = sum(g.get("expected_spend_available") or 0 for g in groups)
    clicks_needed = leads_month / cvr_e if leads_month else None
    diagnosis = []
    if weekly_target:
        diagnosis.append(f"The target of {weekly_target:g} leads/week needs about {clicks_needed:,.0f} clicks/month at the {cvr_e:.0%} base conversion "
                         f"rate; {_cs()}{budget:,.0f}/month buys about {budget / avg_cpc:,.0f} at the {_cs()}{avg_cpc:,.2f} average planning CPC.")
    if not demand_spend:
        diagnosis.append("No selected keyword has a measured search volume (for the targeted area) together with a CPC, so no demand can be "
                         "established and no leads are counted: Insufficient evidence for a lead forecast.")
    elif demand_spend < budget:
        diagnosis.append(f"Demand is the limit: the selected keywords' measured searches can absorb only about {_cs()}{demand_spend:,.0f}/month of clicks.")
    elif clicks_needed and budget / avg_cpc < clicks_needed:
        diagnosis.append("The budget is the limit: the measured demand could absorb more clicks than this budget buys.")
    diagnosis.append(f"Conversion rate is an assumption ({lo_cvr:.0%} / {cvr_e:.0%} / {hi_cvr:.0%}); a higher real rate raises every lead figure in proportion.")
    return {"monthly_budget": budget, "groups": out_groups, "leads_per_week": total, "prioritised": {"groups": prio, "leads_per_week_base": prio_leads,
            "unspent": round(left, 2), "note": "Funds the ad groups with the cheapest clicks first, each up to its measured demand."},
            "demand_spend_available": round(demand_spend, 2), "clicks_needed_for_target": round(clicks_needed) if clicks_needed else None,
            "diagnosis": diagnosis}


def _round_up_50(x: float) -> float:
    return float(math.ceil(x / 50.0) * 50) if x > 0 else 0.0


def demand_scope(geo: str | None, targeting: str) -> str:
    """Where a keyword's volume was measured, relative to the campaign's targeting: "target_area" (it names the targeted city / state),
    "national" (a country only, e.g. "United States", while a smaller area is targeted), "other_area", or "not_recorded"."""
    g = (geo or "").lower()
    if not g:
        return "not_recorded"
    if not targeting:
        return "target_area"
    from app.services import geo_normalize
    p = geo_normalize.parse_address(targeting)
    names = [x.lower() for x in (p.get("city"), p.get("state_name")) if x and len(x) > 2]
    if not names:
        names = [targeting.split(",")[0].strip().lower()]
    if any(geo_normalize.place_in(g, n) for n in names):
        return "target_area"
    parts = [x.strip() for x in g.split(",") if x.strip()]
    if len(parts) == 1 and parts[0] in ("united states", "usa", "us", "united kingdom", "canada", "australia"):
        return "national"
    return "other_area"


def analyse(*, draft: dict, table: list[dict], cvr_range: tuple[float, float, float], cvr_basis: str, weekly_target: float,
            budget_limit: float | None, supplied_budget: float | None, target_cpl: float | None = None,
            history: dict | None = None, ctr_range: tuple[float, float, float] = DEFAULT_CTR, targeting: str = "",
            min_measured_share: float = 0.4, excluded: dict[str, str] | None = None, provider_failures: list[str] | None = None) -> dict:
    all_rows = selected_keywords(draft, table)
    excluded = excluded or {}
    structure_excluded = [{"keyword": r["keyword"], "reason": excluded[normalize_term(r["keyword"])]} for r in all_rows
                          if normalize_term(r["keyword"]) in excluded]
    rows = [r for r in all_rows if normalize_term(r["keyword"]) not in excluded]
    total = len(rows)
    for r in rows:
        # the scope recorded when the keyword was measured (keyword_measurement) is authoritative; older rows are judged from the label
        r["demand_scope"] = r.get("measurement_scope") if r.get("measurement_scope") in ("target_area", "national", "other_area") \
            else demand_scope(r.get("geo"), targeting)
    # demand comes only from volumes measured for the targeted area (or whose location was not recorded); national volumes are context
    national = [r for r in rows if r["measured"] and r["demand_scope"] in ("national", "other_area")]
    measured = [r for r in rows if r["measured"] and r["demand_scope"] in ("target_area", "not_recorded")]
    with_cpc = [r for r in rows if r["cpc"] is not None]
    searches = sum(r["avg_monthly_searches"] or 0 for r in measured)
    share = (len(measured) / total) if total else 0.0
    # average CPC: weighted by measured searches (keywords with a measured CPC); account history replaces it when it is real
    w = sum((r["avg_monthly_searches"] or 0) for r in with_cpc)
    if history and history.get("clicks", 0) >= 200:
        avg_cpc, cpc_basis = round(history["cost"] / history["clicks"], 2), "account history (90 days)"
    elif with_cpc:
        avg_cpc = round(sum(r["cpc"] * (r["avg_monthly_searches"] or 0) for r in with_cpc) / w, 2) if w else \
            round(sum(r["cpc"] for r in with_cpc) / len(with_cpc), 2)
        cpc_basis = "measured CPC of the selected keywords (weighted by searches)"
    else:
        avg_cpc, cpc_basis = None, "no measured CPC for any selected keyword"
    clicks = {k: round(searches * c) for k, c in zip(("low", "expected", "high"), ctr_range)}
    opportunity_cost = round(clicks["expected"] * avg_cpc, 2) if avg_cpc else None
    lo_cvr, exp_cvr, hi_cvr = cvr_range
    leads_month = weekly_target * WEEKS_PER_MONTH if weekly_target else 0
    needed_for_goal = round(leads_month / exp_cvr * avg_cpc, 2) if (leads_month and exp_cvr and avg_cpc) else None
    reasons: list[str] = []
    if needed_for_goal is not None and opportunity_cost is not None:
        raw = min(needed_for_goal, opportunity_cost)
        if needed_for_goal > opportunity_cost:
            reasons.append("The weekly goal needs more clicks than the selected keywords' measured searches are expected to provide; "
                           "the budget is limited to the available traffic (more keywords or areas would be needed for the goal).")
    elif opportunity_cost is not None:
        raw = opportunity_cost
        reasons.append("No weekly goal: the budget covers the expected click opportunity of the selected keywords.")
    elif needed_for_goal is not None:
        raw = needed_for_goal
    else:
        raw = 0.0
    recommended = _round_up_50(raw)
    capped = False
    if budget_limit and recommended > budget_limit:
        recommended, capped = float(budget_limit), True
        reasons.append(f"Capped at the client's monthly budget limit of {_cs()}{budget_limit:,.0f}.")
    provisional_reasons = []
    if not total:
        provisional_reasons.append("The draft has no keywords.")
    if total and share < min_measured_share:
        provisional_reasons.append(f"Only {len(measured)} of {total} selected keywords have measured search volume.")
    if not with_cpc and not (history and history.get("clicks", 0) >= 200):
        provisional_reasons.append("No selected keyword has a measured CPC or bid estimate.")
    provisional = bool(provisional_reasons) or recommended <= 0
    if recommended <= 0 and not provisional_reasons:
        provisional_reasons.append("The available measurements are not enough to calculate a budget.")
    monthly = recommended if recommended > 0 else None
    est = {}
    if monthly and avg_cpc:
        paid_clicks = monthly / avg_cpc
        conv = {k: round(paid_clicks * c, 1) for k, c in (("low", lo_cvr), ("expected", exp_cvr), ("high", hi_cvr))}
        est = {"monthly_clicks": round(paid_clicks), "monthly_conversions": conv,
               "weekly_conversions": {k: round(v / WEEKS_PER_MONTH, 1) for k, v in conv.items()},
               "cost_per_conversion": {"low": round(monthly / conv["high"], 2) if conv["high"] else None,
                                       "expected": round(monthly / conv["expected"], 2) if conv["expected"] else None,
                                       "high": round(monthly / conv["low"], 2) if conv["low"] else None}}
    has_history = bool(history and history.get("clicks", 0) >= 200)
    # No CPC basis (no measured CPC or bid estimate for any selected keyword, no account history): budget, clicks, leads and cost per lead
    # cannot be calculated, whatever volumes were measured. A default CPC is never substituted (Software Pro, task 83ba09e2).
    unavailable = (not with_cpc and not has_history)
    if unavailable:
        monthly, est, provisional = None, {}, True
        if total:
            provisional_reasons = [f"0 of the {total} selected keywords has a usable CPC or bid estimate"
                                   + (f" ({len(measured)} have a measured search volume)" if measured else "") + ".",
                                   *[x for x in provisional_reasons if not x.startswith("No selected keyword has a measured CPC")]]
    measured_cpc_share = len(with_cpc) / total if total else 0.0
    if provisional:
        confidence = "low"
    elif share >= 0.7 and measured_cpc_share >= 0.7:
        confidence = "high" if (history and history.get("clicks", 0) >= 200) or share >= 0.85 else "medium"
    else:
        confidence = "medium" if share >= 0.5 else "low"
    goal_vs = None
    if weekly_target and est:
        goal_vs = {"weekly_goal": weekly_target, "expected_weekly": est["weekly_conversions"]["expected"],
                   "goal_within_range": est["weekly_conversions"]["low"] <= weekly_target <= est["weekly_conversions"]["high"] or
                   weekly_target <= est["weekly_conversions"]["expected"]}
    sources = sorted({r["metric_source"] for r in rows if r["measured"]})
    retrieved = sorted({str(r["retrieved_at"])[:10] for r in rows if r.get("retrieved_at")})
    explanation = (f"These are the {total} keywords selected for this campaign; {len(measured)} have measured search volume "
                   f"({searches:,} searches/month) and {len(with_cpc)} a measured CPC"
                   + (f" (average {_cs()}{avg_cpc:,.2f})" if avg_cpc else "") + ". "
                   + (f"At an expected click-through rate of {ctr_range[1]:.0%} that is about {clicks['expected']:,} clicks/month of opportunity. "
                      if searches else "")
                   + (f"Based on these inputs, the recommended budget is {_cs()}{monthly:,.0f}/month ({_cs()}{monthly / DAYS_PER_MONTH:,.2f}/day)."
                      if monthly else "A budget cannot be recommended from these measurements yet.")
                   + (" PROVISIONAL: " + " ".join(provisional_reasons) if provisional else ""))
    if unavailable:
        explanation = ("Forecast unavailable — research incomplete. " + (f"0 of the {total} selected keywords has a usable CPC or bid estimate"
                       + (f" ({len(measured)} have a measured search volume, {searches:,} searches/month)" if measured else "")
                       if total else "The draft has no keywords") + ", so no budget, clicks, conversions or cost per lead can be "
                       "estimated. " + (" ".join(f"{x.rstrip('.')}." for x in (provider_failures or [])[:3])))
    allocation = allocate(draft, table)
    return {
        "breakdown": _breakdown(rows, ctr=ctr_range, cvr=cvr_range, monthly=monthly, supplied=supplied_budget, weekly_target=weekly_target,
                                avg_cpc=avg_cpc, allocation=allocation),
        "allocation": allocation,
        "stage": "post_draft", "keywords": rows, "structure_excluded": structure_excluded,
        "forecast_status": "unavailable" if unavailable else ("provisional" if provisional else "available"),
        "calculation_version": CALC_VERSION,
        "forecast_headline": ("Forecast unavailable — research incomplete" if unavailable else
                              "Provisional forecast — limited measurements" if provisional else "Forecast from measured keyword data"),
        "provider_failures": provider_failures or [],
        "coverage": {"selected": total, "measured_volume": len(measured), "measured_cpc": len(with_cpc), "measured_share": round(share, 2),
                     "national_only": len(national),
                     "keywords": [{"keyword": r["keyword"], "ad_group": r["ad_group"], "volume": r["avg_monthly_searches"],
                                   "volume_scope": r["demand_scope"], "measured_for": r.get("geo"), "cpc": r["cpc"], "cpc_basis": r["cpc_basis"],
                                   "usable_for_forecast": bool(r["cpc"] is not None and r in measured)} for r in rows]},
        "national_context": {"keywords": len(national), "monthly_searches": sum(r["avg_monthly_searches"] or 0 for r in national),
                             "note": "Volumes measured for a wider area than the campaign targets (e.g. the whole United States) are shown "
                                     "as context and never counted as demand in the targeted area."} if national else None,
        "monthly_searches": searches, "click_opportunity": clicks, "ctr_assumption": {"low": ctr_range[0], "expected": ctr_range[1], "high": ctr_range[2],
                                                                                   "basis": "assumption (setting budget.expected_ctr)"},
        "average_cpc": avg_cpc, "average_cpc_basis": cpc_basis, "opportunity_monthly_cost": opportunity_cost,
        "budget_for_goal": needed_for_goal, "recommended_monthly_budget": monthly,
        "recommended_daily_budget": round(monthly / DAYS_PER_MONTH, 2) if monthly else None,
        "capped_by_limit": capped, "budget_limit": budget_limit, "supplied_budget": supplied_budget,
        "conversion_rate_assumption": {"low": lo_cvr, "expected": exp_cvr, "high": hi_cvr, "basis": cvr_basis},
        "estimates": est, "goal_comparison": goal_vs, "target_cost_per_conversion": target_cpl,
        "confidence": confidence, "provisional": provisional, "provisional_reasons": provisional_reasons, "notes": reasons,
        "targeting": targeting, "history_used": bool(history and history.get("clicks", 0) >= 200),
        "sources": sources, "retrieved": retrieved, "explanation": explanation,
        "disclaimer": "Estimates from measured keyword data and stated assumptions. Conversions are not guaranteed.",
    }
