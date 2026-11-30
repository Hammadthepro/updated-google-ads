"""Quality-first research: source quality, URL de-duplication, research-by-question and the crawl stop rule."""
from __future__ import annotations

from app.services import crawler_service
from app.services import research_appendix as ra

OWN = "northside.example"


def _ev(kind, title, stage="", **data):
    return {"kind": kind, "title": title, "stage": stage, "at": "2026-11-24T10:00:00+00:00", "data": data}


EVENTS = [
    _ev("page_extracted", "Drain Cleaning", "website", url="https://www.northside.example/drain-cleaning/", page_title="Drain Cleaning",
        h1="Drain Cleaning in Columbus", words=420),
    _ev("page_extracted", "Drain Cleaning", "website", url="http://northside.example/drain-cleaning?utm_source=x", page_title="Drain Cleaning",
        h1="Drain Cleaning in Columbus", words=420),  # the same page under another URL spelling
    _ev("page_extracted", "Contact", "website", url="https://northside.example/contact", page_title="Contact us", h1="Request a quote", words=80),
    _ev("page_extracted", "Rapid Rooter", "competitors", url="https://rapidrooter.example/drains", page_title="Drain Cleaning | Rapid",
        h1="Drain cleaning in Columbus", words=300),
    _ev("web_result", "Best plumbers list", "competitors", url="https://www.yelp.com/search?x=1"),
    _ev("web_result", "Some blog", "competitors", url="https://blog.example/post"),
    _ev("serp_query", "drain cleaning", "competitors", engine="google", query="drain cleaning", location="Columbus,Ohio,United States",
        served_from_cache=True),
    _ev("keyword_discovery", "drain cleaning", "keywords", provider="Keyword Planner", seed="drain cleaning", count=42),
    _ev("crawl_stopped", "enough evidence after 6 pages", url="https://northside.example/", reason="enough evidence after 6 pages"),
]


def test_quality_dedupe_and_questions():
    ledger = ra.source_ledger(EVENTS, ["Drain Cleaning"], OWN)
    urls = [r["url"] for r in ledger["records"] if r["source_type"] == "web page"]
    assert sum(1 for u in urls if "drain-cleaning" in u) == 1  # http/https, www, slash and utm_ variants are one source
    by = {r["title"]: r for r in ledger["records"]}
    assert by["Drain Cleaning"]["authority"] == "client website" and by["Drain Cleaning"]["quality_tier"] == "high"
    assert by["Drain Cleaning | Rapid"]["authority"] == "competitor website"
    assert by["Best plumbers list"]["quality_score"] == 0  # a directory is rejected, never evidence
    assert by["Some blog"]["quality_tier"] == "low"  # a search snippet nobody opened
    es = ra.evidence_summary(ledger, EVENTS, OWN)
    q = {x["key"]: x for x in es["questions"]}
    assert q["offer"]["status"] == "Answered" and q["offer"]["confidence"] == "high"
    assert q["conversion"]["status"] == "Answered" and q["competitors"]["status"] == "Answered"
    assert q["demand"]["status"] == "Answered" and "42 idea(s)" in q["demand"]["other_evidence"][0]
    assert q["ads"]["status"] == "Not verified" and q["ads"]["sources"] == []  # nothing observed: never filled in
    assert 3 <= len(es["top_sources"]) <= 5 and es["top_sources"][0]["authority"] == "client website"
    assert es["excluded"]["rejected"] == 1 and es["excluded"]["duplicates_merged"] == 1
    assert es["effort"]["served_from_cache"] == 1 and es["effort"]["live_provider_calls"] == 0
    assert es["effort"]["crawls_stopped_early"] == ["enough evidence after 6 pages"]


def _p(path):
    return {"url": f"https://s.example{path}"}


def test_stop_rule_needs_the_core_pages_and_a_minimum():
    core = [_p("/"), _p("/contact"), _p("/about"), _p("/services/a"), _p("/services/b"), _p("/faq")]
    assert crawler_service.enough_evidence(core, 6)
    assert crawler_service.enough_evidence(core, 7) is None  # below the minimum page count
    assert crawler_service.enough_evidence([x for x in core if "contact" not in x["url"]] + [_p("/x")], 6) is None
    store = [_p("/"), _p("/contact"), _p("/about"), _p("/products/a"), _p("/collections/b"), _p("/faq")]
    assert crawler_service.enough_evidence(store, 6) is None  # a store also needs a shipping / returns policy
    assert crawler_service.enough_evidence(store + [_p("/policies/shipping-policy")], 6)
