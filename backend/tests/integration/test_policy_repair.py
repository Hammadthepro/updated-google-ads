"""Google Ads policy violations at validate-only (Kainer Vet: "emergency dental extractions near me" rejected in EXACT and PHRASE,
mutate_operations[79] / [80]). Google's PolicyViolationDetails are kept; the keyword is removed in both match types; the campaign is
validated again; a category-wide restriction stays a visible blocker. Nothing is published and no exemption is requested."""
from __future__ import annotations

from google.ads.googleads.v26.errors.types import errors as gerr

from app.adapters import registry
from app.adapters.base import InvalidInput
from app.adapters.google_ads.real import failure_details
from app.db.session import session_scope
from app.models import CampaignPlan, ValidationRun
from app.services import draft_repairs
from tests.conftest import ADMIN, Api
from tests.integration.test_intake_budget_targets import _setup

TARGET = "drain cleaning columbus near me"  # a keyword the mock draft contains (in EXACT and PHRASE)
POLICY = {"external_policy_name": "Healthcare and medicines", "external_policy_description": "Restricted healthcare content",
          "is_exemptible": True, "policy_key": {"policy_name": "HEALTHCARE_RESTRICTED", "violating_text": "emergency dental extractions"}}


def test_full_policy_violation_details_are_extracted_from_the_real_error():
    pb = gerr.GoogleAdsFailure.pb()()
    e = pb.errors.add()
    e.message = "A policy was violated. See PolicyViolationDetails for more detail."
    e.error_code.policy_violation_error = 2
    v = e.details.policy_violation_details
    v.external_policy_name, v.external_policy_description, v.is_exemptible = "Healthcare and medicines", "Restricted healthcare content", True
    v.key.policy_name, v.key.violating_text = "HEALTHCARE_RESTRICTED", "emergency dental extractions"
    el = e.location.field_path_elements.add()
    el.field_name, el.index = "mutate_operations", 79

    class Exc(Exception):
        failure, request_id = pb, "REQ-79"
    g = failure_details(Exc())
    err = g["errors"][0]
    assert err["code"].startswith("policy_violation_error.") and err["field_path"] == "mutate_operations[79]"
    assert err["policy"] == {**POLICY}  # name, description, exemptible, key: nothing dropped, nothing guessed
    assert g["request_id"] == "REQ-79"


def _rejecting(target: str, policy: dict, monkeypatch, *, also=()):
    """The fake adapter's validate-only answers like Google when the batch still contains the rejected keyword(s)."""
    ads = registry.get("google_ads")
    real = ads.mutate
    calls = []

    def mutate(customer_id, operations, *, validate_only=False, **kw):
        bad = [i for i, o in enumerate(operations) if o.get("resource") == "ad_group_criterion"
               and ((o.get("fields") or {}).get("keyword") or {}).get("text") in (target, *also) and not (o.get("fields") or {}).get("negative")]
        calls.append(len(bad))
        if validate_only and bad:
            raise InvalidInput("Google Ads rejected the request", adapter="fake", details={"google_ads": {"request_id": "REQ-1", "errors": [
                {"code": "policy_violation_error.POLICY_ERROR", "message": "A policy was violated. See PolicyViolationDetails for more detail.",
                 "field_path": f"mutate_operations[{i}].ad_group_criterion_operation[0].create[0].keyword[0].text[0]", "trigger": "", "policy": policy}
                for i in bad]}})
        return real(customer_id, operations, validate_only=validate_only, **kw)
    monkeypatch.setattr(ads, "mutate", mutate)
    return calls


def test_two_match_type_violations_on_one_keyword_are_removed_and_the_campaign_revalidated(monkeypatch):
    admin = Api(ADMIN)
    c, b = _setup(admin)
    # the first keyword the draft will contain is rejected in both match types
    calls = _rejecting(TARGET, POLICY, monkeypatch)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"monthly_budget": 1500, "weekly_target": 2, "services": ["Drain Cleaning"]}}).json()
    with session_scope() as db:
        plan = db.get(CampaignPlan, t["plan_id"])
        reps = (plan.competition or {}).get("policy_repairs") or []
        kws = {k["text"] for g in plan.draft["ad_groups"] for k in g["keywords"]}
        vr = db.query(ValidationRun).filter(ValidationRun.task_id == t["id"]).order_by(ValidationRun.created_at.desc()).first()
    assert reps and reps[0]["removed"], reps  # the repair ran on a keyword the draft really contained
    r = reps[0]["removed"][0]
    assert r["keyword"] == TARGET and set(r["match_types"]) == set(r["match_types_removed"]) and len(r["operations"]) == len(r["match_types"])
    assert r["policy"]["external_policy_name"] == "Healthcare and medicines" and r["policy"]["is_exemptible"] is True  # kept for the audit
    assert r["policy"]["policy_key"]["violating_text"] == "emergency dental extractions" and r["request_id"] == "REQ-1"
    assert TARGET not in kws and calls[-1] == 0  # revalidated without the keyword
    assert not any(e["code"] == "GOOGLE_POLICY" for e in vr.errors)
    assert t["status"] in ("AWAITING_APPROVAL", "VALIDATION_FAILED")  # still the human approval: nothing published, no exemption requested


def test_category_wide_restriction_removes_nothing_and_stays_a_blocker():
    draft = {"ad_groups": [{"name": "Emergency", "keywords": [{"text": t, "match_type": m} for t in ("a b", "c d", "e f", "g h") for m in ("EXACT", "PHRASE")]}]}
    errs = [{"code": "GOOGLE_POLICY", "google": {"resource": "ad_group_criterion", "keyword": t, "match_type": "EXACT", "ad_group": "Emergency",
                                                 "operation_index": i, "policy": POLICY}} for i, t in enumerate(("a b", "c d", "e f"))]
    d, removed, kept = draft_repairs.policy_repair(draft, "CAMPAIGN", errs)
    assert removed == [] and d == draft and all(k.get("category_level") for k in kept) and "whole category or account" in kept[0]["reason"]
    one = [{"code": "GOOGLE_POLICY", "google": {"resource": "ad_group_criterion", "keyword": "a b", "match_type": m, "ad_group": "Emergency",
                                                "operation_index": i, "policy": POLICY}} for i, m in ((79, "EXACT"), (80, "PHRASE"))]
    d2, removed2, kept2 = draft_repairs.policy_repair(draft, "CAMPAIGN", one)
    assert removed2[0]["match_types_removed"] == ["EXACT", "PHRASE"] and removed2[0]["operations"] == [79, 80] and not kept2
    assert "a b" not in {k["text"] for k in d2["ad_groups"][0]["keywords"]} and removed2[0]["keywords_left"] == 3
    only = {"ad_groups": [{"name": "Solo", "keywords": [{"text": "a b", "match_type": "EXACT"}]}]}
    d3, removed3, kept3 = draft_repairs.policy_repair(only, "CAMPAIGN", [{**one[0], "google": {**one[0]["google"], "ad_group": "Solo"}}])
    assert removed3 == [] and "without keywords" in kept3[0]["reason"]  # an ad group is never emptied to pass validation
