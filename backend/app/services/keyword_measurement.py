"""Keyword MEASUREMENT, separate from keyword discovery.

Discovery (Keyword Planner ideas, suggestions, website / competitor terms, first-party search terms, DataForSEO ideas) finds candidates;
only some of them arrive with metrics. This module measures the keywords that matter — the research shortlist and, after drafting, the
keywords actually in the draft — with Google Keyword Planner's GenerateKeywordHistoricalMetrics, in the campaign's MEASUREMENT
GEOGRAPHY:

* ``research_geo`` resolves the campaign's targeted areas (ZIP codes, cities, or the business's city for a radius) to Google geo target
  constants. When they cannot be resolved, the measurement is national and is labelled "national" (never presented as local demand).
* ``enrich`` measures the rows that have no volume yet and records, per row, what was asked, where, when, and what came back. A keyword
  Google returned nothing for is "not returned" (missing), never zero.
* ``label_rows`` gives every Keyword Planner row readable location names and its ``measurement_scope`` relative to the targeting
  (target_area / national / other_area), so the budget never has to guess from raw resource names.

Keyword Planner is the primary provider (it rides on the existing MCC connection and the advertiser resolved for this request);
DataForSEO stays optional and secondary (it only fills what Keyword Planner did not measure).
"""
from __future__ import annotations

from app.adapters import registry
from app.adapters.base import AdapterError
from app.adapters.keyword_research import GEO_NAMES, US_GEO
from app.core import clock
from app.core.util import normalize_term
from app.services import keyword_intel, research_events

MAX_GEOS = 10          # Keyword Planner accepts a handful of locations per request; more areas are measured by the first ten
MAX_ENRICH = 700       # keywords measured per enrichment call (the shortlist, never the whole discovery list)
OPERATION = "GenerateKeywordHistoricalMetrics"
SOURCE = {"source": "keyword_planner_historical", "label": "Keyword Planner (historical metrics)"}


def national(note: str, target_label: str | None = None) -> dict:
    return {"location_ids": [US_GEO], "labels": ["United States"], "scope": "national", "target_label": target_label, "unresolved": [],
            "note": note}


def research_geo(business, fields: dict | None) -> dict:
    """The geography the campaign's keywords are measured in: its targeted areas when Google can resolve them, else national (labelled)."""
    from app.services import campaign_settings, geo_normalize
    fields = fields or {}
    loc = campaign_settings.target_location(business, fields) if business is not None else {"mode": None}
    target = loc.get("label")
    kr = registry.optional("keyword_research")
    if kr is None:
        return national("Keyword Planner is not configured: no measurement geography could be resolved.", target)
    ids: list[str] = []
    labels: list[str] = []
    unresolved: list[str] = []
    try:
        if loc.get("zip_codes"):
            for g in kr.suggest_geo_targets(loc["zip_codes"][:MAX_GEOS]):
                ids.append(g["geo_target_constant"])
                labels.append(g.get("name") or g.get("zip") or g["geo_target_constant"])
        places = list(loc.get("places") or [])
        if loc.get("mode") == "radius" or (loc.get("mode") is None and getattr(business, "address", None)):
            p = geo_normalize.parse_address(getattr(business, "address", "") or "")
            if p.get("city"):
                places.append(f"{p['city']}, {p.get('state') or p.get('state_name') or ''}".strip(", "))
        if places:
            found = kr.resolve_locations(places[:MAX_GEOS])
            for g in found["found"]:
                ids.append(g["geo_target_constant"])
                labels.append(g.get("canonical_name") or g["name"])
            unresolved += found.get("missing") or []
    except (AdapterError, NotImplementedError) as exc:
        return national(f"The targeted areas could not be resolved to Google locations ({getattr(exc, 'message', type(exc).__name__)}); "
                        "keywords are measured nationally and labelled as such.", target)
    ids, labels = list(dict.fromkeys(ids))[:MAX_GEOS], list(dict.fromkeys(labels))[:MAX_GEOS]
    if not ids:
        return national("No targeted area is recorded (or none could be resolved): keywords are measured nationally and labelled as such.",
                        target)
    return {"location_ids": ids, "labels": labels, "scope": "target_area", "target_label": target, "unresolved": unresolved,
            "note": f"Measured in the targeted area{'s' if len(ids) > 1 else ''}: {', '.join(labels[:4])}{'…' if len(labels) > 4 else ''}."
                    + (f" Not resolved: {', '.join(unresolved[:4])}." if unresolved else "")}


def scope_of(location: list[str] | str | None, geo: dict | None) -> tuple[str, list[str]]:
    """(measurement_scope, readable names) of a measurement made for ``location`` (geo target constants)."""
    ids = [location] if isinstance(location, str) else list(location or [])
    if not ids:
        return "not_recorded", []
    geo = geo or {}
    names = dict(zip(geo.get("location_ids") or [], geo.get("labels") or []))
    labels = [names.get(i) or GEO_NAMES.get(i) or i for i in ids]
    if geo.get("location_ids") and set(ids) == set(geo["location_ids"]):
        return geo.get("scope") or "target_area", labels
    if ids == [US_GEO] or all(i in GEO_NAMES for i in ids):
        return "national", labels
    return "other_area", labels


def label_rows(rows, geo: dict | None) -> None:
    """Readable location names and measurement scope on every row measured by Keyword Planner (rows from either dedup or the table)."""
    for r in rows:
        loc = r.get("location") if r.get("location") is not None else r.get("planner_location")
        if not loc or r.get("avg_monthly_searches") is None and not r.get("high_top_of_page_bid_micros"):
            continue
        scope, names = scope_of(loc, geo)
        r["measurement_scope"], r["location_names"] = scope, names


def _values(res: dict) -> dict:
    return {k: res.get(k) for k in ("avg_monthly_searches", "competition", "competition_index", "low_top_of_page_bid_micros",
                                    "high_top_of_page_bid_micros", "average_cpc_micros", "cpc", "cpc_kind", "monthly_searches", "cpc_currency")}


def _apply(r: dict, res: dict, geo: dict, *, table: bool, measured_as: str | None) -> None:
    r.update({k: v for k, v in _values(res).items() if v is not None or k in ("cpc", "cpc_kind", "average_cpc_micros")})
    scope, names = scope_of(res.get("location"), geo)
    metrics = keyword_intel.planner_metrics(res)
    for m in metrics.values():
        m.update(location=names, operation=OPERATION, measurement_scope=scope)
    r["metrics"] = metrics
    r["metrics_unavailable"] = [m for m, v in metrics.items() if v["basis"] == "unavailable"]
    r["retrieved_at"] = res.get("retrieved_at")
    r["measurement_scope"], r["location_names"] = scope, names
    r["measurement_attempt"] = {"provider": "google_keyword_planner", "operation": OPERATION, "result": "measured", "location": names,
                                "at": res.get("retrieved_at"), **({"measured_as": measured_as} if measured_as else {})}
    if not any(s.get("source") == SOURCE["source"] for s in r.get("sources") or []):
        r["sources"] = [*(r.get("sources") or []), dict(SOURCE)]
    if table:
        r["planner_location"], r["planner_language"] = res.get("location"), res.get("language")
        vol = r.get("avg_monthly_searches")
        r["measurement_status"] = "measured" if vol is not None else "unmeasured"
        r["metric_source"] = "google_keyword_planner" if vol is not None else r.get("metric_source")
        r["unmeasured_reason"] = None if vol is not None else r.get("unmeasured_reason")
        r["uncertainty"] = [u for u in (r.get("uncertainty") or []) if u not in ("search volume unavailable", "bid estimate unavailable")
                            or (u == "bid estimate unavailable" and not r.get("high_top_of_page_bid_micros"))]
        if vol is not None:
            r["selection_basis"] = "observed volume"
        hi, lo = r.get("high_top_of_page_bid_micros"), r.get("low_top_of_page_bid_micros")
        if hi:
            r["bid_range"] = f"${(lo or 0) / 1e6:.2f}–${hi / 1e6:.2f}"
        has_cpc = isinstance(r.get("cpc"), (int, float)) or bool(hi)
        r["forecast_eligible"] = bool(vol is not None and has_cpc)
        r["forecast_reason"] = (("measured volume and " + ("a historical average CPC" if isinstance(r.get("cpc"), (int, float)) else
                                                           "a top-of-page bid estimate")) if r["forecast_eligible"] else
                                "no measured search volume" if vol is None else
                                "no historical average CPC or bid estimate was returned: kept in the campaign if relevant, not used in the forecast")
    else:
        r["location"], r["language"] = res.get("location"), res.get("language")


def needs_measurement(r: dict, geo: dict) -> bool:
    if r.get("avg_monthly_searches") is not None or r.get("measurement_skipped"):
        return False
    att = r.get("measurement_attempt") or {}
    return not (att.get("operation") == OPERATION and att.get("geo_ids") == geo.get("location_ids"))  # never ask twice for the same area


def enrich(rows: dict[str, dict], customer_id: str | None, geo: dict, *, table: bool, purpose: str, stage: str = "keywords") -> dict:
    """Measure the rows (normalised keyword -> row) that have no search volume yet. Each row records the attempt; rows Google returns
    nothing for are marked "not returned" (missing, never zero). A provider failure is reported and leaves every row as it was."""
    report = {"purpose": purpose, "operation": OPERATION, "provider": "google_keyword_planner", "location": geo.get("labels"),
              "measurement_scope": geo.get("scope"), "requested": 0, "returned": 0, "with_volume": 0, "with_cpc": 0, "not_returned": 0,
              "error": None, "available": True}
    kr = registry.optional("keyword_research")
    if kr is not None and not callable(getattr(kr, "historical_metrics", None)):
        kr = None  # a provider that can only generate ideas
    keys = [k for k, r in rows.items() if needs_measurement(r, geo)][:MAX_ENRICH]
    if not keys:
        return report
    if kr is None or not customer_id:
        report.update(available=False, error="Keyword Planner is not available for this request (no integration or no resolved advertiser).")
        return report
    report["requested"] = len(keys)
    try:
        results = kr.historical_metrics(customer_id, [rows[k]["keyword"] for k in keys], location_ids=geo.get("location_ids"))
    except NotImplementedError:
        report.update(available=False, error="This keyword provider cannot measure a given keyword list.")
        return report
    except AdapterError as exc:
        report.update(error=f"{exc.kind}: {exc.message}")
        research_events.emit("provider_failed", f"Keyword Planner historical metrics failed ({purpose}): {exc.message} The keywords stay "
                             "unmeasured; nothing is estimated.", stage=stage, level="warn", provider="keyword_planner", error_kind=exc.kind)
        return report
    by_key: dict[str, tuple[dict, str | None]] = {}
    for res in results:
        main = normalize_term(res.get("keyword") or "")
        for v in [res.get("keyword") or "", *(res.get("close_variants") or [])]:
            n = normalize_term(v)
            if n and n not in by_key:
                by_key[n] = (res, None if n == main else res.get("keyword"))
    now = clock.now().isoformat()
    for k in keys:
        r = rows[k]
        hit = by_key.get(k)
        if hit is None:
            report["not_returned"] += 1
            r["measurement_attempt"] = {"provider": "google_keyword_planner", "operation": OPERATION, "result": "not returned",
                                        "location": geo.get("labels"), "geo_ids": geo.get("location_ids"), "at": now}
            note = (f"Keyword Planner returned no historical metrics for this keyword in {', '.join((geo.get('labels') or [])[:2]) or 'the requested area'} "
                    "(missing, not zero).")
            r["unmeasured_reason"] = note
            if isinstance(r.get("metrics"), dict):
                for m in r["metrics"].values():
                    if isinstance(m, dict) and m.get("basis") == "unavailable":
                        m["note"] = note
            continue
        res, measured_as = hit
        _apply(r, res, geo, table=table, measured_as=measured_as)
        r["measurement_attempt"]["geo_ids"] = geo.get("location_ids")
        report["returned"] += 1
        report["with_volume"] += r.get("avg_monthly_searches") is not None
        report["with_cpc"] += isinstance(r.get("cpc"), (int, float))
    research_events.emit("metric_computed", f"Keyword Planner measured {report['with_volume']} of {report['requested']} keyword(s) ({purpose}) "
                         f"in {', '.join((geo.get('labels') or [])[:2])}", stage=stage, metric="keyword_measurement", provider="keyword_planner",
                         operation=OPERATION, **{k: report[k] for k in ("requested", "returned", "with_volume", "with_cpc", "not_returned")},
                         scope=geo.get("scope"))
    return report
