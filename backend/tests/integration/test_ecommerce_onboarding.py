"""Business-model-aware onboarding. The store is a RECONSTRUCTION of the e-commerce failures reported on clean-leash.dog
(tests/fakes/mock_world/regression_sites.py): store navigation taken as services, the /m/create-account registration form taken as a lead
form, and no products, collections, cart, checkout or shipping evidence."""
from __future__ import annotations

import pytest

from app.services import crawler_service
from app.services import website_intelligence as wi
from tests.conftest import ADMIN, Api

CL, NAP = "https://www.cleanleash.example/", "https://www.napollo.example/"
STORE_CHROME = {"shop", "quick start", "account", "cart", "privacy policy", "sale", "shipping policy", "refund policy"}


def _onboard(site: str) -> dict:
    r = Api(ADMIN).post("/onboarding?sync=true", {"website": site})
    assert r.status_code == 200, r.text
    return r.json()


def test_store_is_detected_as_ecommerce_with_products_collections_paths_and_policies():
    s = _onboard(CL)
    f, intel = s["fields"], s["research"]["intelligence"]
    bm = intel["business_model"]
    assert bm["model"] == "ecommerce" and bm["primary_conversion"] == "purchase" and bm["status"] == "inferred"
    assert any("Product structured data" in x["signal"] for x in bm["signals"]["ecommerce"])
    prods = {p["name"]: p for p in intel["products"]}
    assert prods["Self-Cleaning Leash"]["price"] == 34.99 and prods["Self-Cleaning Leash"]["currency"] == "USD"
    assert prods["Leash Wash Kit"]["method"] == "schema_product" and prods["Leash Wash Kit"]["source_url"].endswith("/products/leash-wash-kit")
    cols = {c["name"] for c in intel["collections"]}
    assert cols == {"Leashes", "Cleaning Kits"}  # "Sale" and "Shop" are merchandising / navigation, not categories
    # offerings = product categories; never the store navigation
    names = {i["value"] for i in f["services"]["items"]}
    assert {"Leashes", "Cleaning Kits"} <= names and not {n.lower() for n in names} & STORE_CHROME
    paths = intel["commerce"]["paths"]
    assert paths["cart"]["url"].endswith("/cart") and paths["registration"]["url"].endswith("/m/create-account")
    pol = {p["kind"]: p for p in intel["commerce"]["policies"]}
    assert pol["shipping"]["read"] and "2 business days" in pol["shipping"]["summary"] and pol["returns"]["read"]
    regions = {r["region"].lower(): r for r in intel["commerce"]["shipping_regions"]}
    assert "united states" in regions and not regions["united states"]["excluded"]
    assert any(r["excluded"] and "po boxes" in r["region"].lower() for r in regions.values())
    # the crawler never reads the cart or checkout
    assert not any(u.rstrip("/").endswith(("/cart", "/checkout")) for u in s["research"]["pages_read"])
    assert f["category"]["value"] and f["category"]["provenance"] in ("inferred", "website_states")


def test_store_forms_are_typed_and_registration_is_never_the_lead_form():
    s = _onboard(CL)
    forms = {(f["page"].rstrip("/").rsplit("/", 1)[-1] or "home", f["purpose"]) for f in s["research"]["intelligence"]["forms"]}
    purposes = {p for _, p in forms}
    assert ("create-account", "registration") in forms
    assert "checkout" in purposes and "newsletter" in purposes
    lead = s["fields"]["lead_form_url"]
    assert lead["value"] and lead["value"].rstrip("/").endswith("/contact")  # the real contact form, not account creation
    reg = [f for f in s["research"]["intelligence"]["forms"] if f["purpose"] == "registration"]
    assert reg and all(not f["is_conversion"] and f["type_label"] == "Account registration" for f in reg)


def test_field_provenance_and_review_summary():
    s = _onboard(CL)
    f, intel = s["fields"], s["research"]["intelligence"]
    assert f["name"]["provenance"] == "website_states"  # read from the website: never "independently verified"
    assert all(i["provenance"] in ("website_states", "inferred") for i in f["services"]["items"])
    assert f["thank_you_url"]["provenance"] == "not_found"
    assert not any(r.get("provenance") == "independently_verified" for r in f.values() if isinstance(r, dict))
    topics = {x["topic"]: x for x in intel["review_summary"]}
    assert topics["Business model"]["provenance"] == "inferred" and "purchase" in topics["Business model"]["text"]
    assert "United States" in topics["Shipping regions"]["text"]
    assert "Account registration" in topics["Forms"]["text"] and "No form was submitted" in topics["Forms"]["text"]
    assert {x["provenance"] for x in intel["review_summary"]} <= set(wi.PROVENANCE)


def test_agency_is_not_classified_as_a_store():
    s = _onboard(NAP)
    bm = s["research"]["intelligence"]["business_model"]
    assert bm["model"] == "b2b_lead_gen" and "ecommerce" not in bm["components"]
    assert s["research"]["intelligence"]["products"] == []


@pytest.mark.parametrize("form,page,expected", [
    ({"fields": [{"name": "first_name", "type": "text", "placeholder": ""}, {"name": "email", "type": "email", "placeholder": ""},
                 {"name": "password", "type": "password", "placeholder": ""}], "submit_text": "Create account"}, "/m/create-account", "registration"),
    ({"fields": [{"name": "name", "type": "text", "placeholder": ""}, {"name": "email", "type": "email", "placeholder": ""}],
      "submit_text": "Create account"}, "/m/create-account", "registration"),  # no password: still registration, never a lead
    ({"fields": [{"name": "email", "type": "email", "placeholder": ""}, {"name": "password", "type": "password", "placeholder": ""}],
      "submit_text": "Sign in"}, "/account/login", "login"),
    ({"fields": [{"name": "email", "type": "email", "placeholder": ""}], "submit_text": "Subscribe", "class": "newsletter"}, "/", "newsletter"),
    ({"fields": [{"name": "quantity", "type": "number", "placeholder": ""}], "submit_text": "Add to cart", "action": "/cart/add"},
     "/products/x", "checkout"),
    ({"fields": [{"name": "name", "type": "text", "placeholder": ""}, {"name": "phone", "type": "tel", "placeholder": ""},
                 {"name": "date", "type": "date", "placeholder": ""}], "submit_text": "Book appointment"}, "/book", "booking"),
    ({"fields": [{"name": "name", "type": "text", "placeholder": ""}, {"name": "email", "type": "email", "placeholder": ""},
                 {"name": "message", "type": "textarea", "placeholder": ""}], "submit_text": "Send"}, "/contact", "lead"),
])
def test_form_types(form, page, expected):
    assert wi.classify_form({"id": "", "class": "", "action": "", "role": "", **form}, "https://x.example" + page, "")[0] == expected


def test_crawler_never_fetches_cart_or_checkout_and_reads_policies():
    crawl = crawler_service.crawl(CL, max_pages=12, max_depth=2)
    read = [p["url"].rstrip("/") for p in crawl["pages"]]
    assert not any(u.endswith(("/cart", "/checkout")) for u in read)
    assert any(u.endswith("/cart") for u in crawl["not_fetched"])
    assert any(u.endswith("/policies/shipping-policy") for u in read) and any(u.endswith("/contact") for u in read)


def test_acceptance_checks_pass_on_the_store_and_catch_the_reported_store_failures():
    s = _onboard(CL)
    checks = wi.acceptance_checks(s["fields"], s["research"], expect_name="Clean Leash")
    assert all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    names = {c["check"] for c in checks}
    assert {"business model detected", "store: products or collections found", "store policies found"} <= names
    # the reported failure: navigation as services and the registration form as the lead form
    intel = {**s["research"]["intelligence"],
             "forms": [{"page": "https://www.cleanleash.example/m/create-account", "purpose": "registration", "type_label": "Account registration"}]}
    broken = {**s["fields"], "services": {"status": "needs_verification", "items": [{"value": "Shop"}, {"value": "Quick Start"}, {"value": "Cart"}]},
              "lead_form_url": {"value": "https://www.cleanleash.example/m/create-account", "status": "needs_verification"}}
    failed = {c["check"] for c in wi.acceptance_checks(broken, {**s["research"], "intelligence": intel}) if not c["ok"]}
    assert {"the lead form is not a registration, newsletter, login or checkout form", "no navigation, CTA, phone or email item is a service",
            "store navigation (Shop, Cart, Account, Quick Start…) is not an offering"} <= failed
