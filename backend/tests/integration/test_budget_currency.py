"""Budgets follow the linked Google Ads account's currency (plan: docs/superpowers/plans/2026-12-11-account-currency.md).

Live cause: Parker & Sons' USD 1,500/month was published to a PKR-billed account as PKR 1,500 (~USD 5), because the number was sent
unconverted. Money is now in the account's currency, and a conversion is proposed and confirmed by a person, never applied silently."""
from __future__ import annotations

import uuid

import pytest

from app.adapters import registry
from app.db.session import session_scope
from app.models import Business, GoogleAdsAccount, MockCustomer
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

def _open_task(cid: str, bid: str, fields: dict) -> str:
    from app.models import Task
    with session_scope() as db:
        b = db.get(Business, bid)
        t = Task(workspace_id=b.workspace_id, client_id=cid, business_id=bid, task_type="BUILD_CAMPAIGN", fields=fields,
                 status="AWAITING_BUDGET_DECISION")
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
