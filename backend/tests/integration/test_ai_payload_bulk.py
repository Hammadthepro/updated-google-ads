"""Less bulk in what is sent to the AI, without losing what it (or the validation) needs: page digest, search / competitor evidence,
plain-string keywords, campaign negatives applied by code, FIX_ADS for the ads with errors only. Run with -s to see the size table."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from app.adapters.ai import RawCompletion
from app.services import drafting, planner, serp_research, tasks_service, validation
from app.services import website_intelligence as wi
from tests.fakes.ai import MockAIProvider
from tests.integration.test_token_budget import Budgeted, _draft, _payload

NAV = ("Skip to content Search Toggle Schedule Now Call Now Text Now eMail Directions About Services FAQ Menu Search for: Submit "
       "Home About & Team Services New Patients FAQ Contact")
FOOT = "Copyright 2026 Acme Dental all rights reserved privacy policy terms of use sitemap accessibility statement"


def _pages(n=6):
    return [{"url": f"https://x.example/p{i}", "title": f"P{i}", "h1": [f"Heading {i}"], "h2": ["a", "b"],
             "text_excerpt": f"{NAV}  {' '.join(f'unique{i}word{j}' for j in range(40))}\n\n{FOOT}"} for i in range(n)]


def _js(x) -> int:
    return len(json.dumps(x, separators=(",", ":")))


# ------------------------------------------------------------------ 1. page digest
def test_shared_navigation_is_removed_before_the_text_is_cut():
    d = wi.page_digest(_pages(), limit=900)
    assert all("Skip to content" not in p["text"] and "privacy policy" not in p["text"] for p in d)
    assert all(f"unique{i}word0" in p["text"] and f"unique{i}word39" in p["text"] for i, p in enumerate(d))  # own content intact, all of it
    # the cut is applied after stripping: a limit that would have been eaten by the navigation now carries content
    short = wi.page_digest(_pages(), limit=120)
    assert all(p["text"].startswith("unique") and len(p["text"]) <= 120 for p in short)
    assert wi.page_digest(_pages())[0].keys() == {"url", "title", "h1", "h2", "text"} and d[0]["h1"] == "Heading 0"


def test_fewer_than_three_pages_keep_their_text_and_main_text_is_preferred():
    two = _pages(2)
    d = wi.page_digest(two)
    assert "Skip to content" in d[0]["text"]  # nothing shared can be told from content with two pages
    assert d[0]["text"] == " ".join(two[0]["text_excerpt"].split())[:900]
    p = {"url": "u", "title": "t", "h1": [], "main_text": "full main text " * 3, "text_excerpt": "short", "main_headings": ["H"]}
    out = wi.page_digest([p])[0]
    assert out["text"].startswith("full main text") and out["h1"] == "" and out["h2"] == ["H"]


# ------------------------------------------------------------------ 2/3. evidence for the AI
SERP = {"provider": "SerpApi (public Google results)", "location": "Austin, Texas, United States",
        "queries": [{"q": "dentist austin", "engine": "google", "retrieved_at": "2026-12-01T10:00:00Z", "from_cache": False},
                    {"q": "dentist near me", "engine": "google_local", "retrieved_at": "2026-12-01T10:00:01Z", "from_cache": True}],
        "organic_competitors": [{"domain": "a.com", "best_position": 1, "url": "https://a.com"}], "advertisers_seen": ["b.com"],
        "public_ad_copy": [], "related_searches": ["dentist cost"], "questions": [], "note": "Observed."}


def test_search_evidence_for_ai_is_compact_and_the_original_is_untouched():
    before = copy.deepcopy(SERP)
    out = serp_research.search_evidence_for_ai(SERP)
    assert SERP == before  # the UI / audit copy keeps retrieved_at and from_cache
    assert out["queries"] == {"google": ["dentist austin"], "google_local": ["dentist near me"]}
    text = json.dumps(out)
    assert "retrieved_at" not in text and "from_cache" not in text and "public_ad_copy" not in out and "questions" not in out
    assert out["location"] == "Austin, Texas, United States" and out["organic_competitors"][0]["domain"] == "a.com"
    assert serp_research.search_evidence_for_ai(None) is None


def test_competitor_evidence_for_ai_keeps_counts_status_and_queries_with_positions():
    cv = {"counts": {"discovered": 3, "verified": 1, "serp_overlap": 1, "candidates": 1, "rejected": 1, "extra": 9},
          "records": [
              {"name": "Best Dentist in Austin TX | Smile", "domain": "smile.com", "status": "Verified Competitor", "verified": True,
               "classification": "discovered", "serp_evidence": [{"provider": "serpapi", "query": "dentist austin", "location": "Austin", "position": 2,
                                                                  "ad_title": None, "retrieved_at": "t"}], "service_evidence": []},
              {"name": "Rapid Rooter Columbus", "domain": "rapid.com", "status": "Discovered", "verified": False, "classification": "discovered",
               "serp_evidence": [{"provider": "serpapi", "query": "emergency dentist", "location": "Austin", "ad_title": "24h care",
                                  "retrieved_at": "t"}], "service_evidence": []},
              {"name": "x", "domain": "gone.com", "status": "Rejected", "verified": False, "classification": "x", "serp_evidence": [],
               "service_evidence": []},
              {"name": "Svc Only", "domain": "svc.com", "status": "SERP Overlap", "verified": False, "classification": "discovered",
               "serp_evidence": [], "service_evidence": [{"source": "website opened", "detail": "page title names Implants"}]}]}
    out = serp_research.competitor_evidence_for_ai(cv, ("Rejected",))
    assert out["counts"] == {"discovered": 3, "verified": 1, "serp_overlap": 1, "candidates": 1, "rejected": 1}
    by = {c["domain"]: c for c in out["competitors"]}
    assert set(by) == {"smile.com", "rapid.com", "svc.com"}
    assert by["smile.com"]["verified"] is True and by["smile.com"]["appeared_for"] == [{"q": "dentist austin", "position": 2}]
    assert "name" not in by["smile.com"]  # a page title, not a business name
    assert by["rapid.com"]["name"] == "Rapid Rooter Columbus" and by["rapid.com"]["appeared_for"][0]["ad_title"] == "24h care"
    assert by["rapid.com"]["verified"] is False and by["svc.com"]["service_evidence"] == "page title names Implants"
    assert not any(k in json.dumps(out) for k in ("retrieved_at", "provider", "location"))


# ------------------------------------------------------------------ 4. plain-string keywords
def test_keywords_without_metrics_are_plain_strings_and_any_metric_keeps_the_triple():
    rows = [{"keyword": "none", "label": "SERVICE", "service": "S", "selected": True},
            {"keyword": "vol", "label": "SERVICE", "service": "S", "selected": True, "avg_monthly_searches": 50},
            {"keyword": "cpc", "label": "SERVICE", "service": "S", "selected": True, "cpc": 1.234}]
    got = planner.compact_keywords(rows)["keywords_by_service"]["S"]
    assert "none" in got and ["vol", 50, None] in got and ["cpc", None, 1.23] in got


def test_plain_string_keywords_flow_through_the_staged_draft_and_the_plan_request():
    payload = _payload(3)
    for svc, ks in payload["keyword_table"]["keywords_by_service"].items():
        payload["keyword_table"]["keywords_by_service"][svc] = [k[0] if k[1] is None else k for k in ks]
    kws = payload["keyword_table"]["keywords_by_service"]["Service 0"]
    assert any(isinstance(k, str) for k in kws) and any(isinstance(k, list) for k in kws)
    spec = drafting._spec_payload(payload, 4)
    assert len(spec["services"][0]["top_keywords"]) == 4 and spec["services"][0]["researched_keywords"] == len(kws)
    p = Budgeted(tpm_limit=None)
    draft, _, info = _draft(p, payload)
    assert info["mode"] == "staged" and all(g.keywords for g in draft.ad_groups)
    sent = [s["user"] for s in p.sent if s["purpose"] == "DRAFT_AD_GROUP_CONTENT"]
    assert any(isinstance(k, str) for k in sent[0]["ad_groups"][0]["researched_keywords"])
    assert drafting._compact(sent[0])["ad_groups"][0]["researched_keywords"]  # the compact retry slices strings and triples alike


# ------------------------------------------------------------------ 5. campaign negatives
def test_content_requests_do_not_carry_campaign_negatives_and_group_negatives_are_deduplicated():
    p = Budgeted(tpm_limit=None)

    def hook(u, n):
        raw = MockAIProvider.complete(p, "DRAFT_AD_GROUP_CONTENT", "", u)
        d = json.loads(raw.text)
        for g in d["ad_groups"]:
            g["negatives"] = ["Plumbing  Jobs", "DIY Plumbing", "only this group"]
        return RawCompletion(text=json.dumps(d), model=raw.model, tokens_out=raw.tokens_out, finish_reason="stop")
    p.hooks["DRAFT_AD_GROUP_CONTENT"] = hook
    draft, _, _ = _draft(p, _payload(2))
    content = [s["user"] for s in p.sent if s["purpose"] == "DRAFT_AD_GROUP_CONTENT"]
    assert content and all("campaign_negatives" not in c["campaign"] for c in content)
    assert {"plumbing jobs", "diy plumbing"} <= set(draft.campaign_negatives)
    assert all(g.negatives == ["only this group"] for g in draft.ad_groups)


def test_drop_campaign_negatives_normalises_case_and_spacing():
    groups = [{"name": "g", "negatives": ["Free  Stuff", "jobs", "keep me"]}]
    assert drafting.drop_campaign_negatives(groups, ["free stuff", "JOBS"])[0]["negatives"] == ["keep me"]
    assert groups[0]["negatives"][0] == "Free  Stuff"  # input not mutated


def test_keyword_vs_campaign_negative_conflicts_are_still_found_by_validation_not_by_the_ai():
    ops = [{"op": "create", "resource": "campaign_criterion", "fields": {"type": "KEYWORD", "negative": True,
                                                                         "keyword": {"text": "emergency", "match_type": "BROAD"}}},
           {"op": "create", "resource": "ad_group_criterion", "fields": {"type": "KEYWORD", "ad_group": "temp:1",
                                                                          "keyword": {"text": "emergency plumber", "match_type": "EXACT"}}}]
    assert validation.negative_conflicts(ops)


# ------------------------------------------------------------------ 6. FIX_ADS
AD = lambda i: {"headlines": [f"Headline {i} a", f"Headline {i} b", f"Headline {i} c"], "descriptions": [f"Description {i} one", f"Description {i} two"],
                "path1": "", "path2": ""}


def test_ads_with_errors_picks_only_the_ads_the_errors_name():
    ads = [AD(0), AD(1), AD(2)]
    err = {"code": "UNVERIFIED_CLAIM", "phrase": "Headline 1 b", "target": "Headline 1 b", "fixable": True}
    assert validation.ads_with_errors(ads, [err]) == [1]
    assert validation.ads_with_errors(ads, [err, {**err, "phrase": "Description 2 two", "target": "Description 2 two"}]) == [1, 2]
    count_err = {"code": "AD_LENGTH", "phrase": "", "target": "", "fixable": True}  # cannot be placed in one ad: every ad goes
    assert validation.ads_with_errors(ads, [err, count_err]) == [0, 1, 2]
    assert validation.ads_with_errors(ads, [{**err, "phrase": "nowhere", "target": "nowhere"}]) == [0, 1, 2]


def _fix(monkeypatch, plan, errors):
    sent = {}

    def generate(db, purpose, payload, **kw):
        assert purpose == "FIX_ADS"
        sent.update(payload)
        fixed = [{**a, "headlines": [h.replace("best", "good") for h in a["headlines"]]} for a in payload["ads"]]
        from app.adapters.ai.schemas import AdFix
        res = AdFix.model_validate({"ads": fixed, "changes": ["x"]})
        assert not kw["check"](res)
        return res, None
    monkeypatch.setattr(tasks_service.ai_service, "generate", generate)
    me = SimpleNamespace(db=SimpleNamespace(flush=lambda: None), business=SimpleNamespace(verified_claims=[]), task=SimpleNamespace(id="t"))
    tasks_service.Runner._ai_fix(me, plan, errors)
    return sent


def test_fix_ads_sends_only_ads_with_errors_and_merges_them_back_in_place(monkeypatch):
    ads = [AD(i) for i in range(4)]
    ads[2]["headlines"][0] = "The best plumber"
    groups = [{"name": "g1", "ads": ads[:1]}, {"name": "g2", "ads": ads[1:3]}, {"name": "g3", "ads": ads[3:]}]
    plan = SimpleNamespace(scope="CAMPAIGN", draft={"campaign_name": "c", "ad_groups": copy.deepcopy(groups)}, version=1)
    original = json.dumps(plan.draft, sort_keys=True)
    err = {"code": "UNVERIFIED_CLAIM", "phrase": "The best plumber", "target": "The best plumber", "fixable": True}
    sent = _fix(monkeypatch, plan, [err])
    assert [a["headlines"][0] for a in sent["ads"]] == ["The best plumber"]  # one ad of four was sent
    new = plan.draft["ad_groups"]
    assert new[1]["ads"][1]["headlines"][0] == "The good plumber" and plan.version == 2
    for gi, ai in ((0, 0), (1, 0), (2, 0)):  # every other ad is byte-identical
        assert json.dumps(new[gi]["ads"][ai], sort_keys=True) == json.dumps(groups[gi]["ads"][ai], sort_keys=True)
    assert json.dumps({**plan.draft, "ad_groups": None}, sort_keys=True) == json.dumps({**json.loads(original), "ad_groups": None}, sort_keys=True)


def test_fix_ads_for_a_single_ad_group_scope(monkeypatch):
    ads = [AD(0), AD(1)]
    ads[0]["headlines"][1] = "best price"
    plan = SimpleNamespace(scope="AD_GROUP", draft={"name": "g", "ads": copy.deepcopy(ads)}, version=1)
    _fix(monkeypatch, plan, [{"code": "POLICY", "phrase": "best price", "target": "best price", "fixable": True}])
    assert plan.draft["ads"][0]["headlines"][1] == "good price" and plan.draft["ads"][1] == ads[1]


# ------------------------------------------------------------------ 8. size before / after (run with -s)
def test_payload_sizes_before_and_after(capsys):
    pages = _pages(12)
    for p in pages:
        p["text_excerpt"] = (NAV + " " + " ".join(f"service{p['url'][-2:]}text{j}" for j in range(150)))[:1500]
    old_pages = [{"url": p["url"], "title": p["title"], "h1": p["h1"][0], "h2": p["h2"][:8], "text": p["text_excerpt"][:900]} for p in pages]
    new_pages = wi.page_digest(pages)
    old_ev = {"provider": "SerpApi", "location": "Austin, Texas, United States", "queries": [
        {"q": f"query {i}", "engine": "google", "retrieved_at": "2026-12-01T10:00:00.123456+00:00", "from_cache": False} for i in range(8)]}
    new_ev = serp_research.search_evidence_for_ai(old_ev)
    rec = [{"name": f"Best Dentist {i} in Austin | Smile", "domain": f"c{i}.com", "status": "Verified Competitor", "verified": True, "classification": "d",
            "serp_evidence": [{"provider": "serpapi", "query": f"dentist austin {i}", "location": "Austin, Texas, United States", "position": i,
                               "ad_title": None, "retrieved_at": "2026-12-01T10:00:00.123456+00:00"}], "service_evidence": []} for i in range(8)]
    old_comp = {"counts": {}, "competitors": [{k: r[k] for k in ("name", "domain", "status", "verified")} | {"origin": r["classification"],
                                                                                                     "evidence": r["serp_evidence"][:1]} for r in rec]}
    new_comp = serp_research.competitor_evidence_for_ai({"counts": {}, "records": rec})
    payload = _payload(6)
    old_kws = [[k[0], k[1], None] for k in payload["keyword_table"]["keywords_by_service"]["Service 0"]]
    new_kws = [k[0] if k[1] is None else [k[0], k[1], None] for k in payload["keyword_table"]["keywords_by_service"]["Service 0"]]
    camp_negs = [f"negative phrase number {i}" for i in range(40)]
    ads = [AD(i) for i in range(7)]
    rows = [("EXTRACT_SERVICES pages", old_pages, new_pages), ("search_evidence (spec)", old_ev, new_ev), ("competitor_evidence (spec)", old_comp, new_comp),
            ("top_keywords of one service", old_kws, new_kws),
            ("AD_GROUP_CONTENT campaign block", {"campaign_negatives": camp_negs, "campaign_name": "c"}, {"campaign_name": "c"}),
            ("FIX_ADS ads", ads, ads[:1])]
    with capsys.disabled():
        print("\npurpose / part                      before  after")
        for name, a, b in rows:
            print(f"{name:34} {_js(a):7} {_js(b):6}")
    assert all(_js(b) < _js(a) for n, a, b in rows if n != "EXTRACT_SERVICES pages")
    # same size by design (the 900-character cap stays): what changes is that the freed room carries content, not navigation
    assert all("Skip to content" in p["text"] for p in old_pages) and not any("Skip to content" in p["text"] for p in new_pages)
