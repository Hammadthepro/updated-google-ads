"""KeywordResearchAdapter interface + real (Google Ads KeywordPlanIdeaService)."""
from __future__ import annotations

from abc import ABC, abstractmethod

from app.adapters.base import AdapterError, InvalidInput
from app.core import clock

US_GEO = "geoTargetConstants/2840"
GEO_NAMES = {US_GEO: "United States", "geoTargetConstants/2124": "Canada", "geoTargetConstants/2826": "United Kingdom",
             "geoTargetConstants/2036": "Australia"}
MAX_HISTORICAL_KEYWORDS = 1000  # per request (Google allows more; the shortlist never needs it)

def _present(m, name: str):
    """The metric if Google actually returned it, else None. Protobuf ints default to 0 when absent, which would read as 'zero searches' /
    'free clicks', so field presence decides. The client runs with use_proto_plus=False, so `m` is usually a RAW protobuf message
    (HasField directly); proto-plus wrappers are unwrapped first. A field without presence falls back to 'None when falsy'."""
    for msg in (m, getattr(type(m), "pb", lambda x: None)(m) if hasattr(type(m), "pb") else None):
        if msg is None or not hasattr(msg, "HasField"):
            continue
        try:
            if not msg.HasField(name):
                return None
            break
        except ValueError:  # the field has no presence: cannot tell absent from zero
            v = getattr(m, name, None)
            return v if v not in (None, "", 0) else None
    v = getattr(m, name, None)
    return v if v not in (None, "") else None


def _competition(m) -> str | None:
    """KeywordPlanCompetitionLevel as its name (raw protobuf enums are plain ints: 2 -> "MEDIUM"); unknown / unspecified -> None."""
    v = getattr(m, "competition", None)
    name = getattr(v, "name", None)
    if name is None:
        try:
            name = m.DESCRIPTOR.fields_by_name["competition"].enum_type.values_by_number[int(v)].name
        except (AttributeError, KeyError, TypeError, ValueError):
            name = str(v) if v not in (None, "") else None
    return None if name in (None, "UNSPECIFIED", "UNKNOWN", "0", "") else name


def idea_row(text: str, m, *, retrieved_at: str, location: list[str], language: str, network: str, seeds: list[str], page_url: str = "",
             currency: str = "USD") -> dict:
    """One keyword idea with its provenance. Missing metrics are None and listed in ``metrics_unavailable``; nothing is zero-filled."""
    avg_cpc = _present(m, "average_cpc_micros")  # historical average CPC: requested with include_average_cpc; Google may omit it
    row = {"keyword": text, "avg_monthly_searches": _present(m, "avg_monthly_searches"), "competition": _competition(m),
           "competition_index": _present(m, "competition_index"),
           "low_top_of_page_bid_micros": _present(m, "low_top_of_page_bid_micros"),
           "high_top_of_page_bid_micros": _present(m, "high_top_of_page_bid_micros"),
           "average_cpc_micros": avg_cpc, "cpc": round(avg_cpc / 1e6, 2) if avg_cpc else None,
           "cpc_kind": "historical_average_cpc" if avg_cpc else None,
           "cpc_currency": currency,  # Keyword Planner reports costs in the researching account's currency
           "source": "LIVE", "provider": "google_keyword_planner", "retrieved_at": retrieved_at, "location": location, "language": language,
           "network": network, "seed_keywords": seeds, "seed_url": page_url}
    row["metrics_unavailable"] = [k for k in ("avg_monthly_searches", "competition", "competition_index", "low_top_of_page_bid_micros",
                                              "high_top_of_page_bid_micros", "average_cpc_micros") if row[k] is None]
    return row


class KeywordResearchAdapter(ABC):
    name = "keyword_research"
    source = "LIVE"

    @abstractmethod
    def generate_ideas(self, customer_id: str, seeds: list[str], *, page_url: str = "", location_ids: list[str] | None = None,
                       language: str = "en", city: str = "") -> list[dict]:
        """Return [{keyword, avg_monthly_searches, competition, low_top_of_page_bid_micros, high_top_of_page_bid_micros}]."""

    @abstractmethod
    def suggest_geo_targets(self, zip_codes: list[str], country: str = "US") -> list[dict]: ...

    def resolve_locations(self, names: list[str], country: str = "US") -> dict:
        """Place names ("Austin, TX") -> Google geo target constants: {"found": [{name, geo_target_constant, canonical_name, target_type}],
        "missing": [names]}. Adapters that cannot look places up report them all as missing (never a name sent unresolved)."""
        return {"found": [], "missing": list(names)}

    def historical_metrics(self, customer_id: str, keywords: list[str], *, location_ids: list[str] | None = None,
                           language: str = "en") -> list[dict]:
        """Measure a GIVEN list of keywords (not idea generation): one row per keyword Google returned metrics for, each with the
        same fields and provenance as an idea row plus ``close_variants``. Adapters that cannot measure raise NotImplementedError."""
        raise NotImplementedError




class GoogleKeywordPlannerAdapter(KeywordResearchAdapter):
    """KeywordPlanIdeaService.GenerateKeywordIdeas via the official client (read-only; shares the Google Ads connection)."""

    name = "GoogleKeywordPlannerAdapter"
    source = "LIVE"

    def __init__(self, ads_adapter):
        self.ads = ads_adapter  # RealGoogleAdsAdapter (shares the client)

    def _customer(self, customer_id: str = "") -> str:
        """The advertiser account the request runs under: the customer resolved for this request (research_customer.resolve), else the
        workspace research customer (fallback). Missing configuration is reported exactly."""
        given = (customer_id or "").replace("-", "").strip()
        if given:
            if not (given.isdigit() and len(given) == 10):
                raise InvalidInput("A Google Ads customer ID has 10 digits.", adapter=self.name)
            return given
        from app.services import integrations_service
        vals = integrations_service.ensure_configured("keyword_planner")  # raises IntegrationNotConfigured(missing=research_customer_id)
        cid = (vals.get("research_customer_id") or "").replace("-", "").strip()
        if not (cid.isdigit() and len(cid) == 10):
            raise InvalidInput("The Keyword Planner research customer ID must be a 10-digit Google Ads customer ID.", adapter=self.name)
        return cid

    def generate_ideas(self, customer_id, seeds, *, page_url="", location_ids=None, language="en", city=""):
        cid = self._customer(customer_id)

        def run():
            client = self.ads.client(None if self.ads._factory else self.ads._login_for(cid))
            svc = client.get_service("KeywordPlanIdeaService")
            req = client.get_type("GenerateKeywordIdeasRequest")
            req.customer_id = cid
            req.language = "languageConstants/1000"  # English
            req.geo_target_constants.extend(location_ids or [US_GEO])  # United States unless a measurement area is given
            req.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
            req.historical_metrics_options.include_average_cpc = True  # ask for the historical average CPC (Google may still omit it)
            if seeds and page_url:
                req.keyword_and_url_seed.url = page_url
                req.keyword_and_url_seed.keywords.extend(seeds)
            elif page_url:
                req.url_seed.url = page_url
            else:
                req.keyword_seed.keywords.extend(seeds)
            out = []
            retrieved = clock.now().isoformat()
            location = list(req.geo_target_constants)
            cur = self._currency(cid)
            for idea in svc.generate_keyword_ideas(request=req):
                row = idea_row(idea.text, idea.keyword_idea_metrics, retrieved_at=retrieved, location=location,
                               language=req.language, network="GOOGLE_SEARCH", seeds=list(seeds), page_url=page_url, currency=cur)
                row["operation"] = "GenerateKeywordIdeas"
                out.append(row)
            return out
        return self.ads._read(run)

    def _currency(self, cid: str) -> str:
        """The researching account's currency (Keyword Planner reports CPCs and bids in it), read once per account. "UNKNOWN" when it cannot
        be read: those costs are then left unmeasured rather than assumed to be USD."""
        cache = self.__dict__.setdefault("_currencies", {})
        if cid not in cache:
            try:
                rows = self.ads._search(cid, "SELECT customer.currency_code FROM customer LIMIT 1")
                cache[cid] = (rows[0].customer.currency_code if rows else "") or "UNKNOWN"
            except Exception:  # noqa: BLE001 - not cached: the next request tries again
                return "UNKNOWN"
        return cache[cid]

    def historical_metrics(self, customer_id, keywords, *, location_ids=None, language="en"):
        """KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics for the shortlisted keywords themselves (read-only), in the measurement
        geography given. Google groups close variants under one result: every variant listed is mapped to that result's metrics."""
        cid = self._customer(customer_id)
        kws = list(dict.fromkeys(k.strip() for k in keywords if k and k.strip()))[:MAX_HISTORICAL_KEYWORDS]

        def run():
            client = self.ads.client(None if self.ads._factory else self.ads._login_for(cid))
            svc = client.get_service("KeywordPlanIdeaService")
            req = client.get_type("GenerateKeywordHistoricalMetricsRequest")
            req.customer_id = cid
            req.keywords.extend(kws)
            req.language = "languageConstants/1000"  # English
            req.geo_target_constants.extend(location_ids or [US_GEO])
            req.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
            req.historical_metrics_options.include_average_cpc = True
            resp = svc.generate_keyword_historical_metrics(request=req)
            retrieved = clock.now().isoformat()
            location = list(req.geo_target_constants)
            out = []
            cur = self._currency(cid)
            for res in resp.results:
                row = idea_row(res.text, res.keyword_metrics, retrieved_at=retrieved, location=location, language=req.language,
                               network="GOOGLE_SEARCH", seeds=[], currency=cur)
                row.update(close_variants=list(res.close_variants), operation="GenerateKeywordHistoricalMetrics")
                out.append(row)
            return out
        return self.ads._read(run)

    PLACE_TYPES = ("City", "Neighborhood", "County", "Municipality", "Borough", "City Region", "State")

    def resolve_locations(self, names, country="US"):
        """GeoTargetConstantService.SuggestGeoTargetConstants for place names; a city-level match is preferred. A name whose best match is
        not a place of these types (or is outside the country) is reported as missing."""
        def run():
            client = self.ads.client(None)
            svc = client.get_service("GeoTargetConstantService")
            req = client.get_type("SuggestGeoTargetConstantsRequest")
            req.locale = "en"
            req.country_code = country
            req.location_names.names.extend(names)
            resp = svc.suggest_geo_target_constants(request=req)
            best: dict[str, dict] = {}
            for sug in resp.geo_target_constant_suggestions:
                g = sug.geo_target_constant
                term = sug.search_term or ""
                if g.target_type not in self.PLACE_TYPES or (g.country_code and g.country_code != country):
                    continue
                rank = self.PLACE_TYPES.index(g.target_type)
                if term not in best or rank < best[term]["_rank"]:
                    best[term] = {"name": term, "geo_target_constant": g.resource_name, "canonical_name": g.canonical_name,
                                  "target_type": g.target_type, "simulated": False, "_rank": rank}
            found = [{k: v for k, v in best[n].items() if k != "_rank"} for n in names if n in best]
            return {"found": found, "missing": [n for n in names if n not in best]}
        return self.ads._wrap(run)

    def suggest_geo_targets(self, zip_codes, country="US"):
        """GeoTargetConstantService.SuggestGeoTargetConstants — ZIP codes -> Google location IDs (postal codes preferred)."""
        def run():
            client = self.ads.client(None)
            svc = client.get_service("GeoTargetConstantService")
            req = client.get_type("SuggestGeoTargetConstantsRequest")
            req.locale = "en"
            req.country_code = country
            req.location_names.names.extend(zip_codes)
            resp = svc.suggest_geo_target_constants(request=req)
            best: dict[str, dict] = {}
            for sug in resp.geo_target_constant_suggestions:
                g = sug.geo_target_constant
                term = sug.search_term or ""
                row = {"zip": term, "geo_target_constant": g.resource_name, "name": g.canonical_name,
                       "target_type": g.target_type, "simulated": False}
                if term not in best or (g.target_type == "Postal Code" and best[term]["target_type"] != "Postal Code"):
                    best[term] = row
            missing = [z for z in zip_codes if z not in best]
            if missing:
                raise AdapterError(f"No Google location found for: {', '.join(missing)}", adapter=self.name)
            return [best[z] for z in zip_codes]
        return self.ads._wrap(run)
