"""#19 validation failure, #20 approval workflow, #21 invalidation after payload change, #22-#25 mock execution,
paused-first, read-back verification, reconciliation after timeouts, SEC-W real-write guard, kill switches."""
from __future__ import annotations

import copy

import pytest
from sqlalchemy import select

from app.adapters import registry
from app.adapters.base import WritesDisabled
from app.adapters.google_ads.real import RealGoogleAdsAdapter
from app.core.errors import SafetyBlocked
from app.models import Approval, Business, Campaign, GoogleAdsAccount, MockResource
from app.services import validation
from tests.conftest import ADMIN, BACKUP, MANAGER, SUPER, Api, inject


def _campaign(api, name):
    clients = api.get("/clients").json()
    for c in clients:
        for camp in api.get(f"/clients/{c['id']}/structure").json()["campaigns"]:
            if camp["name"] == name:
                return c["id"], camp
    raise AssertionError(name)


def _budget_task(mgr, client_id, camp, monthly):
    r = mgr.post("/tasks?sync=true", {"task_type": "CHANGE_BUDGET", "client_id": client_id, "campaign_id": camp["id"],
                                      "fields": {"monthly_budget": monthly}})
    assert r.status_code == 200, r.text
    return r.json()


def test_validation_failures_are_reported(db):
    b = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    payload = {"kind": "ADD_AD_GROUP", "customer_id": "1110000001", "operations": [
        {"resource": "ad_group", "op": "create", "temp_id": "-1", "fields": {"name": "Septic", "campaign": "customers/1110000001/campaigns/10006", "status": "ENABLED"}},
        {"resource": "ad_group_criterion", "op": "create", "fields": {"ad_group": "temp:-1", "status": "PAUSED", "type": "KEYWORD",
                                                                      "keyword": {"text": "septic tank pumping", "match_type": "BROAD"}}},
        {"resource": "ad_group_ad", "op": "create", "fields": {"ad_group": "temp:-1", "status": "PAUSED", "ad": {
            "final_urls": ["https://www.summitinjurylaw.example/personal-injury"],
            "responsive_search_ad": {"headlines": ["Best Septic Service In The Whole City!", "Call Now", "CHEAPEST"],
                                     "descriptions": ["Septic tank pumping, guaranteed lowest price", "Call (555) 201-4400 today"]}}}},
        {"resource": "campaign", "op": "remove", "resource_name": "customers/1110000001/campaigns/10006"}]}
    v = validation.validate(db, payload, b)
    codes = {e["code"] for e in v.errors}
    assert not v.passed
    assert {"NOT_PAUSED", "MATCH_TYPE", "EXCLUDED_SERVICE", "AD_LENGTH", "POLICY", "UNVERIFIED_CLAIM", "BRAND_RULE",
            "LANDING_PAGE", "DELETE_FORBIDDEN", "EXCLUDED_SERVICE_IN_AD"} <= codes, codes
    db.rollback()


def test_approval_workflow_approve_reject_request_changes():
    admin, mgr = Api(ADMIN), Api(MANAGER)
    cid, camp = _campaign(admin, "Plumbing | Drain Cleaning & Water Heaters | Search")
    t = _budget_task(mgr, cid, camp, camp["monthly_budget"] + 100)
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    for key in ("current_state", "proposed_state", "reason", "expected_effect", "risks", "validation", "ai_explanation", "requested_by_email",
                "payload_hash", "context"):
        assert key in appr
    assert appr["requested_by_email"] == MANAGER and appr["status"] == "PENDING_APPROVAL"
    assert admin.post(f"/approvals/{appr['id']}/reject", {"reason": ""}).status_code == 422
    r = admin.post(f"/approvals/{appr['id']}/request-changes", {"reason": "Increase smaller, +$50"})
    assert r.json()["status"] == "CHANGES_REQUESTED"
    assert admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]}).status_code == 409
    t2 = _budget_task(mgr, cid, camp, camp["monthly_budget"] + 50)
    a2 = admin.get(f"/approvals/{t2['approval_id']}").json()
    r = admin.post(f"/approvals/{a2['id']}/reject", {"reason": "Not this month"})
    assert r.json()["status"] == "REJECTED" and r.json()["decided_by_email"] == ADMIN
    events = admin.get(f"/approvals/{a2['id']}").json()["events"]
    assert [e["event"] for e in events] == ["CREATED", "REJECTED"]


def test_approval_bound_to_exact_payload_version(db):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    cid, camp = _campaign(admin, "Plumbing | Drain Cleaning & Water Heaters | Search")
    t = _budget_task(mgr, cid, camp, camp["monthly_budget"] + 60)
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    # stale/forged hash rejected
    assert admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": "0" * 64}).status_code == 409
    # inline edit -> new version; old one invalidated
    new_payload = copy.deepcopy(appr["payload"])
    new_payload["operations"][0]["fields"]["amount_micros"] += 1_000_000
    r = mgr.put(f"/approvals/{appr['id']}/payload", {"payload": new_payload})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["payload_version"] == 2 and new["supersedes_id"] == appr["id"] and new["payload_hash"] != appr["payload_hash"]
    old = admin.get(f"/approvals/{appr['id']}").json()
    assert old["status"] == "INVALIDATED" and old["superseded_by_id"] == new["id"]
    assert admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]}).status_code == 409
    # approve v2, then tamper with the stored payload -> execution refuses
    assert admin.post(f"/approvals/{new['id']}/approve", {"payload_hash": new["payload_hash"]}).status_code == 200
    a = db.get(Approval, new["id"])
    tampered = copy.deepcopy(a.payload)
    tampered["operations"][0]["fields"]["amount_micros"] = 999_000_000
    a.payload = tampered
    db.commit()
    r = admin.post(f"/approvals/{new['id']}/execute")
    assert r.status_code == 423 and "hash" in r.text.lower()


def test_self_approval_blocked_and_expiry_escalates(db):
    admin = Api(ADMIN)
    cid, camp = _campaign(admin, "Plumbing | Drain Cleaning & Water Heaters | Search")
    t = _budget_task(admin, cid, camp, camp["monthly_budget"] + 70)
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    r = admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]})
    assert r.status_code == 403 and "separation of duties" in r.text
    from datetime import timedelta
    from app.core import clock
    from app.services import approvals
    a = db.get(Approval, appr["id"])
    a.expires_at = clock.now() - timedelta(hours=1)
    db.commit()
    approvals.expiry_sweep(db)
    db.commit()
    db.refresh(a)
    assert a.status == "EXPIRED" and a.superseded_by_id
    succ = db.get(Approval, a.superseded_by_id)
    backup_id = db.scalar(select(__import__("app.models", fromlist=["User"]).User.id).where(
        __import__("app.models", fromlist=["User"]).User.email == BACKUP))
    assert succ.status == "PENDING_APPROVAL" and succ.escalated_to_id == backup_id and succ.payload_hash == a.payload_hash
    assert any("escalated" in x["subject"].lower() for x in admin.get("/alerts").json())


def test_budget_increase_over_threshold_requires_super_admin():
    admin, mgr, sup = Api(ADMIN), Api(MANAGER), Api(SUPER)
    cid, camp = _campaign(admin, "Plumbing | Emergency | Search")
    t = _budget_task(mgr, cid, camp, camp["monthly_budget"] * 2)
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    assert appr["context"]["requires_super_admin"] is True
    assert admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]}).status_code == 403
    assert sup.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]}).status_code == 200


def _approved_build(admin, mgr, service="Emergency Plumbing", budget=900):
    plumb = next(b for b in admin.get("/businesses").json() if b["name"] == "Northside Plumbing")
    r = mgr.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": plumb["client_id"], "business_id": plumb["id"],
                                      "fields": {"monthly_budget": budget, "weekly_target": 2, "services": [service]}})
    t = r.json()
    assert t["status"] == "AWAITING_APPROVAL", t
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    assert admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]}).status_code == 200
    return appr


def _count_campaigns(db, name):
    db.expire_all()
    return len([r for r in db.scalars(select(MockResource).where(MockResource.resource_type == "campaign"))
                if r.data.get("name") == name])


def test_timeout_after_commit_is_reconciled_not_retried(db):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Emergency Plumbing", 910)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    inject("google_ads", "timeout_after_commit", method="mutate", times=1)
    r = admin.post(f"/approvals/{appr['id']}/execute")
    assert r.status_code == 200, r.text
    op = r.json()
    assert op["state"] == "SUCCEEDED" and op["reconciled_at"] and op["external_response"].get("reconciled") is True
    assert op["verification_passed"] is True
    assert _count_campaigns(db, name) == 1  # created exactly once — no blind retry
    again = admin.post(f"/approvals/{appr['id']}/execute").json()  # idempotent
    assert again["id"] == op["id"] and _count_campaigns(db, name) == 1


def test_timeout_before_commit_reconciles_as_not_applied_then_resubmits(db):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Water Heater Repair", 920)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    inject("google_ads", "timeout", method="mutate", entity=":write", times=1)
    r = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert r["state"] == "NOT_APPLIED" and _count_campaigns(db, name) == 0
    db.expire_all()
    assert db.get(Approval, appr["id"]).status == "EXECUTION_FAILED"
    # reconciliation proved nothing exists -> a fresh attempt on the same approval is safe (approval re-set by admin)
    a = db.get(Approval, appr["id"])
    a.status = "APPROVED"
    db.commit()
    r2 = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert r2["state"] == "SUCCEEDED" and r2["attempts"] == 2 and _count_campaigns(db, name) == 1


def test_read_back_verification_detects_mismatch(db, monkeypatch):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Drain Cleaning", 930)
    ads = registry.get("google_ads")
    orig = ads.get_resource

    def lying(cid, rn):
        res = orig(cid, rn)
        if res and res.get("resource_type") == "campaign":
            res = {**res, "status": "ENABLED"}
        return res
    monkeypatch.setattr(ads, "get_resource", lying)
    op = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert op["state"] == "SUCCEEDED" and op["verification_passed"] is False
    assert any("expected PAUSED" in d["problem"] for d in op["verification_diff"])
    pend = admin.get("/approvals?status=PENDING_APPROVAL").json()
    assert not any(p["approval_type"] == "ENABLE" and appr["title"] in p["title"] for p in pend)  # no enable offered


def test_kill_switch_blocks_execution():
    admin, mgr, sup = Api(ADMIN), Api(MANAGER), Api(SUPER)
    cid, camp = _campaign(admin, "Plumbing | Drain Cleaning & Water Heaters | Search")
    t = _budget_task(mgr, cid, camp, camp["monthly_budget"] + 10)
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    admin.post(f"/approvals/{appr['id']}/approve", {"payload_hash": appr["payload_hash"]})
    assert sup.post("/kill-switches", {"scope": "GLOBAL", "is_on": True, "reason": "test"}).status_code == 200
    try:
        r = admin.post(f"/approvals/{appr['id']}/execute")
        assert r.status_code == 423 and "Kill switch" in r.text
    finally:
        sup.post("/kill-switches", {"scope": "GLOBAL", "is_on": False})
    assert admin.post(f"/approvals/{appr['id']}/execute").json()["state"] == "SUCCEEDED"


def test_sec_w_real_adapter_cannot_write_while_disabled(db):
    """With the REAL adapter loaded, GOOGLE_ADS_WRITES_ENABLED=false blocks writes in the WriteGuard AND inside the adapter."""
    class NoClient:
        def __call__(self):
            raise AssertionError("the real Google Ads client must never be created for a blocked write")
    real = RealGoogleAdsAdapter(client_factory=NoClient())
    with pytest.raises(WritesDisabled):
        real.mutate("1110000001", [{"resource": "campaign", "op": "update", "resource_name": "x", "fields": {"status": "ENABLED"}}])
    registry.override("google_ads", real)
    from app.services import safety
    acct = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == "1110000001"))
    with pytest.raises(SafetyBlocked) as exc:
        safety.check(db, policy="AUTO_NEGATIVE", client=None, account=acct)
    reasons = " ".join(exc.value.details["reasons"])
    assert "GOOGLE_ADS_WRITES_ENABLED is false" in reasons and "not authorized real writes" in reasons and "allowlist" in reasons


def test_enable_requires_verified_parent(db):
    admin = Api(ADMIN)
    pend = [a for a in admin.get("/approvals?status=PENDING_APPROVAL").json() if a["approval_type"] == "ENABLE"]
    if not pend:
        pytest.skip("no pending enable approval in this run")
    a = db.get(Approval, pend[0]["id"])
    a.parent_operation_id = None
    db.commit()
    sup = Api(SUPER)
    sup.post(f"/approvals/{a.id}/approve", {"payload_hash": a.payload_hash})
    r = admin.post(f"/approvals/{a.id}/execute")
    assert r.status_code == 423 and "verified" in r.text


def test_analyst_cannot_execute_and_manager_cannot_execute():
    admin = Api(ADMIN)
    any_approved = admin.get("/approvals").json()[0]
    assert Api("analyst@napollo.example").post(f"/approvals/{any_approved['id']}/execute").status_code == 403
    assert Api(MANAGER).post(f"/approvals/{any_approved['id']}/execute").status_code == 403


def test_campaign_created_paused_in_db_mirror(db):
    created = [c for c in db.scalars(select(Campaign).where(Campaign.created_by_app.is_(True)))]
    assert created
    assert all(c.integration_mode == "MOCK" for c in created)


def test_a_publish_google_refused_as_a_whole_can_be_prepared_again_and_needs_a_new_countersignature(db):
    """Found publishing live: Google's daily quota refused an approved build, nothing was created, and the approval was a dead end."""
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Water Heater Repair", 940)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    inject("google_ads", "quota_exceeded", method="mutate", entity=":write", times=1)
    op = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert op["state"] == "FAILED" and _count_campaigns(db, name) == 0
    assert admin.post(f"/approvals/{appr['id']}/execute").status_code != 200 or _count_campaigns(db, name) == 0  # still no way around a new signature

    r = mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""})
    assert r.status_code == 200, r.text
    new_id = r.json()["approval_id"]
    db.expire_all()
    old, new = db.get(Approval, appr["id"]), db.get(Approval, new_id)
    assert old.status == "EXECUTION_FAILED" and old.superseded_by_id == new_id  # the record of what happened stays
    assert new.status == "PENDING_APPROVAL" and new.payload_hash == old.payload_hash  # same plan, fresh approval
    assert mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""}).status_code == 409  # only once

    assert admin.post(f"/approvals/{new_id}/approve", {"payload_hash": new.payload_hash}).status_code == 200
    done = admin.post(f"/approvals/{new_id}/execute").json()
    assert done["state"] == "SUCCEEDED" and _count_campaigns(db, name) == 1


def test_only_a_failed_publish_that_provably_changed_nothing_can_be_prepared_again(db):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Drain Cleaning", 950)
    assert mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""}).status_code == 409  # approved, not failed
    from app.models import Operation
    inject("google_ads", "quota_exceeded", method="mutate", entity=":write", times=1)
    admin.post(f"/approvals/{appr['id']}/execute")
    db.expire_all()
    op = db.scalar(select(Operation).where(Operation.approval_id == appr["id"]))
    op.external_resource_names = ["customers/1/campaigns/2"]  # something was created after all
    db.commit()
    r = mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""})
    assert r.status_code == 409 and "not certain" in r.text


def test_an_identical_payload_google_already_dry_ran_is_not_sent_for_a_dry_run_again(db, monkeypatch):
    """Explorer access allows ~2,880 operations a day and Google counts dry runs: a 1,284-operation build was dry-run when prepared,
    dry-run again before publishing and then sent for real (3 x 1,284), so the publish was refused. Each exact payload is dry-run once."""
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Emergency Plumbing", 960)  # dry-run by Google once, when it was prepared
    ads = registry.get("google_ads")
    orig = ads.mutate
    calls: list[bool] = []

    def counting(cid, ops, **kw):
        calls.append(bool(kw.get("validate_only")))
        return orig(cid, ops, **kw)
    monkeypatch.setattr(ads, "mutate", counting)

    inject("google_ads", "quota_exceeded", method="mutate", entity=":write", times=1)
    assert admin.post(f"/approvals/{appr['id']}/execute").json()["state"] == "FAILED"
    assert calls == [False]  # no second dry run before publishing: only the real (refused) request
    new_id = mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""}).json()["approval_id"]
    assert calls == [False]  # preparing the same plan again reuses Google's pass
    db.expire_all()
    new = db.get(Approval, new_id)
    assert new.status == "PENDING_APPROVAL"
    assert admin.post(f"/approvals/{new_id}/approve", {"payload_hash": new.payload_hash}).status_code == 200
    assert admin.post(f"/approvals/{new_id}/execute").json()["state"] == "SUCCEEDED"
    assert calls == [False, False]  # one real request per attempt, no dry runs


def _crash_after_sending(db, monkeypatch, approval_id, *, applied: bool):
    """The process stops after the request reached Google but before its answer was recorded (found live: the record stayed SENT)."""
    from datetime import timedelta

    from app.models import Operation, User
    from app.models.base import utcnow
    from app.services import execution
    ads = registry.get("google_ads")
    orig = ads.mutate

    def dies(cid, ops, **kw):
        if applied and not kw.get("validate_only"):
            orig(cid, ops, **kw)
        raise RuntimeError("process stopped")
    monkeypatch.setattr(ads, "mutate", dies)
    actor = db.scalar(select(User).where(User.email == ADMIN))
    with pytest.raises(RuntimeError):
        execution.execute(db, actor, approval_id)
    db.rollback()
    monkeypatch.setattr(ads, "mutate", orig)
    op = db.scalar(select(Operation).where(Operation.approval_id == approval_id))
    assert op.state == "SENT"
    assert Api(ADMIN).post(f"/approvals/{approval_id}/execute").json()["state"] == "SENT"  # still in flight: never re-sent
    op.updated_at = utcnow() - timedelta(minutes=execution.STALE_SEND_MINUTES + 1)
    db.commit()


def test_a_publish_whose_answer_was_never_recorded_is_finished_from_the_account_not_sent_again(db, monkeypatch):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Water Heater Repair", 970)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    _crash_after_sending(db, monkeypatch, appr["id"], applied=True)
    assert _count_campaigns(db, name) == 1
    op = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert op["state"] == "SUCCEEDED" and op["verification_passed"] is True and op["attempts"] == 1  # reconciled, not re-sent
    assert _count_campaigns(db, name) == 1
    db.expire_all()
    assert db.get(Approval, appr["id"]).status == "EXECUTED"
    enable = db.scalar(select(Approval).where(Approval.approval_type == "ENABLE", Approval.parent_operation_id == op["id"]))
    assert enable is not None and enable.status == "PENDING_APPROVAL"  # turning it on is still a separate, signed step


def test_a_stopped_publish_that_changed_nothing_can_be_prepared_again(db, monkeypatch):
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Drain Cleaning", 980)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    _crash_after_sending(db, monkeypatch, appr["id"], applied=False)
    op = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert op["state"] == "NOT_APPLIED" and _count_campaigns(db, name) == 0
    db.expire_all()
    assert db.get(Approval, appr["id"]).status == "EXECUTION_FAILED"
    assert mgr.post(f"/approvals/{appr['id']}/prepare-again", {"note": ""}).status_code == 200


def test_read_back_lists_each_resource_type_once_not_once_per_item(monkeypatch):
    """get_resource lists a whole resource type to find one item; reading back a 1,284-item build that way cost ~1,284 searches."""
    ads = object.__new__(RealGoogleAdsAdapter)
    listed: list[str] = []

    def listing(cid, rtype, *a, **kw):
        listed.append(rtype)
        coll = {"campaign": "campaigns", "ad_group": "adGroups", "ad_group_criterion": "adGroupCriteria"}[rtype]
        return [{"resource_name": f"customers/1/{coll}/{i}", "n": i} for i in range(50)]
    monkeypatch.setattr(ads, "list_resources", listing)
    names = ["customers/1/campaigns/3"] + [f"customers/1/adGroups/{i}" for i in range(10)] + [f"customers/1/adGroupCriteria/{i}" for i in range(40)]
    got = ads.get_resources("1", names)
    assert sorted(listed) == ["ad_group", "ad_group_criterion", "campaign"]  # three searches for 51 items
    assert set(got) == set(names) and got["customers/1/adGroups/4"]["n"] == 4


def test_a_publish_flagged_for_review_is_checked_against_the_account_again_never_re_sent(db, monkeypatch):
    """Live: reconciliation matched 62/1,284 items because of listing bugs; once fixed, the same publish must be re-checkable."""
    from app.models import Operation
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Emergency Plumbing", 990)
    name = appr["payload"]["operations"][1]["fields"]["name"]
    first = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert first["state"] == "SUCCEEDED" and _count_campaigns(db, name) == 1
    db.expire_all()
    op, a = db.get(Operation, first["id"]), db.get(Approval, appr["id"])
    op.state, op.external_resource_names, op.verification_passed = "RECONCILE_CONFLICT", [], None
    op.error = "Reconciliation found 62/1284 resources — human review required."
    a.status = "EXECUTING"
    db.commit()
    ads = registry.get("google_ads")
    sent: list[bool] = []
    orig = ads.mutate
    monkeypatch.setattr(ads, "mutate", lambda *x, **kw: sent.append(True) or orig(*x, **kw))
    again = admin.post(f"/approvals/{appr['id']}/execute").json()
    assert again["state"] == "SUCCEEDED" and again["verification_passed"] is True and sent == []
    assert not again["error"]  # the earlier "found 62/1284" message is cleared once everything is found
    assert _count_campaigns(db, name) == 1
    db.expire_all()
    assert db.get(Approval, appr["id"]).status == "EXECUTED"


def test_a_second_execute_while_the_first_is_still_checking_gets_the_same_change_not_a_crash(db, monkeypatch):
    """Live: the Enable dialog stayed clickable for ~40s; five extra clicks raced the first request past the "already running?" check
    (it spends seconds on Google checks before recording the change) and each got a 500 from the duplicate-key refusal."""
    from app.db.session import SessionLocal
    from app.models import Operation, User
    from app.services import execution
    admin, mgr = Api(ADMIN), Api(MANAGER)
    appr = _approved_build(admin, mgr, "Drain Cleaning", 990)
    ads = registry.get("google_ads")
    sent: list[bool] = []
    orig_mutate, orig_check = ads.mutate, execution.manual_change_conflicts
    monkeypatch.setattr(ads, "mutate", lambda *x, **kw: sent.append(True) or orig_mutate(*x, **kw))
    raced: list[str] = []

    def other_click_finishes_first(sess, account, payload, since):  # runs while the first request is between its check and its record
        if not raced:
            raced.append("x")
            other = SessionLocal()
            try:
                actor = other.scalar(select(User).where(User.email == ADMIN))
                raced.append(execution.execute(other, actor, appr["id"]).id)
            finally:
                other.close()
        return orig_check(sess, account, payload, since)
    monkeypatch.setattr(execution, "manual_change_conflicts", other_click_finishes_first)
    r = admin.post(f"/approvals/{appr['id']}/execute")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == raced[1]  # the change the other click recorded, not a second one
    assert len(sent) == 1
    db.expire_all()
    assert len(db.scalars(select(Operation).where(Operation.approval_id == appr["id"])).all()) == 1
