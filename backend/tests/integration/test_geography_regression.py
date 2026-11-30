"""FMD Cabinets regression: SERP evidence came from "Ca Mau, Vietnam" for a California business. The address "…, CA 92801, USA" was
reduced to "CA 92801" as the city and the first SerpApi location match was taken without a country check."""
from __future__ import annotations

from app.services import competitor_verify, geo_normalize, serp_research


def test_addresses_are_parsed_into_city_state_and_country():
    g = geo_normalize.parse_address("1234 Main St, Anaheim, CA 92801, USA")
    assert (g["city"], g["state"], g["state_name"], g["postal_code"], g["country"]) == ("Anaheim", "CA", "California", "92801", "US")
    assert geo_normalize.parse_address("12 Rd, Irvine, California 92618, United States")["city"] == "Irvine"
    assert not geo_normalize.place_in("ca mau vietnam", "ca")  # a bare abbreviation never matches a place


class _Locs:
    def __init__(self):
        self.queries = []

    def locations(self, q, limit=3):
        self.queries.append(q)
        return [{"canonical_name": "Ca Mau,Vietnam", "country_code": "VN"},
                {"canonical_name": "Anaheim,California,United States", "country_code": "US"}]


def test_the_serp_location_must_be_in_the_business_country_and_state(monkeypatch):
    fake = _Locs()
    monkeypatch.setattr(serp_research, "adapter", lambda: fake)
    monkeypatch.setattr(serp_research.provider_calls, "call", lambda *a, **k: a[3]())
    ctx = {"address": "1234 Main St, Anaheim, CA 92801, USA", "city": "Anaheim"}
    loc, note = serp_research.location_for(ctx)
    assert loc == "Anaheim,California,United States" and note == ""
    assert fake.queries[0] == "Anaheim, California"  # never "CA 92801" or "CA"


def test_search_evidence_from_another_country_is_not_market_evidence():
    ctx = {"website_url": "https://www.fmdcabinets.example/", "city": "Anaheim", "service_names": ["Kitchen Cabinets"],
           "geo": geo_normalize.parse_address("1234 Main St, Anaheim, CA 92801, USA"), "competitors": []}
    q = {"query": "kitchen cabinets", "position": 2, "retrieved_at": "2026-11-20T10:00:00Z"}
    result = {"competitors": [], "web_candidates": [],
              "serp": {"organic_competitors": [{"domain": "vncabinets.example", "title": "VN", "appearances": [{**q, "location": "Ca Mau,Vietnam"}]},
                                               {"domain": "occabinets.example", "title": "OC", "appearances": [{**q, "location": "Anaheim,California,United States"}]}],
                       "sponsored_ads": [], "local_businesses": []}}
    by = {r["domain"]: r for r in competitor_verify.build(ctx, result)["records"]}
    assert not by["vncabinets.example"]["serp_evidence"] and by["vncabinets.example"]["excluded_evidence"][0]["location"] == "Ca Mau,Vietnam"
    assert by["vncabinets.example"]["status"] != "SERP Overlap"
    assert by["occabinets.example"]["status"] == "SERP Overlap" and by["occabinets.example"]["geo_overlap_evidence"]
