"""The real adapter's listings, fed with Google's own row objects (the test double returns ideal dicts, which hid these bugs).

Found reconciling a live 1,284-item build: rows came back with `type_` (the protobuf field name) where every consumer reads `type`,
budgets as text, and four resource types had no query at all, so only 62 of 1,284 created items could be matched."""
from __future__ import annotations

import re
from types import SimpleNamespace

from google.ads.googleads.v26.services.types.google_ads_service import GoogleAdsRow

from app.adapters import registry
from app.adapters.google_ads.real import RealGoogleAdsAdapter
from app.services import execution

CID = "4929726198"
ENUMS = {"KEYWORD": 2, "LOCATION": 7, "LANGUAGE": 20, "EXACT": 2, "PHRASE": 3, "CALL": 16, "CALLOUT": 9, "SITELINK": 11,
         "NEGATIVE_KEYWORDS": 2}  # values from google.ads.googleads.v26.enums
FIELD_TYPES = {"CALL": 16, "CALLOUT": 11, "SITELINK": 13}


def _row(rt: str, rn: str, f: dict, names: dict):
    """One GoogleAdsRow as Google returns it for a created item (resource names in place of temp ids)."""
    row = GoogleAdsRow.pb(GoogleAdsRow())
    m = getattr(row, rt)
    m.resource_name = rn
    ref = lambda v: names.get(v[5:], v) if isinstance(v, str) and v.startswith("temp:") else v  # noqa: E731
    if "name" in f:
        m.name = f["name"]
    if rt == "campaign_budget":
        m.amount_micros = f["amount_micros"]
    if f.get("status") == "PAUSED":
        m.status = 3  # PAUSED has the same value in the campaign, ad group, ad and criterion status enums
    if rt == "shared_set":
        m.type_ = ENUMS[f["type"]]
    for parent in ("campaign_budget", "campaign", "ad_group", "shared_set", "asset"):
        if parent in f and parent != rt:
            setattr(m, parent, ref(f[parent]))
    if rt in ("ad_group_criterion", "campaign_criterion", "shared_criterion"):
        m.type_ = ENUMS[f["type"]]
        if f.get("keyword"):
            m.keyword.text, m.keyword.match_type = f["keyword"]["text"], ENUMS[f["keyword"]["match_type"]]
        if rt != "shared_criterion" and f.get("negative"):
            m.negative = True
        if f.get("location"):
            m.location.geo_target_constant = f["location"]["geo_target_constant"]
    if rt == "ad_group_ad":
        for h in f["ad"]["responsive_search_ad"]["headlines"]:
            m.ad.responsive_search_ad.headlines.add().text = h
    if rt == "asset":
        m.type_ = ENUMS[f["type"]]
        if f.get("call_asset"):
            m.call_asset.phone_number, m.call_asset.country_code = f["call_asset"]["phone_number"], f["call_asset"]["country_code"]
        if f.get("callout_asset"):
            m.callout_asset.callout_text = f["callout_asset"]["callout_text"]
        if f.get("sitelink_asset"):
            m.sitelink_asset.link_text = f["sitelink_asset"]["link_text"]
    if rt == "campaign_asset":
        m.field_type = FIELD_TYPES[f["field_type"]]
    return row


BUILD = [
    {"op": "create", "resource": "campaign_budget", "temp_id": "-1", "fields": {"name": "P budget", "amount_micros": 49000000,
                                                                               "explicitly_shared": False}},
    {"op": "create", "resource": "campaign", "temp_id": "-2", "fields": {"name": "P - Search", "campaign_budget": "temp:-1", "status": "PAUSED"}},
    {"op": "create", "resource": "campaign_criterion", "fields": {"type": "LOCATION", "campaign": "temp:-2", "place": "Scottsdale, AZ",
                                                                 "location": {"geo_target_constant": "geoTargetConstants/1013482"}}},
    {"op": "create", "resource": "campaign_criterion", "fields": {"type": "LANGUAGE", "campaign": "temp:-2",
                                                                 "language": {"language_constant": "languageConstants/1000"}}},
    {"op": "create", "resource": "campaign_criterion", "fields": {"type": "KEYWORD", "campaign": "temp:-2", "negative": True,
                                                                 "keyword": {"text": "jobs near me", "match_type": "EXACT"}}},
    {"op": "create", "resource": "shared_set", "temp_id": "-3", "fields": {"name": "GAA account negatives", "type": "NEGATIVE_KEYWORDS"}},
    {"op": "create", "resource": "shared_criterion", "fields": {"type": "KEYWORD", "shared_set": "temp:-3",
                                                               "keyword": {"text": "jobs", "match_type": "PHRASE"}}},
    {"op": "create", "resource": "campaign_shared_set", "fields": {"campaign": "temp:-2", "shared_set": "temp:-3"}},
    {"op": "create", "resource": "ad_group", "temp_id": "-4", "fields": {"name": "Drain Cleaning", "campaign": "temp:-2", "status": "PAUSED"}},
    {"op": "create", "resource": "ad_group_criterion", "fields": {"type": "KEYWORD", "ad_group": "temp:-4", "status": "PAUSED",
                                                                 "keyword": {"text": "Drain Cleaning Phoenix", "match_type": "EXACT"}}},
    {"op": "create", "resource": "ad_group_criterion", "fields": {"type": "KEYWORD", "ad_group": "temp:-4", "negative": True,
                                                                 "keyword": {"text": "diy", "match_type": "EXACT"}}},
    {"op": "create", "resource": "ad_group_ad", "fields": {"ad_group": "temp:-4", "status": "PAUSED", "ad": {"responsive_search_ad": {"headlines": ["Fast Drain Help"]}}}},
    {"op": "create", "resource": "asset", "temp_id": "-5", "fields": {"type": "CALL", "call_asset": {"country_code": "US", "phone_number": "(602) 344-9027"}}},
    {"op": "create", "resource": "campaign_asset", "fields": {"campaign": "temp:-2", "asset": "temp:-5", "field_type": "CALL"}},
    {"op": "create", "resource": "asset", "temp_id": "-6", "fields": {"type": "SITELINK", "final_urls": ["https://x.example/s"],
                                                                     "sitelink_asset": {"link_text": "Septic Services"}}},
    {"op": "create", "resource": "campaign_asset", "fields": {"campaign": "temp:-2", "asset": "temp:-6", "field_type": "SITELINK"}},
]
COLL = {"campaign_budget": "campaignBudgets", "campaign": "campaigns", "campaign_criterion": "campaignCriteria", "shared_set": "sharedSets",
        "shared_criterion": "sharedCriteria", "campaign_shared_set": "campaignSharedSets", "ad_group": "adGroups",
        "ad_group_criterion": "adGroupCriteria", "ad_group_ad": "adGroupAds", "asset": "assets", "campaign_asset": "campaignAssets"}


def _only_selected(row, query: str):
    """Google returns only the fields a query SELECTs; copy just those (a budget listed without its name can't be matched)."""
    out = type(row)()
    for path in re.search(r"SELECT (.+?) FROM", query).group(1).replace(" ", "").split(","):
        src, dst, parts = row, out, path.split(".")
        for i, part in enumerate(parts):
            name = part if part in src.DESCRIPTOR.fields_by_name else part + "_"  # GAQL `type` is protobuf `type_`
            field = src.DESCRIPTOR.fields_by_name[name]
            if i < len(parts) - 1:
                if not src.HasField(name):  # e.g. a language criterion has no location: Google leaves it out entirely
                    break
                src, dst = getattr(src, name), getattr(dst, name)
            elif field.is_repeated:
                getattr(dst, name).extend(getattr(src, name))
            elif field.message_type is not None:
                if src.HasField(name):
                    getattr(dst, name).CopyFrom(getattr(src, name))
            else:
                setattr(dst, name, getattr(src, name))
    return out


def _account_with(build):
    """A real adapter whose searches return the build's items as Google's rows, plus one unrelated item per type."""
    names: dict[str, str] = {}
    rows: dict[str, list] = {}
    for i, o in enumerate(build):
        rn = f"customers/{CID}/{COLL[o['resource']]}/{1000 + i}"
        if o.get("temp_id"):
            names[o["temp_id"]] = rn
        rows.setdefault(o["resource"], []).append(_row(o["resource"], rn, o["fields"], names))
    for c in rows.get("campaign", []):  # Google renames a budget used by one campaign (not shared) to that campaign's name
        for b in rows.get("campaign_budget", []):
            if b.campaign_budget.resource_name == c.campaign.campaign_budget and not b.campaign_budget.explicitly_shared:
                b.campaign_budget.name = c.campaign.name
    ads = object.__new__(RealGoogleAdsAdapter)
    queried: list[str] = []

    def search(customer_id, query, *a, **kw):
        rt = re.search(r"FROM (\w+)", query).group(1)
        queried.append(rt)
        return [_only_selected(r, query) for r in rows.get(rt, [])]
    ads._search = search
    return ads, queried


def test_listings_use_the_field_names_and_types_the_app_reads():
    ads, _ = _account_with(BUILD)
    crit = ads.list_resources(CID, "ad_group_criterion")[0]
    assert crit["type"] == "KEYWORD" and "type_" not in crit  # every consumer (sync, planner, reconcile) reads "type"
    assert ads.list_resources(CID, "shared_set")[0]["type"] == "NEGATIVE_KEYWORDS"  # the planner reuses the list by type
    assert ads.list_resources(CID, "campaign_budget")[0]["amount_micros"] == 49000000  # a number, as in the plan


def test_every_item_of_a_build_is_found_in_the_account_by_reconciliation(db, monkeypatch):
    ads, queried = _account_with(BUILD)
    monkeypatch.setattr(registry, "get", lambda name: ads)
    op = SimpleNamespace(request_payload={"customer_id": CID, "operations": BUILD}, client_id=None, id="op1", integration_mode="REAL",
                         state="UNKNOWN", error="", reconciled_at=None, external_resource_names=[], external_response={})
    execution.reconcile(db, op)
    assert op.state == "SUCCEEDED", op.error
    assert len(op.external_resource_names) == len(BUILD)
    assert {"shared_criterion", "campaign_shared_set", "asset", "campaign_asset"} <= set(queried)  # all have a query now
    queried.clear()
    ok, diffs = execution.verify_read_back(op)  # what the app does next with a reconciled publish
    assert ok, diffs
    assert len(queried) == len(set(queried))  # one search per resource type
