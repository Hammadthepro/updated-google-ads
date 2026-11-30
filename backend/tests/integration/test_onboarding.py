"""Website-first onboarding: one field (the website), researched fields with source and verification status, team review (edit, add,
remove), confirmation into the client profile with per-field provenance; nothing assumed or fabricated."""
from __future__ import annotations

from app.db.session import session_scope
from app.models import Business, OnboardingSession
from tests.conftest import ADMIN, ANALYST, Api

LAKE = "https://www.lakeviewroofing.example/"


def _start(api: Api, website: str, status: int = 200) -> dict:
    r = api.post("/onboarding?sync=true", {"website": website})
    assert r.status_code == status, r.text
    return r.json()


def _fresh(website: str) -> None:
    """Each test onboards the fixture site from scratch: a client created by an earlier test would make the website a duplicate."""
    with session_scope() as db:
        for b in db.query(Business).filter(Business.website_url.ilike(f"%{website.split('//')[1].strip('/')}%")):
            b.website_url = f"https://archived-{b.id[:6]}.example/"


def test_only_the_website_is_required_and_every_field_has_a_source_and_status():
    _fresh(LAKE)
    s = _start(Api(ADMIN), "lakeviewroofing.example")
    assert s["status"] == "READY_FOR_REVIEW" and s["website_url"].startswith("https://")
    f = s["fields"]
    assert set(s["order"]) == set(f) and all(k in s["labels"] for k in f)
    for k, r in f.items():
        assert r["status"] in ("verified", "needs_verification", "not_found"), k
        if r["status"] != "not_found":
            assert (r.get("source") or r.get("items")), k
    # cross-checked with the Google Places listing that has the SAME website -> verified
    assert f["name"]["value"] == "Lakeview Roofing" and f["name"]["status"] == "verified" and "Google Places" in f["name"]["source"]
    assert f["phone"]["status"] == "verified" and f["phone"]["value"].replace(" ", "").endswith("777-1200")
    assert f["address"]["value"].startswith("410 Example Blvd") and f["address"]["status"] == "verified"
    assert f["gbp_url"]["status"] == "verified"
    # single-source website values need verification; nothing about tracking is assumed
    assert f["email"]["value"] == "hello@lakeviewroofing.example" and f["email"]["status"] == "needs_verification"
    assert f["lead_form_url"]["value"].endswith("/contact") and f["lead_form_url"]["status"] == "needs_verification"
    assert "not tested" in f["lead_form_url"]["note"]
    assert f["thank_you_url"]["value"].endswith("/thank-you") and f["thank_you_url"]["status"] == "needs_verification"
    assert f["gtm_id"]["value"] == "GTM-SIM1234" and "not that conversion tracking works" in f["gtm_id"]["note"]
    services = {i["value"]: i for i in f["services"]["items"]}
    assert {"Roof Repair", "Roof Replacement", "Gutter Installation"} <= set(services)
    assert services["Roof Repair"]["landing_page"].endswith("/roof-repair") and services["Roof Repair"]["status"] == "needs_verification"
    areas = {i["value"]: i for i in f["service_areas"]["items"]}
    assert {"Austin, TX", "Round Rock, TX", "Cedar Park, TX", "78664"} <= set(areas)
    assert "78701" not in areas  # the office ZIP is part of the business address, not a stated service area
    assert areas["Austin, TX"]["role"] == "business_location" and areas["78664"]["type"] == "zip"
    assert areas["Austin, TX"]["status"] == "verified"  # website address + Google Places location
    assert areas["Round Rock, TX"]["source"] == "Service area (schema area served)"
    assert any("licensed" in i["value"].lower() for i in f["selling_points"]["items"])
    assert s["research"]["pages_read"] and s["summary"]["verified"] >= 5


def test_a_bare_website_yields_not_found_not_guesses():
    s = _start(Api(ADMIN), "https://www.bareminimum.example/")
    f = s["fields"]
    for k in ("phone", "email", "lead_form_url", "thank_you_url", "gtm_id", "gbp_url", "address", "category"):
        assert f[k]["value"] is None and f[k]["status"] == "not_found", k
    assert "not assumed" in f["thank_you_url"]["note"] and f["service_areas"]["items"] == []
    assert f["website"]["status"] == "verified"


def test_an_unreadable_website_still_opens_the_review_with_everything_not_found():
    s = _start(Api(ADMIN), "https://www.no-fixture-here.example/")
    assert s["status"] == "READY_FOR_REVIEW"
    assert all(s["fields"][k]["status"] == "not_found" for k in ("name", "phone", "services"))
    assert s["fields"]["website"]["status"] == "needs_verification"
    assert any("could not be read" in n for n in s["research"]["notes"])


def test_invalid_duplicate_and_unauthorized_starts_are_refused():
    api = Api(ADMIN)
    assert api.post("/onboarding?sync=true", {"website": ""}).status_code == 422
    assert api.post("/onboarding?sync=true", {"website": "not a website"}).status_code == 422
    dup = api.post("/onboarding?sync=true", {"website": "https://www.northsideplumbing.example/"})
    assert dup.status_code == 409 and "already belongs to client" in dup.text
    assert Api(ANALYST).post("/onboarding?sync=true", {"website": "https://www.bareminimum.example/"}).status_code == 403


def test_the_team_edits_adds_and_removes_and_the_changes_are_recorded():
    _fresh(LAKE)
    api = Api(ADMIN)
    s = _start(api, LAKE)
    areas = [i["value"] for i in s["fields"]["service_areas"]["items"] if i["value"] != "78664"] + ["Georgetown, TX"]
    r = api.put(f"/onboarding/{s['id']}/fields", {"fields": {"phone": "(555) 777-1299", "service_areas": areas, "website": "x"}})
    assert r.status_code == 200, r.text
    f = r.json()["fields"]
    assert f["phone"]["value"] == "(555) 777-1299" and f["phone"]["edited"] and f["phone"]["status"] == "verified"
    assert f["phone"]["source"] == "Entered by the team" and f["phone"]["original"].replace(" ", "").endswith("777-1200")
    vals = {i["value"]: i for i in f["service_areas"]["items"]}
    assert "78664" not in vals and f["service_areas"]["removed"] == ["78664"] and vals["Georgetown, TX"]["source"] == "Added by the team"
    assert vals["Round Rock, TX"]["source"] == "Service area (schema area served)"  # kept items keep their provenance
    assert f["website"]["value"] == s["fields"]["website"]["value"]  # the researched URL itself is not editable here


def test_confirming_creates_the_profile_with_per_field_provenance_and_cannot_repeat():
    _fresh(LAKE)
    api = Api(ADMIN)
    s = _start(api, LAKE)
    r = api.post(f"/onboarding/{s['id']}/confirm?audit=none", {"fields": {"selling_points": ["Licensed and insured roofers", "Storm damage specialists"]},
                                                             "weekly_conversion_target": 6})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["onboarding"]["status"] == "CONFIRMED" and out["onboarding"]["client_id"] == out["client_id"]
    prof = api.get(f"/client-profiles/{out['client_id']}").json()
    assert prof["name"] == "Lakeview Roofing" and "Austin, TX" in prof["service_areas"] and prof["targeting_mode"] == "AREAS"
    with session_scope() as db:
        b = db.get(Business, out["business_id"])
        p = b.field_provenance
        assert set(p) >= {"name", "phone", "email", "lead_form_url", "thank_you_url", "gtm_id", "gbp_url", "address", "services", "service_areas"}
        assert p["name"]["verification"] == "verified" and "Google Places" in p["name"]["source"] and p["name"]["confirmed_by_id"]
        assert p["email"]["verification"] == "needs_verification" and p["thank_you_url"]["source_url"].endswith("/thank-you")
        sp = {i["value"]: i for i in p["selling_points"]["items"]}
        assert p["selling_points"]["edited"] and sp["Storm damage specialists"]["source"] == "Added by the team"
        assert sp["Licensed and insured roofers"]["source"].startswith("Website text")  # a kept item keeps where it was found
        assert any(i["verification"] == "verified" for i in p["service_areas"]["items"])
        assert b.address.startswith("410 Example Blvd") and b.gtm_id == "GTM-SIM1234"
        assert {s_.name: s_.landing_page_url for s_ in b.services}["Roof Repair"].endswith("/roof-repair")
        assert db.get(OnboardingSession, s["id"]).confirmed_by_id
    assert api.post(f"/onboarding/{s['id']}/confirm?audit=none", {}).status_code == 409


def test_confirmation_runs_the_same_validation_as_the_manual_form():
    api = Api(ADMIN)
    s = _start(api, "https://www.bareminimum.example/")
    r = api.post(f"/onboarding/{s['id']}/confirm?audit=none", {})
    assert r.status_code == 422
    errs = r.json()["error"]["details"]["fields"]
    assert {"category", "phone", "services", "service_areas"} <= set(errs)
    assert s["fields"]["name"]["status"] == "needs_verification"  # read from the page title only: a person must check it
    r = api.post(f"/onboarding/{s['id']}/confirm?audit=none", {"fields": {"name": "Bare Minimum Co", "category": "Handyman",
                                                                        "phone": "(555) 888-0101", "services": ["Handyman repairs"],
                                                                        "service_areas": ["Austin, TX"]}})
    assert r.status_code == 200, r.text
    with session_scope() as db:
        p = db.get(Business, r.json()["business_id"]).field_provenance
        assert p["phone"]["source"] == "Entered by the team" and p["email"]["verification"] == "not_found"


def test_later_profile_edits_keep_the_confirmed_address_and_update_provenance():
    _fresh(LAKE)
    api = Api(ADMIN)
    s = _start(api, LAKE)
    out = api.post(f"/onboarding/{s['id']}/confirm?audit=none", {}).json()
    form = api.get(f"/client-profiles/{out['client_id']}").json()
    assert form["provenance"]["phone"]["verification"] == "verified"
    r = api.put(f"/client-profiles/{out['client_id']}", {"profile": {**form, "phone": "(555) 777-0000"}})
    assert r.status_code == 200, r.text
    with session_scope() as db:
        b = db.get(Business, out["business_id"])
        assert b.address.startswith("410 Example Blvd")  # not replaced by the first service area
        assert b.field_provenance["phone"]["source"] == "Edited in the client profile" and b.field_provenance["phone"]["edited"]
        assert b.field_provenance["name"]["source"].startswith("Website structured data")  # untouched fields keep their source
