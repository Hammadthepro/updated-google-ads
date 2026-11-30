"""AI Challenger recommendations are ADVISORY: accept / reject / defer are recorded in the audit history and never block approval.
Technical validation (deterministic Google Ads rules) still blocks an invalid version, and says which rules failed."""
from __future__ import annotations

from app.db.session import session_scope
from app.models import ActivityLog, Approval, ChallengerResolution
from app.services import validation
from tests.conftest import ADMIN, SUPER, Api
from tests.integration.test_production_workflows import _build, _first_kw, _plant_objection

HIGH = {"category": "AD_COPY", "severity": "HIGH", "target": "headlines", "message": "Headlines are generic and do not mention the city.",
        "suggestion": "Use the city name in at least two headlines.", "evidence": "0 of 15 headlines contain a location", "fix": []}


def _findings(api, t):
    r = api.get(f"/tasks/{t['id']}/challenger")
    assert r.status_code == 200, r.text
    return r.json()


def test_findings_are_labelled_advisory_with_issue_severity_reason_evidence_and_suggested_action():
    api = Api(ADMIN)
    _, _, t = _build(api, "Advisory Label Co")
    _plant_objection(t, HIGH)
    f = _findings(api, t)
    assert f["advisory"] is True and f["blocks_approval"] is False and "none of them blocks approval" in f["advisory_note"]
    item = f["findings"][0]
    assert item["advisory"] is True and item["blocks_approval"] is False
    assert item["issue"] == HIGH["message"] and item["severity"] == "HIGH" and item["reason"] == HIGH["evidence"]
    assert item["evidence"] == HIGH["evidence"] and item["suggested_action"] == HIGH["suggestion"]


def test_rejecting_or_deferring_a_high_severity_recommendation_does_not_block_approval_and_is_audited():
    api, sup = Api(ADMIN), Api(SUPER)
    _, _, t = _build(api, "Advisory Reject Co")
    _plant_objection(t, HIGH)
    key = _findings(api, t)["findings"][0]["key"]
    assert api.post(f"/tasks/{t['id']}/challenger/{key}/resolve", {"action": "reject"}).status_code == 422  # a reason is required
    r = api.post(f"/tasks/{t['id']}/challenger/{key}/resolve", {"action": "reject", "reason": "Client brand rules forbid city names"})
    assert r.status_code == 200, r.text
    assert r.json()["resolution"] == "rejected" and r.json()["blocks_approval"] is False
    assert _findings(api, t)["findings"][0]["status"] == "rejected"
    r = api.post(f"/tasks/{t['id']}/challenger/{key}/resolve", {"action": "defer", "reason": "Revisit after two weeks of data"})
    assert r.status_code == 200 and r.json()["resolution"] == "deferred"
    a = sup.get(f"/approvals/{t['approval_id']}").json()
    assert a["status"] == "PENDING_APPROVAL" and a["technical_blockers"] == [] and a["approval_gate"]["advisory_findings_block"] is False
    ok = sup.post(f"/approvals/{a['id']}/approve", {"payload_hash": a["payload_hash"]})
    assert ok.status_code == 200, ok.text  # an open/rejected/deferred HIGH recommendation never blocks the approval
    with session_scope() as db:
        acts = [r.action for r in db.query(ChallengerResolution).filter_by(task_id=t["id"]).order_by(ChallengerResolution.created_at)]
        assert acts == ["rejected", "deferred"]
        logged = {x.action for x in db.query(ActivityLog).filter(ActivityLog.entity_id == t["plan_id"])}
        assert {"challenger.rejected", "challenger.deferred"} <= logged


def test_accept_applies_an_automatic_change_as_a_new_version_or_records_the_decision():
    api = Api(ADMIN)
    _, _, t = _build(api, "Advisory Accept Co")
    _plant_objection(t, HIGH)  # no automatic change: accepting records the decision only
    key = _findings(api, t)["findings"][0]["key"]
    r = api.post(f"/tasks/{t['id']}/challenger/{key}/resolve", {"action": "accept"})
    assert r.status_code == 200 and r.json()["resolution"] == "accepted" and r.json()["applied"] is False
    _, _, t2 = _build(api, "Advisory Accept Two Co")
    group, kw = _first_kw(t2)
    _plant_objection(t2, {"category": "WEAK_INTENT", "severity": "LOW", "target": kw["text"], "message": f"'{kw['text']}' is too narrow.",
                          "suggestion": f"Remove the keyword '{kw['text']}'.", "evidence": "no volume", "fix": []})
    key2 = _findings(api, t2)["findings"][0]["key"]
    r = api.post(f"/tasks/{t2['id']}/challenger/{key2}/resolve", {"action": "accept"})
    assert r.status_code == 200, r.text
    assert r.json()["resolution"] == "accepted" and r.json()["applied"] is True and r.json()["plan_id"] != t2["plan_id"]


def test_technical_validation_still_blocks_and_names_the_failing_rules():
    msg = validation.blocker_message([{"code": "NO_AD_SCHEDULE", "message": "No ad schedule"}, {"code": "LOCATIONS", "message": "No location"}], "ap1")
    assert "2 publishing blocker(s)" in msg and "NO_AD_SCHEDULE: No ad schedule" in msg and "LOCATIONS" in msg
    assert "Advisory AI review recommendations do not block approval" in msg
    api, sup = Api(ADMIN), Api(SUPER)
    _, _, t = _build(api, "Advisory Blocker Co")
    with session_scope() as db:  # make the stored version technically invalid
        a = db.get(Approval, t["approval_id"])
        a.status = "VALIDATION_FAILED"
        a.validation_summary = {"passed": False, "errors": [{"code": "NO_KEYWORDS", "message": "Ad group has no keywords", "severity": "error"}], "warnings": []}
    a = sup.get(f"/approvals/{t['approval_id']}").json()
    assert a["technical_blockers"][0]["code"] == "NO_KEYWORDS" and a["approval_gate"]["blocked_by"] == "technical_validation"
    assert sup.post(f"/approvals/{a['id']}/approve", {"payload_hash": a["payload_hash"]}).status_code == 409


def test_an_ad_group_over_twenty_keywords_is_a_technical_blocker_and_the_plan_shows_keyword_counts():
    api = Api(ADMIN)
    _, _, t = _build(api, "Theme Limit Co")
    a1 = api.get(f"/approvals/{t['approval_id']}").json()
    plan = api.get(f"/plans/{a1['context']['plan_id']}").json()
    st = plan["ad_group_structure"]
    assert st["min"] == 5 and st["max"] == 20 and all("keyword_count" in g and "status" in g for g in st["ad_groups"])
    group = plan["draft"]["ad_groups"][0]
    have = {k["text"] for k in group["keywords"]}
    extra = [f"{group['service'].lower()} option {i}" for i in range(25) if f"{group['service'].lower()} option {i}" not in have]
    edits = [{"op": "add_keyword", "ad_group": group["name"], "text": x, "match_type": "PHRASE"} for x in extra]
    r = api.post(f"/approvals/{a1['id']}/plan-edit", {"note": "too many", "edits": edits})
    assert r.status_code == 200, r.text
    new = api.get(f"/approvals/{r.json()['approval_id']}").json()
    assert new["status"] == "VALIDATION_FAILED"
    assert any(b["code"] == "AD_GROUP_TOO_MANY_KEYWORDS" for b in new["technical_blockers"])
