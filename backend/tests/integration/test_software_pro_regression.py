"""Software Pro (task 83ba09e2) regressions: educational / topic phrases taken as commercial because they had search volume, final URLs
that were not existing pages, phone numbers in ad text, publishers / schools / events in the competitor shortlist, and Challenger
negatives that were already in the plan or would block its own keywords. (The budget part is in test_budget_after_draft.py and
tests/unit/test_budget_analysis.py.)"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.adapters import registry
from app.adapters.ai.schemas import CampaignDraft
from app.adapters.crawler import FetchResult
from app.models import Audit, Business
from app.services import challenger_resolution as cr
from app.services import competitor_verify as cv
from app.services import crawler_service, drafting, validation
from app.services import keyword_classify as kc

SVCS = ["AI & Machine Learning Development", "Custom Software Development", "Cloud & DevOps"]


def _cls(k, label="SERVICE"):
    return kc.classify(k, label=label, service=None, services=SVCS, excluded=[], areas=set(), brand=set(), competitors=set(), measured=True)


@pytest.mark.parametrize("kw,status", [
    ("and machine learning", "rejected"),                       # a fragment, not a search
    ("artificial learning", "research_only"),                   # topic only
    ("python for ai and machine learning", "rejected"),         # educational
    ("ai machine learning engineers", "research_only"),         # a role, no hiring intent
    ("machine learning development company", "eligible"),
    ("hire machine learning developers", "eligible"),
    ("custom software development", "eligible"),
    ("ai development services", "eligible"),
])
def test_keyword_intent_never_comes_from_search_volume(kw, status):
    assert _cls(kw)["selection_status"] == status, _cls(kw)


def _draft(headlines, descriptions):
    return CampaignDraft.model_validate({"campaign_name": "c", "bidding_strategy": "MAXIMIZE_CLICKS", "use_call_asset": False, "ad_groups": [
        {"name": "AI", "service": "AI & Machine Learning Development", "landing_page": "https://sdp.example/ai/",
         "keywords": [{"text": "ai development services", "match_type": "PHRASE"}], "negatives": [],
         "ads": [{"headlines": headlines, "descriptions": descriptions}]}]})


def test_phone_numbers_in_ad_text_are_caught_while_drafting_and_moved_to_the_call_asset():
    d = _draft(["AI Development", "Call (212) 555-0142", "Machine Learning Experts", "Custom AI Models"],
               ["Senior engineers for your AI roadmap.", "Call 212-555-0142 today for a quote."])
    issues = drafting.phone_text_issues(d.ad_groups)
    assert len(issues) == 2 and all("phone number" in i for i in issues)  # fed back to the AI as stage errors
    clean, removed = drafting.strip_phone_text(d)
    texts = [t for a in clean.ad_groups[0].ads for t in a.headlines + a.descriptions]
    assert removed and not any(drafting.PHONE_IN_TEXT.search(t) for t in texts) and clean.use_call_asset is True
    assert "Call today for a quote." in texts and len(clean.ad_groups[0].ads[0].descriptions) == 2  # the rest of the line is kept


def test_final_urls_must_be_verified_pages_and_redirects_are_not_landing_pages(db, monkeypatch):
    b = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    site = b.website_url.rstrip("/")
    db.add(Audit(client_id=b.client_id, business_id=b.id, audit_type="WEBSITE", status="COMPLETED",
                 result={"page_inventory": [{"url": f"{site}/"}, {"url": f"{site}/drain-cleaning"}]}))
    db.flush()
    ops = lambda url: [{"resource": "ad_group", "op": "create", "temp_id": "-2", "fields": {"name": "Drain", "campaign": "x", "service": "Drain Cleaning"}},  # noqa: E731
                       {"resource": "ad_group_ad", "op": "create", "fields": {"ad_group": "temp:-2", "ad": {"final_urls": [url], "responsive_search_ad": {
                           "headlines": ["Drain Cleaning", "Fast Drain Service", "Local Plumbers"], "descriptions": ["Book a visit.", "Licensed team."]}}}}]
    payload = lambda url: {"kind": "ADD_AD_GROUP", "customer_id": "1110000001", "operations": ops(url)}  # noqa: E731
    bad = validation.validate(db, payload(f"{site}/drain-cleaning-columbus-search"), b, check_landing_pages=False, run_adapter=False)
    assert any(e["code"] == "FINAL_URL_UNVERIFIED" for e in bad.errors)  # a constructed path
    ok = validation.validate(db, payload(f"{site}/drain-cleaning/"), b, check_landing_pages=False, run_adapter=False)
    assert not any(e["code"] == "FINAL_URL_UNVERIFIED" for e in ok.errors)
    crawler = registry.get("crawler")
    monkeypatch.setattr(crawler, "fetch", lambda url: FetchResult(url, f"{site}/", 200, text="<html><body><main>Home</main></body></html>"))
    res = crawler_service.check_url(f"{site}/drain-cleaning")
    assert res["ok"] and res["redirected_elsewhere"]  # a soft 404 to the home page is not the landing page
    db.rollback()


@pytest.mark.parametrize("domain,title,kind", [
    ("coursera.org", "Machine Learning Specialization", "education"),
    ("www.eventbrite.com", "AI Summit New York", "conference"),
    ("towardsdatascience.com", "Intro to ML", "publisher"),
    ("indeed.com", "AI Engineer jobs", "job"),
])
def test_schools_events_publishers_and_job_boards_are_never_direct_competitors(domain, title, kind):
    assert cv.excluded(cv.domain(f"https://{domain}")) and kind in cv.excluded(cv.domain(f"https://{domain}"))[1]


def test_result_titles_reveal_events_and_lists_but_never_override_a_client_named_competitor():
    assert cv.excluded_by_title("AI Summit 2026 — New York")[0] == cv.UNRELATED
    assert cv.excluded_by_title("Top 10 AI development companies")[0] == cv.UNRELATED
    assert cv.excluded_by_title("Acme AI — machine learning development") is None
    assert cv.excluded(cv.domain("https://www.summitinjurylaw.example")) is None  # a firm's name is not a conference


def test_challenger_negatives_are_checked_against_the_plan_and_google_ads_behaviour():
    draft = {"campaign_negatives": ["jobs", "free"], "ad_groups": [
        {"name": "AI", "keywords": [{"text": "machine learning development company", "match_type": "PHRASE"}], "negatives": ["course"]}]}
    redundant = cr.screen({"message": "Add negatives", "suggestion": "Add 'jobs' as a negative", "fix": [{"op": "add_negative", "text": "jobs"}]}, draft)
    assert redundant["verdict"] == "redundant"
    blocks = cr.screen({"message": "Too broad", "suggestion": "Add negative 'machine learning'",
                        "fix": [{"op": "add_negative", "text": "machine learning"}]}, draft)
    assert blocks["verdict"] == "conflicts_with_plan" and "machine learning development company" in blocks["reason"]
    wrong = cr.screen({"message": "Use broad match modifier (+machine +learning) for reach", "suggestion": "switch to BMM"}, draft)
    assert wrong["verdict"] == "misunderstands_google_ads" and "2021" in wrong["reason"]
    assert cr.screen({"message": "Add negative", "suggestion": "Add 'tutorial' as a negative", "fix": [{"op": "add_negative", "text": "tutorial"}]},
                     draft) is None  # a genuinely new, safe negative stays a normal advisory finding
