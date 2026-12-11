"""Budgets follow the linked Google Ads account's currency (plan: docs/superpowers/plans/2026-12-11-account-currency.md).

Live cause: Parker & Sons' USD 1,500/month was published to a PKR-billed account as PKR 1,500 (~USD 5), because the number was sent
unconverted. Money is now in the account's currency, and a conversion is proposed and confirmed by a person, never applied silently."""
from __future__ import annotations

import uuid

import pytest

from app.adapters import registry
from app.db.session import session_scope
from app.models import Business, Client, GoogleAdsAccount, MockCustomer
from app.services import currency
from tests.conftest import ADMIN, Api
from tests.fakes.fx import FakeFx
from tests.fakes.mock_world.seed import MCC


@pytest.fixture(autouse=True)
def fx():
    fake = FakeFx()
    registry.override("fx", fake)
    currency.clear_cache()
    yield fake
    currency.clear_cache()
    from tests.fakes.fx import FakeFx as F
    registry.override("fx", F())


def _client(admin: Api, name: str, budget: float = 1500) -> tuple[str, str]:
    r = admin.post("/clients", {"name": name, "owner_contact": "o@cur.example", "backup_contact": "b@cur.example",
                                "tag_access_contact": "t@cur.example", "monthly_budget_usd": budget})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    r = admin.post(f"/clients/{cid}/businesses", {
        "name": f"{name} (business)", "business_type": "home_services", "website_url": "https://www.northsideplumbing.example/",
        "phone": "(555) 201-4400", "business_hours": {"mon-fri": "07:00-19:00"}, "address": "1200 Example Ave, Columbus, OH",
        "verified_claims": ["Licensed & Insured"],
        "services": [{"name": "Drain Cleaning", "landing_page_url": "https://www.northsideplumbing.example/drain-cleaning"}],
        "competitors": [{"name": "Rapid Rooter Columbus", "website_url": "https://www.rapidrooter.example/"}]})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    with session_scope() as db:
        db.get(Business, bid).monthly_budget_usd = budget
    return cid, bid


def _link_account(admin: Api, client_id: str, code: str) -> str:
    """A fresh non-manager account in `code`, linked to the client."""
    seen = admin.post("/ads-accounts/discover").json()
    with session_scope() as db:
        ws = db.get(GoogleAdsAccount, seen[0]["id"]).workspace_id
        cust = str(uuid.uuid4().int)[:10].rjust(10, "6")
        a = GoogleAdsAccount(workspace_id=ws, customer_id=cust, descriptive_name=f"Currency test {cust}", is_manager=False,
                             status="ENABLED", currency_code=code)
        db.add(a)
        db.add(MockCustomer(customer_id=cust, descriptive_name=a.descriptive_name, manager_customer_id=MCC, auto_tagging_enabled=True))
        db.flush()
        aid = a.id
    assert admin.post(f"/ads-accounts/{aid}/link", {"client_id": client_id}).status_code == 200
    return aid


def _business_json(admin: Api, cid: str) -> dict:
    return admin.get(f"/clients/{cid}").json()["businesses"][0]


# ---------------------------------------------------------------- Task 2: budgets record their currency

def test_new_client_budget_is_usd():
    admin = Api(ADMIN)
    cid, _ = _client(admin, f"Cur USD {uuid.uuid4().hex[:6]}")
    c = admin.get(f"/clients/{cid}").json()
    assert c["budget_currency"] == "USD" and c["currency"] == "USD" and c["currency_review"] is None
    b = c["businesses"][0]
    assert b["budget_currency"] == "USD" and b["currency"] == "USD" and b["currency_review"] is None


def test_budget_entered_after_linking_pkr_account_is_pkr():
    admin = Api(ADMIN)
    cid, _ = _client(admin, f"Cur PKR {uuid.uuid4().hex[:6]}", budget=0)
    _link_account(admin, cid, "PKR")
    r = admin.patch(f"/clients/{cid}", {"monthly_budget_usd": 420000})
    assert r.status_code == 200, r.text
    c = admin.get(f"/clients/{cid}").json()
    assert c["currency"] == "PKR" and c["budget_currency"] == "PKR" and c["monthly_budget_usd"] == 420000
    assert c["currency_review"] is None


def test_resaving_an_unchanged_budget_keeps_its_currency():
    admin = Api(ADMIN)
    cid, _ = _client(admin, f"Cur keep {uuid.uuid4().hex[:6]}", budget=1500)
    _link_account(admin, cid, "PKR")
    admin.patch(f"/clients/{cid}", {"monthly_budget_usd": 1500, "owner_contact": "new@cur.example"})
    c = admin.get(f"/clients/{cid}").json()
    assert c["budget_currency"] == "USD"  # not silently relabelled PKR 1,500


# ---------------------------------------------------------------- Task 3: review and confirmation

def _open_task(cid: str, bid: str, fields: dict, *, task_type: str = "BUILD_CAMPAIGN", status: str = "AWAITING_BUDGET_DECISION",
               campaign_id: str | None = None) -> str:
    from app.models import Task
    with session_scope() as db:
        b = db.get(Business, bid)
        t = Task(workspace_id=b.workspace_id, client_id=cid, business_id=bid, task_type=task_type, fields=fields,
                 status=status, campaign_id=campaign_id)
        db.add(t)
        db.flush()
        return t.id


def test_linking_pkr_account_opens_review():
    admin = Api(ADMIN)
    cid, _ = _client(admin, f"Cur review {uuid.uuid4().hex[:6]}")
    _link_account(admin, cid, "PKR")
    rv = _business_json(admin, cid)["currency_review"]
    assert rv["from"] == "USD" and rv["to"] == "PKR" and rv["amount"] == 1500.0
    assert rv["proposed"] == 420000.0 and rv["rate"] == 280.0 and rv["source"] == "fake-fx" and rv["as_of"]


def test_confirm_sets_amount_currency_and_logs():
    from sqlalchemy import select
    from app.models import ActivityLog
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur confirm {uuid.uuid4().hex[:6]}")
    _link_account(admin, cid, "PKR")
    r = admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": 450000, "note": "agreed with the client"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["monthly_budget_usd"] == 450000 and b["budget_currency"] == "PKR" and b["currency_review"] is None
    c = admin.get(f"/clients/{cid}").json()
    assert c["monthly_budget_usd"] == 450000 and c["budget_currency"] == "PKR" and c["currency_review"] is None
    with session_scope() as db:
        rows = list(db.scalars(select(ActivityLog).where(ActivityLog.entity_id == bid, ActivityLog.action == "budget.currency_confirmed")))
    assert len(rows) == 1
    d = rows[0].details
    assert d["from"] == "USD" and d["to"] == "PKR" and d["old_amount"] == 1500 and d["new_amount"] == 450000
    assert d["rate"] == 280.0 and d["source"] == "fake-fx" and d["note"] == "agreed with the client"


def test_confirm_rescales_open_task_budget():
    from app.models import Task
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur task {uuid.uuid4().hex[:6]}")
    tid = _open_task(cid, bid, {"monthly_budget": 1500, "max_cpc": 10, "weekly_target": 2})
    _link_account(admin, cid, "PKR")
    assert admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": 420000}).status_code == 200
    with session_scope() as db:
        f = db.get(Task, tid).fields
    assert f["monthly_budget"] == 420000 and f["max_cpc"] == 2800 and f["budget_currency"] == "PKR" and f["weekly_target"] == 2


def test_confirm_without_rate_needs_typed_amount(fx):
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur norate {uuid.uuid4().hex[:6]}")
    _link_account(admin, cid, "PKR")
    fx.fail = True
    currency.clear_cache()
    rv = _business_json(admin, cid)["currency_review"]
    assert rv["proposed"] is None and rv["rate"] is None and rv["to"] == "PKR"
    r = admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": 400000})
    assert r.status_code == 200, r.text
    assert r.json()["budget_currency"] == "PKR" and r.json()["monthly_budget_usd"] == 400000


def test_confirm_rejects_zero_or_negative():
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur zero {uuid.uuid4().hex[:6]}")
    _link_account(admin, cid, "PKR")
    assert admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": 0}).status_code == 422
    assert admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": -5}).status_code == 422


# ---------------------------------------------------------------- Task 4: gates and correct amounts at build and publish

def test_build_refused_while_review_open_then_resumes_after_confirm():
    from app.core.util import daily_budget_micros
    admin = Api(ADMIN)
    from app.services import tasks_service
    cid, bid = _client(admin, f"Cur gate {uuid.uuid4().hex[:6]}")
    tid = _open_task(cid, bid, {"monthly_budget": 1500, "weekly_target": 1, "budget_currency": "USD",
                                "services": ["Drain Cleaning"], "radius_miles": 20})  # entered while the client was USD
    _link_account(admin, cid, "PKR")
    tasks_service.run_task(tid)
    t = admin.get(f"/tasks/{tid}").json()
    assert t["status"] == "AWAITING_BUDGET_DECISION", (t["status"], t["error"])
    assert t["error"].startswith("Confirm the budget in PKR first"), t["error"]
    assert not t.get("approval_id")
    r = admin.post(f"/businesses/{bid}/budget-currency?sync=true", {"monthly_budget": 420000})
    assert r.status_code == 200, r.text
    assert r.json()["resumed_task_ids"] == [tid]
    t = admin.get(f"/tasks/{tid}").json()
    assert t["fields"]["monthly_budget"] == 420000 and t["fields"]["budget_currency"] == "PKR"
    assert t["status"] == "AWAITING_APPROVAL", (t["status"], t["error"])
    appr = admin.get(f"/approvals/{t['approval_id']}").json()
    assert appr["payload"]["summary"]["currency"] == "PKR"
    budget_op = next(o for o in appr["payload"]["operations"] if o["resource"] == "campaign_budget")
    assert budget_op["fields"]["amount_micros"] == daily_budget_micros(420000, "PKR")


def test_new_task_after_linking_is_stamped_in_account_currency():
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur stamp {uuid.uuid4().hex[:6]}", budget=0)
    _link_account(admin, cid, "PKR")
    r = admin.post("/tasks", {"task_type": "BUILD_CAMPAIGN", "client_id": cid, "business_id": bid,
                              "fields": {"monthly_budget": 420000, "weekly_target": 1}})
    assert r.status_code == 200, r.text
    assert r.json()["fields"]["budget_currency"] == "PKR"


def test_execute_refuses_payload_in_old_currency(db):
    """An approval prepared before the currency changed carries USD amounts: validation (run again at execute) refuses it."""
    from app.services import validation
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur old {uuid.uuid4().hex[:6]}", budget=0)
    aid = _link_account(admin, cid, "PKR")
    acct = db.get(GoogleAdsAccount, aid)
    payload = {"kind": "BUILD_CAMPAIGN", "customer_id": acct.customer_id, "summary": {"currency": "USD"},
               "operations": [{"resource": "campaign_budget", "op": "create", "temp_id": "-1",
                               "fields": {"name": "x budget", "amount_micros": 49_000_000, "delivery_method": "STANDARD"}}]}
    v = validation.validate(db, payload, db.get(Business, bid), run_adapter=False, check_landing_pages=False)
    assert "BUDGET_CURRENCY_UNCONFIRMED" in [e["code"] for e in v.errors], v.errors
    payload["summary"] = {}  # prepared before payloads recorded a currency: those were all USD
    v = validation.validate(db, payload, db.get(Business, bid), run_adapter=False, check_landing_pages=False)
    assert "BUDGET_CURRENCY_UNCONFIRMED" in [e["code"] for e in v.errors]
    payload["summary"] = {"currency": "PKR"}
    v = validation.validate(db, payload, db.get(Business, bid), run_adapter=False, check_landing_pages=False)
    assert "BUDGET_CURRENCY_UNCONFIRMED" not in [e["code"] for e in v.errors]


def test_default_max_cpc_is_converted():
    from app.core.util import to_micros
    from app.services import planner
    assert planner.max_cpc_micros({}, "USD") == to_micros(15.0)
    assert planner.max_cpc_micros({}, "PKR") == to_micros(4200.0)  # USD 15 at the test rate of 280, never PKR 15
    assert planner.max_cpc_micros({"max_cpc": 900}, "PKR") == to_micros(900.0)  # a typed max CPC is already in the account currency


# ---------------------------------------------------------------- Task 5: keyword costs carry and convert their currency

def test_mixed_currency_cpcs_are_converted_before_analysis():
    rows = [{"keyword": "drain cleaning", "cpc": 2.0, "cpc_currency": "USD", "low_top_of_page_bid_micros": 1_000_000,
             "high_top_of_page_bid_micros": 3_000_000, "average_cpc_micros": 2_000_000},
            {"keyword": "blocked drain", "cpc": 560.0, "cpc_currency": "PKR", "high_top_of_page_bid_micros": 840_000_000}]
    out = currency.rows_in(rows, "PKR")
    assert out[0]["cpc"] == 560.0 and out[1]["cpc"] == 560.0
    assert out[0]["low_top_of_page_bid_micros"] == 280_000_000 and out[0]["high_top_of_page_bid_micros"] == 840_000_000
    assert out[0]["average_cpc_micros"] == 560_000_000 and out[1]["high_top_of_page_bid_micros"] == 840_000_000
    assert {r["cpc_currency"] for r in out} == {"PKR"}
    assert rows[0]["cpc"] == 2.0  # the research table itself is not changed
    from app.services import budget_analysis
    draft = {"ad_groups": [{"name": "Drains", "keywords": [{"text": "drain cleaning", "match_type": "PHRASE"},
                                                          {"text": "blocked drain", "match_type": "PHRASE"}]}]}
    sel = budget_analysis.selected_keywords(draft, out)
    assert [k["planning_cpc"] for k in sel] == [560.0, 560.0]


def test_rows_without_a_currency_are_usd():
    assert currency.rows_in([{"keyword": "x", "cpc": 2.0}], "PKR")[0]["cpc"] == 560.0


def test_unknown_rate_marks_row_unmeasured(fx):
    fx.fail = True
    currency.clear_cache()
    out = currency.rows_in([{"keyword": "a", "cpc": 2.0, "cpc_currency": "USD", "high_top_of_page_bid_micros": 3_000_000},
                            {"keyword": "b", "cpc": 560.0, "cpc_currency": "PKR"}], "PKR")
    assert out[0]["cpc"] is None and out[0]["high_top_of_page_bid_micros"] is None and out[0]["cpc_unconverted"] == "USD"
    assert out[1]["cpc"] == 560.0 and "cpc_unconverted" not in out[1]


def test_research_sources_record_their_currency():
    from app.adapters.keyword_research import idea_row
    from app.services import keyword_intel

    class M:
        avg_monthly_searches, average_cpc_micros = 100, 560_000_000
    row = idea_row("drain", M(), retrieved_at="t", location=[], language="en", network="g", seeds=[], currency="PKR")
    assert row["cpc_currency"] == "PKR"
    assert keyword_intel.dataforseo_values({"cpc": 2.0})["cpc_currency"] == "USD"


def test_feasibility_default_cpc_in_account_currency(db):
    from app.services import feasibility
    admin = Api(ADMIN)
    _, bid = _client(admin, f"Cur feas {uuid.uuid4().hex[:6]}")
    r = feasibility.run(db, db.get(Business, bid), monthly_budget=420000, weekly_target=2, keyword_rows=[], audits={},
                        account_history=None, currency_code="PKR")
    assert r.inputs["cpc_range"] == [2240.0, 1680.0, 1260.0]  # the USD 8 / 6 / 4.50 defaults at 280
    db.rollback()


# ---------------------------------------------------------------- Task 6: responses carry their currency; text never hard-codes "$"

def test_task_approval_campaign_responses_carry_currency(db):
    from app.models import Approval, Campaign
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur api {uuid.uuid4().hex[:6]}", budget=0)
    aid = _link_account(admin, cid, "PKR")
    tid = _open_task(cid, bid, {"monthly_budget": 420000, "budget_currency": "PKR"})
    assert admin.get(f"/tasks/{tid}").json()["currency"] == "PKR"
    acct = db.get(GoogleAdsAccount, aid)
    ap = Approval(client_id=cid, business_id=bid, approval_type="CHANGE_BUDGET", title="t", status="PENDING",
                  payload={"kind": "CHANGE_BUDGET", "customer_id": acct.customer_id, "summary": {"currency": "PKR"}, "operations": []},
                  payload_version=1, payload_hash="x" * 64)
    db.add(ap)
    db.add(Campaign(google_ads_account_id=aid, business_id=bid, client_id=cid, external_id=uuid.uuid4().hex[:10], name="C"))
    db.commit()
    assert admin.get(f"/approvals/{ap.id}").json()["currency"] == "PKR"
    assert admin.get(f"/clients/{cid}/structure").json()["campaigns"][0]["currency"] == "PKR"


def test_explanation_text_uses_the_currency():
    from app.services import currency
    tok = currency.display.set("PKR")
    try:
        assert currency.cs() == "PKR "
    finally:
        currency.display.reset(tok)
    assert currency.cs() == "$"


def test_build_without_a_typed_budget_follows_the_linked_currency():
    """Created while USD with no budget typed: nothing to convert, so after a PKR account is linked the build runs, recommends a budget
    in PKR and prepares an approval in PKR (no stop, no refusal)."""
    from app.services import tasks_service
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur rec {uuid.uuid4().hex[:6]}", budget=0)
    tid = _open_task(cid, bid, {"weekly_target": 1, "budget_currency": "USD", "services": ["Drain Cleaning"], "radius_miles": 20})
    _link_account(admin, cid, "PKR")
    tasks_service.run_task(tid)
    t = admin.get(f"/tasks/{tid}").json()
    assert t["status"] == "AWAITING_APPROVAL", (t["status"], t["error"])
    assert t["fields"]["budget_currency"] == "PKR" and t["currency"] == "PKR"
    assert admin.get(f"/approvals/{t['approval_id']}").json()["payload"]["summary"]["currency"] == "PKR"



# ---------------------------------------------------------------- final review fixes

def test_agent_feasibility_waits_for_currency_confirmation(db):
    """#1: the agent's budget recalculation never mixes a USD budget with PKR account history while the conversion is unconfirmed."""
    from types import SimpleNamespace
    from app.services import agent_service, feasibility
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur agent {uuid.uuid4().hex[:6]}")
    _link_account(admin, cid, "PKR")
    called = []
    orig = feasibility.run
    feasibility.run = lambda *a, **k: called.append(k) or orig(*a, **k)
    try:
        out = agent_service.STEPS["feasibility"](SimpleNamespace(db=db, business=db.get(Business, bid), client=db.get(Client, cid), params={}))
    finally:
        feasibility.run = orig
    assert not called and "Confirm the budget in PKR first" in out["summary"]


def test_stopped_task_with_its_own_budget_is_confirmed_on_the_task():
    """#2/#5: business budget 0, the task's own USD budget: the task offers the conversion itself, budget-decision is refused, and
    confirming on the task resumes it in PKR."""
    from app.services import tasks_service
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur own {uuid.uuid4().hex[:6]}", budget=0)
    tid = _open_task(cid, bid, {"monthly_budget": 1500, "max_cpc": 15, "weekly_target": 1, "budget_currency": "USD",
                                "services": ["Drain Cleaning"], "radius_miles": 20})
    _link_account(admin, cid, "PKR")
    tasks_service.run_task(tid)
    t = admin.get(f"/tasks/{tid}").json()
    assert t["status"] == "AWAITING_BUDGET_DECISION"
    rv = t["currency_review"]
    assert rv["kind"] == "task" and rv["from"] == "USD" and rv["to"] == "PKR" and rv["proposed"] == 420000
    r = admin.post(f"/tasks/{tid}/budget-decision", {"decision": "ADJUST", "monthly_budget": 9})
    assert r.status_code == 422, r.text
    r = admin.post(f"/tasks/{tid}/budget-currency?sync=true", {"monthly_budget": 400000})
    assert r.status_code == 200, r.text
    t = admin.get(f"/tasks/{tid}").json()
    assert t["status"] == "AWAITING_APPROVAL", (t["status"], t["error"])
    assert t["fields"]["monthly_budget"] == 400000 and t["fields"]["max_cpc"] == 4200 and t["currency_review"] is None


def test_business_review_is_offered_on_a_stopped_task():
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur biz {uuid.uuid4().hex[:6]}")
    tid = _open_task(cid, bid, {"monthly_budget": 1500, "budget_currency": "USD", "currency_stop": True})
    _link_account(admin, cid, "PKR")
    rv = admin.get(f"/tasks/{tid}").json()["currency_review"]
    assert rv["kind"] == "business" and rv["proposed"] == 420000


def test_confirm_converts_max_cpc_by_rate_and_leaves_finished_tasks():
    """#3/#4: the person's figure sets the budget; max CPC moves by the exchange rate; executed, running and enabled tasks keep the
    currency they were built in."""
    from app.models import Task
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur cpc {uuid.uuid4().hex[:6]}")
    open_id = _open_task(cid, bid, {"monthly_budget": 1500, "max_cpc": 15, "budget_currency": "USD"})
    done = {st: _open_task(cid, bid, {"monthly_budget": 1500, "budget_currency": "USD"}, status=st)
            for st in ("EXECUTED_PAUSED", "ENABLED", "RUNNING", "QUEUED", "EXECUTION_FAILED")}
    _link_account(admin, cid, "PKR")
    assert admin.post(f"/businesses/{bid}/budget-currency", {"monthly_budget": 300000}).status_code == 200
    with session_scope() as db:
        f = db.get(Task, open_id).fields
        assert f["monthly_budget"] == 300000 and f["max_cpc"] == 4200 and f["budget_currency"] == "PKR"
        for st, tid in done.items():
            assert db.get(Task, tid).fields == {"monthly_budget": 1500, "budget_currency": "USD"}, st


def test_change_budget_task_in_old_currency_stops(db):
    """#6: a budget change typed in USD never goes to a PKR account as PKR."""
    from app.models import Campaign
    from app.services import tasks_service
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur chg {uuid.uuid4().hex[:6]}", budget=0)
    aid = _link_account(admin, cid, "PKR")
    camp = Campaign(google_ads_account_id=aid, business_id=bid, client_id=cid, external_id=uuid.uuid4().hex[:10], name="C",
                    external_resource_name="customers/1/campaigns/2")
    db.add(camp)
    db.commit()
    tid = _open_task(cid, bid, {"monthly_budget": 1500, "budget_currency": "USD"}, task_type="CHANGE_BUDGET", status="QUEUED",
                     campaign_id=camp.id)
    tasks_service.run_task(tid)
    t = admin.get(f"/tasks/{tid}").json()
    assert t["status"] == "AWAITING_BUDGET_DECISION" and "PKR" in t["error"] and not t.get("approval_id"), (t["status"], t["error"])


def test_new_change_budget_task_is_stamped_in_the_campaign_account_currency(db):
    from app.models import Campaign
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur chg2 {uuid.uuid4().hex[:6]}", budget=0)
    aid = _link_account(admin, cid, "PKR")
    camp = Campaign(google_ads_account_id=aid, business_id=bid, client_id=cid, external_id=uuid.uuid4().hex[:10], name="C")
    db.add(camp)
    db.commit()
    from app.services import tasks_service
    assert tasks_service.task_money(db, SimpleTask(cid, bid, camp.id)) == "PKR"


class SimpleTask:
    def __init__(self, cid, bid, camp_id):
        self.client_id, self.business_id, self.campaign_id, self.fields = cid, bid, camp_id, {}


def test_validation_uses_the_payload_account_currency(db):
    """#7: a budget change for a campaign in the client's second (PKR) account is valid when it was prepared in PKR."""
    from app.services import validation
    admin = Api(ADMIN)
    cid, bid = _client(admin, f"Cur 2acct {uuid.uuid4().hex[:6]}", budget=0)
    _link_account(admin, cid, "USD")
    aid2 = _link_account(admin, cid, "PKR")
    acct2 = db.get(GoogleAdsAccount, aid2)
    payload = {"kind": "CHANGE_BUDGET", "customer_id": acct2.customer_id, "summary": {"currency": "PKR"},
               "operations": [{"resource": "campaign_budget", "op": "update", "fields": {"amount_micros": 49_000_000}}]}
    v = validation.validate(db, payload, db.get(Business, bid), run_adapter=False, check_landing_pages=False)
    assert "BUDGET_CURRENCY_UNCONFIRMED" not in [e["code"] for e in v.errors], v.errors


def test_client_budget_limit_is_converted():
    """#8: the client's USD limit is compared with PKR amounts only after conversion."""
    assert currency.amount_in(1500, "USD", "PKR") == 420000
    assert currency.amount_in(1500, "PKR", "PKR") == 1500
    assert currency.amount_in(None, "USD", "PKR") is None
