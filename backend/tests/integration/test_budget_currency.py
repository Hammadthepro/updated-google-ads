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
