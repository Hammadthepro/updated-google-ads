"""Technical validation (deterministic Google Ads rules) blocks an invalid version and says which rules failed."""
from __future__ import annotations

from app.db.session import session_scope
from app.models import Approval
from app.services import validation
from tests.conftest import ADMIN, SUPER, Api
from tests.integration.test_production_workflows import _build


def test_technical_validation_still_blocks_and_names_the_failing_rules():
    msg = validation.blocker_message([{"code": "NO_AD_SCHEDULE", "message": "No ad schedule"}, {"code": "LOCATIONS", "message": "No location"}], "ap1")
    assert "2 publishing blocker(s)" in msg and "NO_AD_SCHEDULE: No ad schedule" in msg and "LOCATIONS" in msg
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
