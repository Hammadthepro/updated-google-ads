"""Deterministic repairs of a drafted plan (code, never an AI): Google's field limits, unsupported claims."""
from __future__ import annotations

from app.services import draft_repairs

KW = ["ai development services", "ai development company", "custom ai development", "machine learning development services",
      "hire ai developers", "ai software development"]


def _draft(path2="machine-learning-services"):
    return {"campaign_name": "Software Pro — AI", "bidding_strategy": "MAXIMIZE_CLICKS", "campaign_negatives": ["jobs", "free"],
            "use_call_asset": True, "sitelinks": [{"text": "Contact", "url": "https://sdp.example/contact"}, {"text": "AI", "url": "https://sdp.example/ai"}],
            "ad_groups": [{"name": "AI Development", "service": "AI & Machine Learning Development", "landing_page": "https://sdp.example/ai",
                           "keywords": [{"text": k, "match_type": m} for k in KW for m in ("EXACT", "PHRASE")], "negatives": [],
                           "ads": [{"headlines": ["AI Development Services", "Custom AI Models", "Machine Learning Team"],
                                    "descriptions": ["Senior engineers build your AI products.", "Talk to our ML team about your project."],
                                    "path1": "ai", "path2": path2}]}]}


def test_display_path_over_15_characters_is_shortened_and_the_final_url_is_never_touched():
    d, log = draft_repairs.technical_fixes(_draft(), "CAMPAIGN")
    ad = d["ad_groups"][0]["ads"][0]
    assert ad["path2"] == "machine" and len(ad["path2"]) <= 15 and log and "final URL is unchanged" in log[0]
    assert d["ad_groups"][0]["landing_page"] == "https://sdp.example/ai"
    assert draft_repairs.fix_path("ml-development") == "ml-development" and draft_repairs.fix_path("ai-machine-learning") == "ai-machine"
    long = _draft()
    long["ad_groups"][0]["ads"][0]["headlines"].append("Enterprise Machine Learning Development Partner")  # 47 characters
    d2, log2 = draft_repairs.technical_fixes(long, "CAMPAIGN")
    assert all(len(h) <= 30 for h in d2["ad_groups"][0]["ads"][0]["headlines"]) and any("over 30" in x for x in log2)


def test_unsupported_claims_are_removed_without_asking_anyone_and_verified_ones_stay():
    d = {"ad_groups": [{"name": "Emergency Dental", "ads": [{"headlines": ["Emergency Pet Dental", "Same-Day Dental Extractions", "Board-Certified Specialists",
                                                                         "Book A Vet Visit"],
                                                            "descriptions": ["Family-owned since 2004.", "Our dental specialists treat pain fast.",
                                                                             "Book your visit online today."]}]}]}
    out, log = draft_repairs.scrub_claims(d, "CAMPAIGN", ["Family-owned since 2004"])
    ad = out["ad_groups"][0]["ads"][0]
    # removed while Google's minimum (3 headlines / 2 descriptions) is kept; a claim that cannot be dropped stays for validation, which
    # reports it as a fixable error for the Main AI's ad fix
    assert "Same-Day Dental Extractions" not in ad["headlines"] and "Board-Certified Specialists" in ad["headlines"]
    assert not any("specialist" in t.lower() for t in ad["descriptions"])
    assert "Family-owned since 2004." in ad["descriptions"]  # a verified claim stays
    assert log and all(x.startswith("Removed unsupported claim") for x in log)
    tight = {"ad_groups": [{"name": "G", "ads": [{"headlines": ["Same-Day Extractions", "Vet Dental", "Book Now"], "descriptions": ["a b c.", "d e f."]}]}]}
    out2, log2 = draft_repairs.scrub_claims(tight, "CAMPAIGN", [])
    assert not log2 and out2 == tight  # Google's minimum reached: the line stays and validation reports it


def test_repair_scrubs_claims_then_fixes_limits_and_reports_what_it_changed():
    d = _draft()
    d["ad_groups"][0]["ads"][0]["headlines"] += ["Same-Day AI Delivery"]
    d["ad_groups"][0]["ads"][0]["path2"] = "machine-learning-services"
    out, log = draft_repairs.repair(d, "CAMPAIGN", [])
    ad = out["ad_groups"][0]["ads"][0]
    assert "Same-Day AI Delivery" not in ad["headlines"] and len(ad["path2"]) <= 15 and len(log) == 2
    clean, nothing = draft_repairs.repair(_draft("ml"), "CAMPAIGN", [])
    assert nothing == [] and clean == _draft("ml")
