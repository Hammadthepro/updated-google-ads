"""Tightly themed ad groups: 5-20 related keywords, one service, one geography, no (near-)duplicates, no overlap, no filler."""
from __future__ import annotations

import pytest

from app.core.errors import ValidationFailed
from app.services import ad_group_rules as R
from app.services import plan_editor
from app.services.consolidation import _split_if_justified, consolidate_group

SERVICES = ["Drain Cleaning", "Water Heater Repair", "Plumbing"]


def kws(*texts, mt="PHRASE"):
    return [{"text": t, "match_type": mt} for t in texts]


def test_counts_unique_texts_so_phrase_and_exact_of_one_keyword_count_once():
    g = kws("drain cleaning", "drain cleaning service") + kws("drain cleaning", mt="EXACT")
    r = R.assess_group("Drain Cleaning", g, SERVICES, service="Drain Cleaning")
    assert r["keyword_count"] == 2 and r["criteria_count"] == 3


def test_fewer_than_five_is_reported_as_needing_research_never_filled():
    r = R.assess_group("Drain Cleaning", kws("drain cleaning", "drain cleaning service", "clogged drain cleaning"), SERVICES, service="Drain Cleaning")
    assert r["status"] == "too_few" and "further keyword research" in r["status_reason"] and "never added" in r["status_reason"]
    ex = R.assess_group("Drain Cleaning", kws("drain cleaning"), SERVICES, service="Drain Cleaning", exception="Niche service: only 1 term has volume")
    assert ex["status"] == "exception" and "documented exception" in ex["status_reason"]


def test_five_to_twenty_is_ok_and_over_twenty_is_too_many():
    ok = R.assess_group("Drain Cleaning", kws(*[f"drain cleaning {w}" for w in "a b c d e".split()]), SERVICES, service="Drain Cleaning")
    assert ok["status"] == "ok" and ok["keyword_count"] == 5
    many = R.assess_group("Drain Cleaning", kws(*[f"drain cleaning option{i}" for i in range(21)]), SERVICES, service="Drain Cleaning")
    assert many["status"] == "too_many" and many["keyword_count"] == 21


def test_near_duplicates_off_theme_services_and_mixed_places_are_detected():
    r = R.assess_group("Drain Cleaning", kws("drain cleaning denver", "drain cleanings denver", "water heater repair",
                                             "drain cleaning boston", "drain cleaning cost"), SERVICES, service="Drain Cleaning")
    assert r["near_duplicates"] == [{"keyword": "drain cleanings denver", "duplicate_of": "drain cleaning denver"}]
    assert r["off_theme"] == [{"keyword": "water heater repair", "names_service": "water heater repair"}]
    assert r["mixed_locations"] and set(r["places"]) == {"denver", "boston"}


def test_overlaps_across_groups_include_near_duplicates():
    groups = [{"name": "A", "keywords": kws("drain cleaning service")}, {"name": "B", "keywords": kws("service drain cleaning")},
              {"name": "C", "keywords": kws("plumber")}]
    ov = R.cross_group_overlaps(groups)
    assert len(ov) == 1 and ov[0]["ad_groups"] == ["A", "B"] and ov[0]["exact"] is False


def test_validation_issues_block_over_twenty_and_warn_on_thin_off_theme_or_mixed_groups():
    groups = [{"name": "Big", "service": "Drain Cleaning", "keywords": [(f"drain cleaning x{i}", "PHRASE") for i in range(22)]},
              {"name": "Thin", "service": "Plumbing", "keywords": [("plumbing repair", "PHRASE")]},
              {"name": "Excused", "service": "Plumbing", "keywords": [("plumbing", "EXACT")]}]
    groups = [{**g, "keywords": [{"text": t, "match_type": m} for t, m in g["keywords"]]} for g in groups]
    errors, warnings = R.validation_issues(groups, SERVICES, {"Excused": "Only one keyword has measurable volume in this area"}, lo=5, hi=20)
    assert [e["code"] for e in errors] == ["AD_GROUP_TOO_MANY_KEYWORDS"]
    codes = [(w["code"], w["field"]) for w in warnings]
    assert ("AD_GROUP_TOO_FEW_KEYWORDS", "Thin") in codes and not any(f == "Excused" for _, f in codes)


def test_strength_uses_measured_metrics_only_and_ranks_unmeasured_last():
    measured = {"avg_monthly_searches": 50, "relevance_score": 0.2}
    unmeasured = {"avg_monthly_searches": None, "relevance_score": 0.9}
    assert R.strength(measured) > R.strength(unmeasured) > R.strength(None)


def _table(service, texts, vols=None):
    return [{"keyword": t, "label": "SERVICE", "service": service, "avg_monthly_searches": (vols or {}).get(t)} for t in texts]


def test_consolidation_keeps_strongest_measured_first_drops_near_duplicates_and_cross_group_overlap():
    texts = ["drain cleaning", "drain cleaning service", "drain cleaning services", "emergency drain cleaning", "drain cleaning cost"]
    table = _table("Drain Cleaning", texts, {"drain cleaning cost": 900, "drain cleaning": 500})
    side = {"name": "Drain Cleaning", "service": "Drain Cleaning", "landing_page": "https://x.example/drain",
                         "keywords": kws(*texts), "negatives": [], "ads": []}
    seen: set = set()
    g, info = consolidate_group(side, table, [], seen)
    got = [k["text"] for k in g["keywords"]]
    assert got[:2] == ["drain cleaning cost", "drain cleaning"]  # measured volume first
    assert "drain cleaning services" not in got and any("near-duplicate" in d["reason"] for d in info["dropped"])
    other = {"name": "Drain 2", "service": "Drain Cleaning", "landing_page": "https://x.example/drain",
                          "keywords": kws("service drain cleaning"), "negatives": [], "ads": []}
    g2, info2 = consolidate_group(other, table + _table("Drain Cleaning", ["service drain cleaning"]), [], seen)
    assert g2["keywords"] == [] and "another ad group" in info2["dropped"][0]["reason"]


def test_more_than_twenty_strong_keywords_split_by_theme_only_when_each_theme_has_five():
    emerg = [f"emergency drain cleaning {w}" for w in "now today tonight fast quick open".split()]
    cost = [f"drain cleaning cost {w}" for w in "average typical estimate local small large".split()]
    core = [f"drain cleaning {w}" for w in "company contractor specialist team pros experts technician crew local1 local2".split()]
    texts = emerg + cost + core  # 22 strong keywords
    side = {"name": "Drain Cleaning", "service": "Drain Cleaning", "landing_page": "https://x.example/d", "keywords": kws(*texts),
                         "negatives": [], "ads": []}
    seen: set = set()
    g, info = consolidate_group(side, _table("Drain Cleaning", texts), [], seen)
    assert len({k["text"] for k in g["keywords"]}) == 20 and len(info["overflow"]) == 2
    parts = _split_if_justified(g, info, seen)
    assert len(parts) == 3 and all(5 <= len({k["text"] for k in p["keywords"]}) <= 20 for p, _ in parts)
    assert {p["name"] for p, _ in parts} == {"Drain Cleaning", "Drain Cleaning — Emergency", "Drain Cleaning — Pricing & quotes"}
    # not justified: one theme would be too small -> keep the strongest 20, the rest are dropped with the reason
    texts2 = [f"drain cleaning {w}" for w in "a b c d e f g h i j k l m n o p q r s t u".split()] + ["emergency drain cleaning"]
    side2 = {**side, "keywords": kws(*texts2)}
    g2, info2 = consolidate_group(side2, _table("Drain Cleaning", texts2), [], set())
    parts2 = _split_if_justified(g2, info2, set())
    assert len(parts2) == 1 and len({k["text"] for k in parts2[0][0]["keywords"]}) == 20
    assert any("sub-theme split is not justified" in d["reason"] for d in parts2[0][1]["dropped"])


def test_plan_editor_records_and_clears_a_documented_exception():
    draft = {"campaign_name": "C", "ad_groups": [{"name": "Thin", "service": "Plumbing", "keywords": kws("plumbing"), "ads": [], "landing_page": "https://x"}]}
    d, log, _ = plan_editor.apply(draft, "CAMPAIGN", [{"op": "set_keyword_exception", "ad_group": "Thin", "reason": "Only one term has measured volume here"}])
    assert d["ad_group_exceptions"] == {"Thin": "Only one term has measured volume here"} and "exception" in log[0]
    with pytest.raises(ValidationFailed):
        plan_editor.apply(draft, "CAMPAIGN", [{"op": "set_keyword_exception", "ad_group": "Thin", "reason": "short"}])
    d2, _, _ = plan_editor.apply(d, "CAMPAIGN", [{"op": "set_keyword_exception", "ad_group": "Thin", "reason": ""}])
    assert d2["ad_group_exceptions"] == {}


def test_split_ad_groups_get_their_own_headlines_instead_of_a_copied_ad():
    from app.services.ad_group_rules import keyword_headline
    near = [f"braces near me {w}" for w in "open now best top kids".split()]
    cost = [f"braces cost {w}" for w in "frisco tx average adults kids monthly".split()]
    core = [f"braces {w}" for w in "orthodontist clinic specialist team experts invisible clear metal ceramic adult kids".split()]
    texts = near + cost + core
    parent_ad = {"headlines": ["Braces in Frisco TX", "Affordable Braces Near Me", "Braces Cost Near Me", "Flexible Payment Plans",
                               "Adult Braces Frisco", "Schedule a Consultation"], "descriptions": ["d1", "d2"], "path1": "braces"}
    side = {"name": "Braces", "service": "Braces", "landing_page": "https://x.example/b", "keywords": kws(*texts), "negatives": [], "ads": [parent_ad]}
    seen: set = set()
    g, info = consolidate_group(side, _table("Braces", texts), [], seen)
    parts = _split_if_justified(g, info, seen)
    ads = {p["name"]: p["ads"][0] for p, _ in parts}
    assert ads["Braces"] == parent_ad                                 # the core group keeps the reviewed parent ad
    pricing = ads["Braces — Pricing & quotes"]
    assert pricing["headlines"][0] == keyword_headline(next(k["text"] for p, _ in parts if p["name"].endswith("quotes") for k in p["keywords"]))
    assert "Braces Cost Frisco TX" in pricing["headlines"] or any(h.startswith("Braces Cost") for h in pricing["headlines"])
    assert "Braces in Frisco TX" in pricing["headlines"] and pricing["descriptions"] == ["d1", "d2"] and pricing["path1"] == "braces"
    assert len({tuple(a["headlines"]) for a in ads.values()}) == len(ads)  # no two split groups share an identical ad
    assert all(3 <= len(a["headlines"]) <= 15 and all(len(h) <= 30 for h in a["headlines"]) for a in ads.values())


def test_keyword_headline_capitalises_words_and_state_codes():
    from app.services.ad_group_rules import keyword_headline
    assert keyword_headline("dentist frisco tx") == "Dentist Frisco TX"
    assert keyword_headline("braces for adults near me") == "Braces for Adults Near Me"


def test_the_business_own_capitalised_names_are_not_flagged_as_shouting():
    from app.services.ad_policy import caps_from, policy_issues_for_text
    own = caps_from(["We use CEREC technology to mill your crown in our office"])
    assert "CEREC" in own
    assert policy_issues_for_text("CEREC Crowns in One Visit", "headline", own) == []
    assert policy_issues_for_text("BEST Crowns in One Visit", "headline", own)      # real shouting is still flagged
    assert policy_issues_for_text("CEREC Crowns in One Visit", "headline")           # unknown without the business's own wording
