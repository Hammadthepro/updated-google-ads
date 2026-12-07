"""SaaS layer: sign-up provisioning, tenant isolation, platform-only areas, Creem webhooks (signature, idempotency, activation only from
verified data), atomic usage limits, and the AI catalogue never exposing provider details to customers."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from app.core import tenancy
from app.core.config import reset_settings_cache
from app.db.session import session_scope
from app.models import Client, User
from app.models.saas import Plan, Subscription
from app.services.saas import entitlements, usage
from tests.conftest import SUPER, Api

WEBHOOK_SECRET = "whsec_test_" + "s" * 24


def _customer() -> tuple[str, str]:
    """A user as Better Auth creates it at sign-up (no workspace yet); the first API call provisions their workspace."""
    email = f"owner-{uuid.uuid4().hex[:8]}@customer.example"
    with session_scope() as db:  # a plain insert, like the auth service's (ORM inserts outside a scope belong to the platform)
        db.execute(insert(User.__table__).values(id=uuid.uuid4().hex, email=email, name="Casey Customer", email_verified=True))
    me = Api(email).get("/auth/me")
    assert me.status_code == 200, me.text
    return email, me.json()["workspace"]["id"]


def test_sign_up_provisions_an_own_workspace_on_the_free_plan():
    email, wid = _customer()
    me = Api(email).get("/auth/me").json()
    assert me["workspace"]["is_platform"] is False and me["workspace"]["is_owner"] is True
    assert me["user"]["role"] == "ADMIN" and me["is_platform_admin"] is False
    assert me["plan"] and me["plan"]["is_free"] and me["subscription_status"] == "free"
    assert Api(email).get("/auth/me").json()["workspace"]["id"] == wid  # provisioned once


def test_customers_never_see_another_workspaces_data():
    email, _ = _customer()
    with session_scope() as db:
        platform_client = db.scalar(select(Client.id).limit(1))
    assert platform_client, "the seed has platform clients"
    api = Api(email)
    listing = api.get("/clients").json()
    rows = listing.get("items", []) if isinstance(listing, dict) else listing
    assert platform_client not in {c.get("id") for c in rows}
    assert api.get(f"/clients/{platform_client}").status_code == 404


@pytest.mark.parametrize("path", ["/integrations", "/admin/overview", "/admin/workspaces", "/ai/roles"])
def test_company_configuration_and_admin_are_platform_only(path):
    email, _ = _customer()
    assert Api(email).get(path).status_code == 403
    assert Api(SUPER).get(path).status_code == 200


def test_public_pricing_needs_no_session_and_hides_internal_ids():
    r = Api().get("/public/plans")
    assert r.status_code == 200 and r.json()["plans"]
    for plan in r.json()["plans"]:
        assert not {k for k in plan if k.startswith("creem") or "cost" in k}
        assert all(set(m) <= {"id", "category", "category_label", "name", "model_name", "description", "use_cases", "campaign_limit"}
                   for m in plan["models"])



@pytest.mark.parametrize("raw,expected", [
    ("", None), ("sales@countersign.example", {"kind": "email", "href": "mailto:sales@countersign.example"}),
    ("https://cal.example/sales", {"kind": "url", "href": "https://cal.example/sales"}),
    ("http://insecure.example", None), ("javascript:alert(1)", None), ("not an address", None),
])
def test_sales_contact_accepts_only_an_email_or_an_https_link(monkeypatch, raw, expected):
    monkeypatch.setenv("SALES_CONTACT", raw)
    reset_settings_cache()
    try:
        got = Api().get("/public/plans").json()["sales_contact"]
    finally:
        monkeypatch.undo()
        reset_settings_cache()
    assert (got and {k: got[k] for k in ("kind", "href")}) == expected


def test_business_starting_plan_has_40_builds_and_3500_ai_runs():
    from app.services.saas.plans import DEFAULT_PLANS
    business = next(p for p in DEFAULT_PLANS if p["code"] == "business")
    assert business["limits"]["campaigns"] == 40 and business["limits"]["ai_runs"] == 3500
    assert "40 campaign builds per month" in business["highlights"]

def test_customer_model_list_never_exposes_providers_keys_or_costs():
    email, _ = _customer()
    r = Api(email).get("/models")
    assert r.status_code == 200
    for secret_field in ("api_key", "provider", "cost_per", "input_cost", "output_cost", "key_fingerprint"):
        assert secret_field not in r.text


# ------------------------------------------------------------------ Creem webhooks
@pytest.fixture
def creem_secret(monkeypatch):
    monkeypatch.setenv("CREEM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.delenv("CREEM_API_KEY", raising=False)  # no API calls: the signed event is applied as is
    reset_settings_cache()
    yield
    monkeypatch.undo()
    reset_settings_cache()


def _paid_plan() -> tuple[str, str]:
    product = f"prod_{uuid.uuid4().hex[:12]}"
    with session_scope() as db:
        plan = db.scalar(select(Plan).where(Plan.is_free.is_(False), Plan.is_active.is_(True)).order_by(Plan.sort_order))
        plan.creem_product_monthly = product
        return plan.id, product


def _send(event: dict, secret: str = WEBHOOK_SECRET):
    from app.main import app
    raw = json.dumps(event).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return TestClient(app).post("/api/v1/billing/webhooks/creem", content=raw, headers={"creem-signature": sig, "Content-Type": "application/json"})


def _subscription_event(wid: str, product: str, status: str = "active") -> dict:
    return {"id": f"evt_{uuid.uuid4().hex[:12]}", "eventType": f"subscription.{status}",
            "object": {"id": f"sub_{wid[:8]}", "status": status, "product": {"id": product}, "customer": {"id": f"cus_{wid[:8]}"},
                       "metadata": {"workspace_id": wid}, "current_period_start_date": "2026-12-01T00:00:00Z",
                       "current_period_end_date": "2027-01-01T00:00:00Z"}}


def test_webhooks_with_a_bad_signature_change_nothing(creem_secret):
    _, wid = _customer()
    plan_id, product = _paid_plan()
    assert _send(_subscription_event(wid, product), secret="wrong-secret").status_code == 401
    with session_scope() as db, tenancy.unscoped():
        sub = db.scalar(select(Subscription).where(Subscription.workspace_id == wid))
        assert sub is None or sub.plan_id != plan_id


def test_a_verified_subscription_event_activates_the_plan_once(creem_secret):
    email, wid = _customer()
    plan_id, product = _paid_plan()
    event = _subscription_event(wid, product)
    r = _send(event)
    assert r.status_code == 200 and r.json()["status"] == "processed", r.text
    assert _send(event).json()["status"] == "duplicate"  # retries are idempotent
    me = Api(email).get("/auth/me").json()
    assert me["plan"]["id"] == plan_id and me["subscription_status"] == "active"
    other_email, other_wid = _customer()  # the other workspace is untouched
    assert Api(other_email).get("/auth/me").json()["subscription_status"] == "free"


def test_a_checkout_return_url_alone_never_activates_a_plan():
    email, _ = _customer()
    api = Api(email)
    before = api.get("/auth/me").json()["subscription_status"]
    api.get("/billing?checkout=return")
    assert api.get("/auth/me").json()["subscription_status"] == before == "free"


# ------------------------------------------------------------------ usage limits
def test_concurrent_consumption_never_exceeds_the_limit():
    _, wid = _customer()
    period = usage.period_key("month")
    wins: list[bool] = []

    def take():
        with session_scope() as db:
            wins.append(usage.try_consume(db, wid, "campaigns", period, 1, 5))
    threads = [threading.Thread(target=take) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wins.count(True) == 5
    with session_scope() as db:
        assert usage.used(db, wid, "campaigns", period) == 5


def test_campaign_builds_stop_at_the_plan_limit():
    _, wid = _customer()
    with session_scope() as db, tenancy.scope(wid):
        limit = entitlements.current(db).limit("campaigns")
        assert limit is not None and limit > 0
        for _ in range(limit):
            assert entitlements.consume_campaign(db, None)
        with pytest.raises(entitlements.LimitReached):
            entitlements.consume_campaign(db, None)


def test_revenue_report_groups_payments_by_month_on_postgres():
    """Regression: the month expression must be identical in SELECT and GROUP BY, or Postgres rejects the report (500)."""
    from datetime import datetime, timezone

    from app.models.saas import Payment
    _, wid = _customer()
    now = datetime.now(timezone.utc)
    with session_scope() as db, tenancy.unscoped():
        for cents, refunded in ((4900, 0), (14900, 900)):
            db.add(Payment(workspace_id=wid, creem_transaction_id=f"tx_{uuid.uuid4().hex[:12]}", amount_cents=cents,
                           refunded_cents=refunded, currency="USD", paid_at=now))
    r = Api(SUPER).get("/admin/reports/revenue")
    assert r.status_code == 200, r.text
    month = next(m for m in r.json()["months"] if m["month"] == now.strftime("%Y-%m") and m["currency"] == "USD")
    assert month["payments"] >= 2 and month["gross_cents"] >= 19800 and month["net_cents"] == month["gross_cents"] - month["refunded_cents"]


def test_platform_workspace_is_recognised_right_after_a_restart():
    """With an empty platform-id cache (a fresh process) the platform admins' workspace must not be taken for a customer's."""
    with session_scope() as db:
        pid = tenancy.platform_workspace_id(db)
    tenancy.reset_cache()
    assert tenancy.is_tenant_workspace(pid) is False
    assert tenancy.is_tenant_workspace("some-customer-workspace") is True
