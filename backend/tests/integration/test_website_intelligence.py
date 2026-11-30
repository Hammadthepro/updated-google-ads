"""Website intelligence regression tests. The two sites are RECONSTRUCTIONS of the failures reported on napollo.net and
softwaredeveloperspro.com (tests/fakes/mock_world/regression_sites.py), plus focused unit cases for each extractor."""
from __future__ import annotations

from app.services import crawler_service
from app.services import website_intelligence as wi
from tests.conftest import ADMIN, Api

NAP, SDP = "https://www.napollo.example/", "https://www.softwaredeveloperspro.example/"
BAD_SERVICES = {"portfolio", "company", "about", "about us", "blog", "privacy policy", "cookie policy", "careers", "contact", "request a proposal",
                "get pricing", "case studies", "main navigation"}


def _onboard(site: str) -> dict:
    r = Api(ADMIN).post("/onboarding?sync=true", {"website": site})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------------------------------------ acceptance on the two regression sites
def test_napollo_identity_category_services_claims_and_geography():
    s = _onboard(NAP)
    f, intel = s["fields"], s["research"]["intelligence"]
    assert f["name"]["value"] == "Napollo" and f["name"]["value"] != "About Napollo" and f["name"]["method"] == "schema_organization"
    assert intel["organisation"]["types"] == ["Organization"] and "WebSite.publisher points to it" in intel["organisation"]["why"]
    assert f["category"]["value"] and "page" not in f["category"]["value"].lower() and f["category"]["method"] == "classified_from_services"
    names = {i["value"] for i in f["services"]["items"]}
    assert {"Search Engine Optimization", "Google Ads Management", "Social Media Marketing", "Custom Software Development",
            "Mobile App Development"} <= names
    assert not {n.lower() for n in names} & BAD_SERVICES and not any("@" in n or "555" in n for n in names)
    groups = {i["value"]: i["group"] for i in f["services"]["items"]}
    assert groups["Search Engine Optimization"] == "Digital Marketing" and groups["Custom Software Development"] == "Software Development"
    assert all(i["source_url"] for i in f["services"]["items"])  # each service keeps its source page
    rejected = {r["label"]: r["reason"] for r in intel["rejected_services"]}
    assert rejected["Request a Proposal"] and rejected["(212) 555-0142"] == "a phone number" and rejected["hello@napollo.example"] == "an email address"
    # selling points: short, prioritised differentiators; metrics / ratings / superlatives are classified claims, never verified facts
    sp = f["selling_points"]["items"]
    assert 1 <= len(sp) <= 6 and all(i["status"] != "verified" for i in sp)
    assert not any(k in i["value"].lower() for i in sp for k in ("roas", "5 stars", "#1", "best agency"))
    kinds = {c["kind"] for c in intel["claims"]}
    assert {"case_study_metric", "rating", "promotional", "years_in_business"} <= kinds
    assert all(c["verification"] == "unverified_claim" for c in intel["claims"] if c["kind"] in ("case_study_metric", "rating", "promotional"))
    assert intel["conflicts"] and intel["conflicts"][0]["field"] == "years_in_business" and intel["conflicts"][0]["values"] == [2008, 2016]
    assert "different founding years" in f["selling_points"]["note"]
    # geography: typed, de-duplicated, roles separated; only explicit areas and the business location are proposed
    geo = {g["label"]: g for g in intel["geography"]}
    assert geo["New York, NY"]["role"] == "business_location" and sum(1 for g in intel["geography"] if g["key"] == "city:new york:NY") == 1
    assert geo["United States"]["role"] == "nationwide_claim" and geo["Miami, FL"]["role"] == "case_study"
    assert geo["Brooklyn (New York, NY)"]["type"] == "neighborhood"
    areas = {i["value"]: i for i in f["service_areas"]["items"]}
    assert set(areas) == {"New York, NY", "Brooklyn, NY", "Queens, NY"} and "United States" not in areas and "Miami, FL" not in areas
    # contact, forms, tags, profile link
    assert f["phone"]["value"] == "(212) 555-0142" and f["email"]["value"].endswith("@napollo.example")
    assert f["address"]["value"].startswith("123 Example Street") and f["address"]["method"] == "street_address_text"
    assert f["lead_form_url"]["value"].endswith("/contact") and "Not submitted" in f["lead_form_url"]["note"]
    purposes = {x["purpose"] for x in intel["forms"]}
    assert {"lead", "newsletter", "search"} <= purposes
    assert f["thank_you_url"]["value"] == "https://www.napollo.example/thank-you/" and f["thank_you_url"]["status"] == "needs_verification"
    assert f["gbp_url"]["status"] == "needs_verification" and "candidate" in f["gbp_url"]["note"]
    assert all(f[k]["status"] != "verified" for k in ("name", "phone", "email", "address", "category"))  # no Places listing: nothing corroborated


def test_softwaredeveloperspro_navigation_schema_is_never_the_business():
    s = _onboard(SDP)
    f, intel = s["fields"], s["research"]["intelligence"]
    assert f["name"]["value"] == "Software Developers Pro" and f["name"]["value"] != "Main Navigation"
    assert "navigation" not in (f["category"]["value"] or "").lower() and f["category"]["value"] == "Software development company"
    names = [i["value"] for i in f["services"]["items"]]
    assert {"Custom Software Development", "Cloud & DevOps", "AI & Machine Learning", "Mobile App Development", "Web Application Development"} == set(names)
    assert len(names) == len(set(names)) and not {n.lower() for n in names} & BAD_SERVICES  # the "... Services" duplicate merged
    assert f["email"]["value"] == "sales@softwaredeveloperspro.example"  # the form placeholder email@example.com is ignored
    assert f["address"]["value"] == "500 Example Ave, San Francisco, CA 94105"
    assert f["lead_form_url"]["value"].endswith("/get-pricing") and f["thank_you_url"]["value"] is None
    assert "not assumed" in f["thank_you_url"]["note"] and f["gbp_url"]["value"] is None and f["gbp_url"]["status"] == "not_found"
    geo = {g["label"]: g["role"] for g in intel["geography"]}
    assert geo["United States"] == "nationwide_claim" and geo["Dallas, TX"] == "case_study"
    assert [i["value"] for i in f["service_areas"]["items"]] == ["San Francisco, CA"]


# ------------------------------------------------------------------------------------------------ unit cases
def _p(url, html):
    return crawler_service.parse_page(html, url)


def _ld(*nodes):
    import json
    return f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", "@graph": list(nodes)})}</script>'


def test_page_schema_types_are_never_identity_and_other_sites_organisations_are_rejected():
    html = ("<html><head><title>About Us | Acme Plumbing</title>" + _ld(
        {"@type": "AboutPage", "name": "About Us"}, {"@type": "SiteNavigationElement", "name": "Main Navigation"},
        {"@type": "BreadcrumbList", "name": "Breadcrumbs"},
        {"@type": "Organization", "name": "Big Client Corp", "url": "https://bigclient.example/"}) + "</head><body><main><h1>About</h1></main></body></html>")
    pages = [_p("https://www.acmeplumbing.example/", html)]
    assert wi.organisation(pages, "https://www.acmeplumbing.example/") is None  # a client's organisation is not this business
    name = wi.business_name(pages, "https://www.acmeplumbing.example/", None)
    assert name["value"] == "Acme Plumbing" and name["method"] == "homepage_title"  # "About Us" is a page label
    cat = wi.category(None, [], None)
    assert cat["value"] is None and "No business type" in cat["evidence"]


def test_specific_business_type_and_legal_name():
    html = "<html><head><title>Home</title>" + _ld({"@type": "Plumber", "@id": "https://acme.example/#org", "name": "Acme",
                                                    "legalName": "Acme Plumbing LLC", "url": "https://acme.example/"}) + "</head><body></body></html>"
    pages = [_p("https://acme.example/", html)]
    org = wi.organisation(pages, "https://acme.example/")
    assert org and wi.category(org, [], None)["value"] == "Plumber"
    n = wi.business_name(pages, "https://acme.example/", org)
    assert n["value"] == "Acme" and n["legal_name"] == "Acme Plumbing LLC"


def test_emails_decode_entities_and_obfuscation_and_reject_placeholders():
    html = ("<html><body><main><p>Write to sales&#64;acme.example or support [at] acme [dot] example.</p>"
            "<input placeholder='you@example.com'><a href='mailto:john@domain.com'>x</a>"
            "<span data-cfemail='422b2c242d0223212f276c273a232f322e27'>[email protected]</span></main></body></html>")
    p = _p("https://acme.example/contact", html)
    e = wi.email([p], None, "https://acme.example/", {p["url"]: "contact"})
    assert e["value"] in ("info@acme.example", "sales@acme.example", "support@acme.example")
    allv = {e["value"], *e["conflicts"]}
    assert {"sales@acme.example", "support@acme.example", "info@acme.example"} <= allv and "john@domain.com" not in allv


def test_forms_are_classified_by_purpose():
    f = lambda fields, **kw: {"fields": [{"name": n, "type": t, "placeholder": ""} for n, t in fields], "submit_text": kw.get("btn", ""),  # noqa: E731
                              "id": kw.get("id", ""), "class": kw.get("cls", ""), "action": "", "role": kw.get("role", "")}
    assert wi.classify_form(f([("name", "text"), ("email", "email"), ("message", "textarea")], btn="Send"), "", "contact")[0] == "lead"
    assert wi.classify_form(f([("email", "email")], btn="Subscribe", cls="newsletter"), "", "home")[0] == "newsletter"
    assert wi.classify_form(f([("s", "search")], role="search"), "", "home")[0] == "search"
    assert wi.classify_form(f([("log", "text"), ("pwd", "password")], btn="Log in"), "", "other")[0] == "login"


def test_geography_aliases_types_and_hierarchy():
    assert wi.canonical_place("NYC")["key"] == wi.canonical_place("New York City, NY")["key"] == wi.canonical_place("New York, NY")["key"]
    assert wi.canonical_place("Brooklyn")["type"] == "neighborhood" and wi.canonical_place("Brooklyn")["parent"] == "New York, NY"
    assert wi.canonical_place("Texas")["type"] == "state" and wi.canonical_place("78701")["type"] == "zip"
    assert wi.canonical_place("nationwide")["type"] == "country"
    assert wi.canonical_place("Lorem ipsum dolor") is None


def test_services_reject_chrome_ctas_contacts_and_keep_real_pages():
    for bad in ("Privacy Policy", "Cookie Policy", "Get Pricing", "Request a Proposal", "Portfolio", "Careers", "(646) 555-0101",
                "info@acme.example", "Learn more about our process today", "Main Navigation"):
        assert wi._bad_service(bad), bad
    for good in ("SEO", "Google Ads Management", "Custom Software Development", "Drain Cleaning"):
        assert wi._bad_service(good) is None, good
    assert wi.service_key("Search Engine Optimization Services") == wi.service_key("SEO")


def test_missing_fields_stay_unknown():
    p = _p("https://bare.example/", "<html><head><title>Welcome</title></head><body><main><p>Coming soon.</p></main></body></html>")
    a = wi.analyse([p], "https://bare.example/")
    for k in ("phone", "email", "address", "lead_form", "thank_you", "tags", "gbp", "category"):
        assert a[k]["value"] is None and a[k]["confidence"] == 0, k
    assert a["services"] == [] and a["geography"] == []


def test_acceptance_checks_pass_on_both_regression_sites_and_catch_the_reported_failures():
    for site, name in ((NAP, "Napollo"), (SDP, "Software Developers Pro")):
        s = _onboard(site)
        checks = wi.acceptance_checks(s["fields"], s["research"], expect_name=name)
        assert all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    broken = {"name": {"value": "About Napollo", "status": "needs_verification"}, "category": {"value": "Site Navigation Element", "status": "needs_verification"},
              "services": {"status": "needs_verification", "items": [{"value": "Main Navigation"}, {"value": "(212) 555-0142"}, {"value": "SEO"}, {"value": "SEO Services"}]},
              "service_areas": {"status": "needs_verification", "items": [{"value": "New York, NY"}, {"value": "NYC"}]}}
    failed = {c["check"] for c in wi.acceptance_checks(broken, {"pages_read": ["x"]}, expect_name="Napollo") if not c["ok"]}
    assert {"business name is not a page or navigation label", "business name matches the expected name", "category is not a page/navigation schema type",
            "no navigation, CTA, phone or email item is a service", "services are not duplicated", "service areas are not duplicated"} <= failed
