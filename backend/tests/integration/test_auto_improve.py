"""Autonomous Challenger: Main AI → Challenger → automatic revisions → validation → final human review (Software Pro regression)."""
from __future__ import annotations

from types import SimpleNamespace

from app.db.session import session_scope
from app.models import Approval, CampaignPlan, ChallengerResolution, ValidationRun
from app.services import auto_improve
from app.services import challenger_resolution as cr
from tests.conftest import ADMIN, Api
from tests.integration.test_intake_budget_targets import _setup

KW = ["ai development services", "ai development company", "custom ai development", "machine learning development services",
      "hire ai developers", "ai software development"]


def _draft(path2="machine-learning-services"):
    return {"campaign_name": "Software Pro — AI", "bidding_strategy": "MAXIMIZE_CLICKS", "campaign_negatives": ["jobs", "free"],
            "use_call_asset": True, "sitelinks": [{"text": "Contact", "url": "https://sdp.example/contact"}, {"text": "AI", "url": "https://sdp.example/ai"}],
            "ad_groups": [{"name": "AI Development", "service": "AI & Machine Learning Development", "landing_page": "https://sdp.example/ai",
                           "keywords": [{"text": k, "match_type": m} for k in KW for m in ("EXACT", "PHRASE")], "negatives": [],
                           "ads": [{"headlines": ["AI Development Services", "Custom AI Models", "Machine Learning Experts"],
                                    "descriptions": ["Senior engineers build your AI products.", "Talk to our ML team about your project."],
                                    "path1": "ai", "path2": path2}]}]}


EV = {"verified_claims": ["Senior engineers with 10 years of AI experience", "US-based development team"],
      "services": ["AI & Machine Learning Development", "Custom Software Development"],
      "eligible_keywords": {"ai consulting services", *KW}, "known_pages": {"https://sdp.example/ai", "https://sdp.example/contact"}}


def test_display_path_over_15_characters_is_shortened_and_the_final_url_is_never_touched():
    d, log = auto_improve.technical_fixes(_draft(), "CAMPAIGN")
    ad = d["ad_groups"][0]["ads"][0]
    assert ad["path2"] == "machine" and len(ad["path2"]) <= 15 and log and "final URL is unchanged" in log[0]
    assert d["ad_groups"][0]["landing_page"] == "https://sdp.example/ai"
    assert auto_improve.fix_path("ml-development") == "ml-development" and auto_improve.fix_path("ai-machine-learning") == "ai-machine"
    long = _draft()
    long["ad_groups"][0]["ads"][0]["headlines"].append("Enterprise Machine Learning Development Partner")  # 47 characters
    d2, log2 = auto_improve.technical_fixes(long, "CAMPAIGN")
    assert all(len(h) <= 30 for h in d2["ad_groups"][0]["ads"][0]["headlines"]) and any("over 30" in x for x in log2)


def test_false_positives_are_rejected_with_the_reason():
    d = _draft("ml")
    exact_phrase = {"category": "KEYWORD_OVERLAP", "severity": "MEDIUM", "target": "ai development services",
                    "message": "'ai development services' is duplicated as EXACT and PHRASE: redundant, remove one",
                    "fix": [{"op": "remove_keyword", "ad_group": "AI Development", "text": "ai development services", "match_type": "PHRASE"}]}
    assert cr.screen(exact_phrase, d, evidence=EV)["verdict"] == "false_positive"
    paraphrase = {"category": "UNSUPPORTED_CLAIM", "severity": "HIGH", "message": "'Senior AI engineers with 10 years experience' is unverified"}
    assert cr.screen(paraphrase, d, evidence=EV)["verdict"] == "false_positive"
    new_claim = {"category": "UNSUPPORTED_CLAIM", "severity": "HIGH", "message": "'Award-winning #1 agency in New York' is unverified"}
    assert cr.screen(new_claim, d, evidence=EV) is None  # a genuinely new claim stays a finding
    invented = {"category": "POLICY", "severity": "HIGH", "message": "AI ads must include a disclosure that results may vary",
                "suggestion": "Add a disclaimer to every description"}
    assert cr.screen(invented, d, evidence=EV)["verdict"] == "invented_policy"
    satisfied = {"category": "OTHER", "severity": "LOW", "message": "No call option", "suggestion": "Add a call asset"}
    assert cr.screen(satisfied, d, evidence=EV)["verdict"] == "already_satisfied"


def test_justified_findings_are_applied_and_budget_changes_are_left_to_the_team():
    report = {"performed": True, "verdict": "REVISE", "objections": [
        {"category": "MISSING_EXCLUSION", "severity": "MEDIUM", "message": "Learners will click", "suggestion": "Add negative 'course'",
         "fix": [{"op": "add_negative", "text": "course"}]},
        {"category": "BUDGET", "severity": "HIGH", "message": "Budget too low for the goal", "suggestion": "Raise to $3,600",
         "fix": [{"op": "set_budget", "monthly_budget": 3600}]},
        {"category": "MISSING_EXCLUSION", "severity": "MEDIUM", "message": "Exclude ai", "suggestion": "Add negative 'ai'",
         "fix": [{"op": "add_negative", "text": "ai"}]},  # would block every keyword
        {"category": "LANDING_PAGE", "severity": "MEDIUM", "message": "Use a dedicated page", "suggestion": "use https://sdp.example/ai-ml-solutions",
         "fix": [{"op": "set_landing_page", "ad_group": "AI Development", "url": "https://sdp.example/ai-ml-solutions"}]},  # not a real page
    ]}
    d, applied, rejected, unresolved = auto_improve.improve_findings(report, _draft("ml"), "CAMPAIGN", EV)
    assert [a["changes"] for a in applied] == [["Added negative keyword 'course'"]] and "course" in d["campaign_negatives"]
    assert [r["verdict"] for r in rejected] == ["conflicts_with_plan"]
    reasons = {u["category"]: u["reason"] for u in unresolved}
    assert "authorization" in reasons["BUDGET"] and "not a page found" in reasons["LANDING_PAGE"]


def test_the_cycle_is_bounded_and_the_challenger_reviews_the_revised_version(db):
    from sqlalchemy import select
    from app.models import Business
    seeded = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    from app.models import Task
    t = Task(client_id=seeded.client_id, business_id=seeded.id, task_type="BUILD_CAMPAIGN", status="RUNNING")
    db.add(t)
    db.flush()
    task = SimpleNamespace(id=t.id, plan_id=None)
    plan = CampaignPlan(task_id=t.id, client_id=seeded.client_id, business_id=seeded.id, scope="CAMPAIGN", version=1, draft=_draft(),
                        challenger={"performed": True, "verdict": "REVISE", "reviewed_version": 1, "objections": [
                            {"category": "MISSING_EXCLUSION", "severity": "MEDIUM", "message": "x", "suggestion": "Add negative 'course'",
                             "fix": [{"op": "add_negative", "text": "course"}]}]}, status="CHALLENGED", source_type="MOCK")
    db.add(plan)
    db.flush()
    calls = []

    def review(p):
        calls.append(p.version)
        return {"performed": True, "verdict": "REVISE", "objections": [  # the re-review repeats a satisfied suggestion
            {"category": "MISSING_EXCLUSION", "severity": "MEDIUM", "message": "x", "suggestion": "Add negative 'course'",
             "fix": [{"op": "add_negative", "text": "course"}]}]}
    biz = SimpleNamespace(verified_claims=EV["verified_claims"], services=[])
    final, rec = auto_improve.run(db, task, plan, biz, review=review, keyword_table=[], known_pages=list(EV["known_pages"]))
    assert calls == [2] and rec["reviews"] == 2 and len(rec["rounds"]) == 2  # one re-review of the revised version, then stop
    assert rec["rounds"][1]["rejected"][0]["verdict"] == "redundant"  # the repeat is not applied twice
    assert final.version == 2 and final.challenger["reviewed_version"] == 2 and final.draft["ad_groups"][0]["ads"][0]["path2"] == "machine"
    assert task.plan_id == final.id and plan.status == "SUPERSEDED"
    db.flush()
    rows = db.query(ChallengerResolution).filter(ChallengerResolution.task_id == t.id).all()
    actions = [r.action for r in rows]
    assert actions == ["applied", "rejected"]
    db.rollback()


def test_a_build_runs_the_cycle_and_validates_the_version_it_submits():
    admin = Api(ADMIN)
    c, b = _setup(admin)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"monthly_budget": 1500, "weekly_target": 2, "services": ["Drain Cleaning"]}}).json()
    assert t["status"] in ("AWAITING_APPROVAL", "VALIDATION_FAILED"), (t["status"], t["error"])
    step = next(s for s in t["steps"] if s["name"] == "AI challenger")
    with session_scope() as db:
        plan = db.get(CampaignPlan, t["plan_id"])
        rec = (plan.challenger or {}).get("auto_improvement")
        vr = db.query(ValidationRun).filter(ValidationRun.task_id == t["id"]).order_by(ValidationRun.created_at.desc()).first()
        appr = db.get(Approval, t["approval_id"]) if t.get("approval_id") else None
    assert rec is not None and rec["final_version"] == plan.version and "applied automatically" in step["summary"] or "not performed" in step["summary"]
    assert not any(e["code"] in ("AD_LENGTH", "NO_AD_SCHEDULE") for e in vr.errors)  # fixed in code / explicit default schedule
    if appr is not None:
        assert (appr.context or {}).get("plan_id", plan.id) == plan.id  # the approval carries the final, revalidated version


# ------------------------------------------------------------------ dental campaign regressions (Challenger reasoning)
DENTAL = {"campaign_name": "Dental", "bidding_strategy": "MAXIMIZE_CLICKS", "campaign_negatives": ["jobs"], "use_call_asset": True, "sitelinks": [],
          "ad_groups": [{"name": "Dental Implants", "service": "Dental Implants", "landing_page": "https://dental.example/implants",
                         "keywords": [{"text": t, "match_type": m} for t in ("dental implants", "dental implants cost", "implant dentist",
                                                                               "tooth implant", "dental implant price", "free implant consultation")
                                      for m in ("EXACT", "PHRASE")], "negatives": [],
                         "ads": [{"headlines": ["Dental Implants", "Book A Consultation", "Local Implant Dentist"],
                                  "descriptions": ["Implants placed by our dentists.", "Free implant consultation. Book online."], "path1": "implants", "path2": ""}]}]}
DEV = {"verified_claims": ["Free implant consultation", "Family-owned practice since 2004"], "services": ["Dental Implants", "Teeth Whitening"],
       "eligible_keywords": set(), "known_pages": set(), "offers_free": True, "business_hours_verified": False, "values_configured": False,
       "conversion_bidding_supported": False}


def _o(category, message, suggestion="", fix=None, target=""):
    return {"category": category, "severity": "MEDIUM", "message": message, "suggestion": suggestion, "target": target, "fix": fix or []}


def test_dental_false_positives_are_rejected_against_the_evidence():
    cases = {
        "value bidding without values": _o("MEASUREMENT", "Bidding leaves value on the table", "Switch to Maximize conversion value with a target ROAS"),
        "keyword already removed": _o("IRRELEVANT_KEYWORD", "'dental implants near me free' attracts bargain hunters", "Remove 'dental implants near me free'"),
        "negative blocks own keyword": _o("MISSING_EXCLUSION", "Block implant shoppers", "Add negative 'implants'", [{"op": "add_negative", "text": "implants"}]),
        "exact + phrase": _o("KEYWORD_OVERLAP", "'dental implants' is duplicated in EXACT and PHRASE: redundant bidding", "Remove the phrase version",
                             [{"op": "remove_keyword", "ad_group": "Dental Implants", "text": "dental implants", "match_type": "PHRASE"}], "dental implants"),
        "unsupported hours": _o("OTHER", "Ads run at night", "Schedule ads Monday-Friday 9am to 5pm during business hours"),
        "price searches": _o("IRRELEVANT_KEYWORD", "'dental implants cost' is irrelevant price shopping", "Add 'dental implants cost' as a negative"),
        "free is a real offer": _o("MISSING_EXCLUSION", "Freebie seekers", "Add negative 'free'", [{"op": "add_negative", "text": "free"}]),
        "unsupported expert claim": _o("AD_MESSAGING", "Ads lack authority", "Use 'Board-Certified Implant Specialists'",
                                       [{"op": "edit_ad", "ad_group": "Dental Implants", "index": 0, "headlines": ["Board-Certified Specialists", "Dental Implants", "Book Today"]}]),
    }
    for name, o in cases.items():
        verdict = cr.screen(o, DENTAL, evidence=DEV)
        assert verdict is not None, name
    d, applied, rejected, unresolved = auto_improve.improve_findings({"objections": list(cases.values())}, DENTAL, "CAMPAIGN", DEV)
    assert applied == [] and d == DENTAL  # none of them changed the plan
    assert len(rejected) == len(cases)
    # a genuinely useful one is still applied
    good = _o("MISSING_EXCLUSION", "Students search for training", "Add negative 'course'", [{"op": "add_negative", "text": "course"}])
    d2, applied2, _, _ = auto_improve.improve_findings({"objections": [good]}, DENTAL, "CAMPAIGN", DEV)
    assert applied2 and "course" in d2["campaign_negatives"] and not auto_improve.conflicts(d2, "CAMPAIGN")


def test_ad_copy_findings_are_rewritten_by_the_main_ai_for_only_the_affected_group():
    report = {"objections": [_o("AD_MESSAGING", "In 'Dental Implants' the ad says 'Book A Consultation' twice-weak call to action",
                                "Make the call to action specific")]}
    calls = []

    def revise(group, findings):
        calls.append((group["name"], len(findings)))
        return [{"headlines": ["Dental Implants", "Implant Consults This Week", "Local Implant Dentist"],
                 "descriptions": ["Implants placed by our dentists.", "Free implant consultation. Book online."], "path1": "implants", "path2": ""}]
    unresolved = [{"key": cr.objection_key(report["objections"][0]), "category": "AD_MESSAGING", "message": report["objections"][0]["message"],
                   "suggestion": "", "severity": "MEDIUM", "reason": "no precise edit"}]
    d, applied, left = auto_improve.revise_ads(DENTAL, "CAMPAIGN", unresolved, report, revise)
    assert calls == [("Dental Implants", 1)] and applied and not left
    assert d["ad_groups"][0]["ads"][0]["headlines"][1] == "Implant Consults This Week" and DENTAL["ad_groups"][0]["ads"][0]["headlines"][1] == "Book A Consultation"
    bad = lambda g, f: [{"headlines": ["Call (555) 201-0000", "Implants", "Dentist"], "descriptions": ["a b c d e", "f g h i j"]}]  # noqa: E731
    d3, applied3, left3 = auto_improve.revise_ads(DENTAL, "CAMPAIGN", unresolved, report, bad)
    assert not applied3 and left3 and d3["ad_groups"][0]["ads"] == DENTAL["ad_groups"][0]["ads"]  # a rewrite that fails the checks is not used


# ------------------------------------------------------------------ Kainer Vet: unsupported claims, landing pages, readiness
def test_unsupported_same_day_and_specialist_claims_are_removed_and_verified_claims_are_kept():
    d = {"ad_groups": [{"name": "Emergency Dental", "ads": [{"headlines": ["Emergency Pet Dental", "Same-Day Dental Extractions", "Board-Certified Specialists",
                                                                         "Book A Vet Visit"],
                                                            "descriptions": ["Family-owned since 2004.", "Our dental specialists treat pain fast.",
                                                                             "Book your visit online today."]}]}]}
    out, applied, queued = auto_improve.scrub_claims(d, "CAMPAIGN", ["Family-owned since 2004"])
    ad = out["ad_groups"][0]["ads"][0]
    assert ad["headlines"] == ["Emergency Pet Dental", "Book A Vet Visit"] or len(ad["headlines"]) >= 2
    texts = ad["headlines"] + ad["descriptions"]
    assert not any(w in " ".join(texts).lower() for w in ("same-day", "specialist", "board-certified")) or queued
    assert "Family-owned since 2004." in ad["descriptions"]  # a verified claim stays
    assert {c for a in applied for c in a["changes"]} and all(a["category"] == "UNSUPPORTED_CLAIM" for a in applied)
    tight = {"ad_groups": [{"name": "G", "ads": [{"headlines": ["Same-Day Extractions", "Vet Dental", "Book Now"], "descriptions": ["a b c.", "d e f."]}]}]}
    out2, applied2, queued2 = auto_improve.scrub_claims(tight, "CAMPAIGN", [])
    assert not applied2 and queued2 and queued2[0]["item"]["category"] == "UNSUPPORTED_CLAIM"  # minimum reached: a targeted Main AI rewrite


def test_landing_page_is_verified_on_the_live_site_before_it_is_rejected(monkeypatch):
    from app.services import crawler_service
    ev = {**EV, "known_pages": {"https://sdp.example/ai"}}
    monkeypatch.setattr(crawler_service, "check_url", lambda u: {"ok": True, "redirected_elsewhere": False})
    assert auto_improve._check_edit({"op": "set_landing_page", "ad_group": "AI Development", "url": "https://sdp.example/ai-services"}, _draft("ml"), "CAMPAIGN", ev) is None
    monkeypatch.setattr(crawler_service, "check_url", lambda u: {"ok": True, "redirected_elsewhere": True})
    assert "redirects" in auto_improve._check_edit({"op": "set_landing_page", "ad_group": "AI Development", "url": "https://sdp.example/x"}, _draft("ml"), "CAMPAIGN", ev)


def test_measurement_and_budget_findings_are_not_left_as_team_decisions(db):
    from sqlalchemy import select
    from app.models import Business, Task
    seeded = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    t = Task(client_id=seeded.client_id, business_id=seeded.id, task_type="BUILD_CAMPAIGN", status="RUNNING")
    db.add(t)
    db.flush()
    objs = [_o("MEASUREMENT", "No conversion tracking is configured", "Set up conversion tracking"),
            _o("BUDGET", "Budget is low for the goal", "Consider more budget"),
            _o("OTHER", "Consider seasonal messaging", "Mention winter"), _o("OTHER", "Consider seasonal messaging", "Mention winter")]
    clean = _draft("ml")
    clean["ad_groups"][0]["ads"][0]["headlines"] = ["AI Development Services", "Custom AI Models", "Talk To Our ML Team"]  # no unsupported claim
    plan = CampaignPlan(task_id=t.id, client_id=seeded.client_id, business_id=seeded.id, scope="CAMPAIGN", version=1, draft=clean,
                        challenger={"performed": True, "verdict": "REVISE", "objections": objs}, status="CHALLENGED", source_type="MOCK")
    db.add(plan)
    db.flush()
    biz = SimpleNamespace(verified_claims=[], services=[], business_hours={})
    _final, rec = auto_improve.run(db, SimpleNamespace(id=t.id, plan_id=None), plan, biz, review=lambda p: {"performed": False},
                                   keyword_table=[], known_pages=[])
    assert [u["category"] for u in rec["readiness_warnings"]] == ["MEASUREMENT"]  # a fact for the review, not a decision
    assert [u["category"] for u in rec["budget_notes"]] == ["BUDGET"]             # handled in the budget section
    assert [u["message"] for u in rec["unresolved"]] == ["Consider seasonal messaging"]  # each open point once
    db.rollback()
