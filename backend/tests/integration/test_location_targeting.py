"""Verified cities and ZIP codes become Google location criteria (geo target constants, never raw names); radius targeting only when chosen
or when no areas exist; unresolved areas block instead of being sent as strings."""
from __future__ import annotations

from types import SimpleNamespace

from app.adapters import registry
from app.db.session import session_scope
from app.models import Business
from app.services import campaign_settings, planner
from tests.conftest import ADMIN, Api
from tests.integration.test_onboarding import LAKE, _fresh, _start

AREAS = [{"label": "Austin, TX", "city": "Austin", "state": "TX", "zip": ""}, {"label": "78664", "city": "", "state": "", "zip": "78664"},
         {"label": "Cedar Park, TX 78613", "city": "Cedar Park", "state": "TX", "zip": "78613"}]


def biz(**kw):
    return SimpleNamespace(**{"service_areas": AREAS, "zip_codes": [], "targeting_mode": "AREAS", "address": "410 Example Blvd, Austin, TX",
                              "default_radius_miles": 15, **kw})


def _settings(b, fields=None):
    return {"location": campaign_settings.target_location(b, fields or {}), "issues": []}


def test_areas_mode_targets_cities_by_name_lookup_and_zips_by_postal_code():
    loc = campaign_settings.target_location(biz(), {})
    assert loc["mode"] == "areas" and loc["places"] == ["Austin, TX"] and loc["zip_codes"] == ["78613", "78664"]
    st = _settings(biz())
    ops = planner.location_ops("temp:1", biz(), {}, st)
    kinds = {o["fields"]["type"] for o in ops}
    assert kinds == {"LOCATION"}  # no PROXIMITY radius when specific areas are known
    consts = [o["fields"]["location"]["geo_target_constant"] for o in ops]
    assert all(c.startswith("geoTargetConstants/") for c in consts) and len(consts) == 3
    assert {o["fields"].get("place") for o in ops} - {None} == {"Austin, TX"} and {o["fields"].get("zip") for o in ops} - {None} == {"78613", "78664"}
    assert st["issues"] == [] and len(st["location"]["resolved"]) == 3


def test_radius_only_when_chosen_or_when_no_areas_exist():
    r = campaign_settings.target_location(biz(targeting_mode="RADIUS"), {})
    assert r["mode"] == "radius" and "radius chosen" in r["label"]
    r2 = campaign_settings.target_location(biz(service_areas=[]), {})
    assert r2["mode"] == "radius" and "no service areas" in r2["label"]
    ops = planner.location_ops("temp:1", biz(targeting_mode="RADIUS"), {}, _settings(biz(targeting_mode="RADIUS")))
    assert [o["fields"]["type"] for o in ops] == ["PROXIMITY"]
    assert campaign_settings.target_location(biz(service_areas=[], address=""), {})["mode"] is None


def test_a_campaign_selection_overrides_the_profile_areas_and_legacy_zip_lists_still_count():
    loc = campaign_settings.target_location(biz(), {"service_areas": ["Round Rock, TX"]})
    assert loc["places"] == ["Round Rock, TX"] and loc["zip_codes"] == []
    legacy = campaign_settings.target_location(biz(service_areas=[], zip_codes=["43215", "43004"]), {})
    assert legacy["mode"] == "areas" and legacy["zip_codes"] == ["43004", "43215"]
    assert campaign_settings.target_location(biz(), {"zip_codes": ["73301"]})["mode"] == "zip_codes"  # explicit task ZIPs (unchanged)


def test_unresolvable_areas_and_a_missing_lookup_block_instead_of_sending_names(monkeypatch):
    b = biz(service_areas=[{"label": "Nowhere, TX", "city": "Nowhere", "state": "TX", "zip": ""}])
    st = _settings(b)
    assert planner.location_ops("temp:1", b, {}, st) == []
    assert st["issues"][0]["code"] == "UNRESOLVED_LOCATION" and "Nowhere, TX" in st["issues"][0]["message"] and st["issues"][0]["blocking"]
    real_optional = registry.optional
    monkeypatch.setattr(registry, "optional", lambda name: None if name == "keyword_research" else real_optional(name))
    st2 = _settings(biz())
    assert planner.location_ops("temp:1", biz(), {}, st2) == [] and st2["issues"][0]["code"] == "LOCATION_IDS_UNAVAILABLE"


def test_an_onboarded_client_builds_a_campaign_targeting_its_verified_areas():
    _fresh(LAKE)
    api = Api(ADMIN)
    s = _start(api, LAKE)
    out = api.post(f"/onboarding/{s['id']}/confirm?audit=none", {"weekly_conversion_target": 3,
                                                              "fields": {"service_areas": ["Austin, TX", "Round Rock, TX", "78664"]}}).json()
    with session_scope() as db:
        db.get(Business, out["business_id"]).business_hours = {"mon-fri": "08:00-17:00"}
    t = api.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": out["client_id"], "business_id": out["business_id"],
                                      "fields": {"monthly_budget": 2500}}).json()
    assert t.get("approval_id"), (t["status"], t["error"])
    a = api.get(f"/approvals/{t['approval_id']}").json()
    crit = [o["fields"] for o in a["payload"]["operations"] if o["resource"] == "campaign_criterion" and o["fields"]["type"] in ("LOCATION", "PROXIMITY")]
    assert crit and all(c["type"] == "LOCATION" and c["location"]["geo_target_constant"].startswith("geoTargetConstants/") for c in crit)
    assert {c.get("place") for c in crit} - {None} == {"Austin, TX", "Round Rock, TX"} and {c.get("zip") for c in crit} - {None} == {"78664"}
    assert "3 service area(s)" in a["payload"]["summary"]["locations"]
    assert not any(b["code"] in ("LOCATIONS", "NO_TARGET_LOCATION", "UNRESOLVED_LOCATION") for b in a["technical_blockers"])
    # the campaign's own selection (editable on the task form) narrows the targeting
    t2 = api.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": out["client_id"], "business_id": out["business_id"],
                                       "fields": {"monthly_budget": 2500, "service_areas": ["78664"]}}).json()
    a2 = api.get(f"/approvals/{t2['approval_id']}").json()
    crit2 = [o["fields"] for o in a2["payload"]["operations"] if o["resource"] == "campaign_criterion" and o["fields"]["type"] == "LOCATION"]
    assert [c.get("zip") for c in crit2] == ["78664"] and t2["fields"]["service_areas_source"] == "task_selection"
    bad = api.post("/tasks", {"task_type": "BUILD_CAMPAIGN", "client_id": out["client_id"], "business_id": out["business_id"],
                              "fields": {"service_areas": ["???"]}})
    assert bad.status_code == 422 and "Could not read" in bad.text
