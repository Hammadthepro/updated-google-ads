"""Google Ads request construction against the REAL google-ads v26 protobuf schema (dental campaign regression):
`ParseError: Failed to parse ad_schedule_targets field: repeated field ad_schedule_targets must be in [] which is {} at Asset.call_asset`.
The planner put the business-hours dict (or {}) into Asset.call_asset.ad_schedule_targets, a repeated AdScheduleInfo field."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.ads.googleads.v26.resources.types import asset as asset_t
from google.ads.googleads.v26.services.types import google_ads_service as gas
from google.protobuf.json_format import ParseDict, ParseError
from sqlalchemy import select

from app.adapters.base import InvalidInput
from app.adapters.google_ads.real import RealGoogleAdsAdapter
from app.models import Business, Task
from app.services import planner

ASSET = asset_t.Asset.pb()
HOURS = {"mon-fri": "08:00-17:30", "sat": "9am-1pm", "sun": "closed"}


def _adapter():
    a = RealGoogleAdsAdapter.__new__(RealGoogleAdsAdapter)
    a._factory = True
    a.client = lambda login=None: SimpleNamespace(get_type=lambda name: gas.MutateOperation.pb()())
    return a


def test_the_reported_parse_error_is_real_and_conform_prevents_it():
    bad = {"type": "CALL", "call_asset": {"country_code": "US", "phone_number": "(555) 201-0000", "ad_schedule_targets": {}}}
    with pytest.raises(ParseError, match="repeated field ad_schedule_targets"):
        ParseDict(bad, ASSET())  # exactly the live failure
    msg = ASSET()
    ParseDict(RealGoogleAdsAdapter.conform(bad, ASSET.DESCRIPTOR), msg)
    assert list(msg.call_asset.ad_schedule_targets) == []  # absent = empty, the API's meaning
    with pytest.raises(InvalidInput, match="call_asset.ad_schedule_targets is a repeated field"):
        RealGoogleAdsAdapter.conform({**bad, "call_asset": {**bad["call_asset"], "ad_schedule_targets": HOURS}}, ASSET.DESCRIPTOR)


@pytest.mark.parametrize("hours,expected", [({}, 0), (HOURS, 6)])
def test_campaign_payload_serializes_with_and_without_a_schedule(db, hours, expected):
    biz = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    old = biz.business_hours
    biz.business_hours = hours
    t = Task(client_id=biz.client_id, business_id=biz.id, task_type="BUILD_CAMPAIGN", status="RUNNING", fields={"monthly_budget": 1500})
    db.add(t)
    db.flush()
    draft = {"campaign_name": "Dental — Implants", "bidding_strategy": "MAXIMIZE_CLICKS", "use_call_asset": True, "campaign_negatives": ["jobs"],
             "sitelinks": [{"text": "Contact", "url": "https://x.example/contact"}], "callouts": ["Same-day visits"],
             "ad_groups": [{"name": "Implants", "service": "Drain Cleaning", "landing_page": "https://x.example/implants",
                            "keywords": [{"text": "dental implants", "match_type": "EXACT"}, {"text": "dental implants", "match_type": "PHRASE"}],
                            "negatives": ["free"], "ads": [{"headlines": ["Dental Implants", "Book A Consult", "Local Dentist"],
                                                            "descriptions": ["Implants placed by our team.", "Call or book online today."],
                                                            "path1": "implants", "path2": "cost"}]}]}
    p = planner.build_campaign_payload(db, t, biz, None, draft)
    call = next(o for o in p["operations"] if o["resource"] == "asset" and (o["fields"] or {}).get("type") == "CALL")
    assert (call["fields"]["call_asset"].get("ad_schedule_targets") is None) == (expected == 0)
    protos = _adapter().build_operations("1110000001", p["operations"])  # every operation through the real v26 schema
    asset_ops = [x.asset_operation.create for x in protos if x.WhichOneof("operation") == "asset_operation"]
    call_pb = next(a for a in asset_ops if a.call_asset.phone_number)
    assert len(call_pb.call_asset.ad_schedule_targets) == expected
    if expected:
        first = call_pb.call_asset.ad_schedule_targets[0]
        assert first.start_hour == 8 and first.end_hour == 17 and first.end_minute == 4  # 4 = THIRTY
    sched = [x for x in protos if x.WhichOneof("operation") == "campaign_criterion_operation" and x.campaign_criterion_operation.create.ad_schedule.day_of_week]
    assert len(sched) == expected  # the same parsed hours drive the campaign schedule and the call asset
    biz.business_hours = old
    db.rollback()


# ------------------------------------------------------------------ shared negative-keyword list (5 validate-only errors, Kainer Vet)
from app.adapters import registry  # noqa: E402
from app.services import validation  # noqa: E402

DRAFT = {"campaign_name": "Vet — Wellness", "bidding_strategy": "MAXIMIZE_CLICKS", "use_call_asset": False, "campaign_negatives": [],
         "ad_groups": [{"name": "Wellness Exams", "service": "Drain Cleaning", "landing_page": "https://x.example/wellness",
                        "keywords": [{"text": "vet wellness exam", "match_type": "PHRASE"}], "negatives": [],
                        "ads": [{"headlines": ["Wellness Exams", "Book A Vet Visit", "Local Vet Hospital"],
                                 "descriptions": ["Exams for dogs and cats.", "Book your visit online today."], "path1": "wellness", "path2": ""}]}]}


def _payload(db, monkeypatch, sets=(), claims=None):
    biz = db.scalar(select(Business).where(Business.name == "Northside Plumbing"))
    if claims is not None:
        monkeypatch.setattr(biz, "verified_claims", claims)
    acct = SimpleNamespace(customer_id="4872741745", id="acct")
    ads = registry.get("google_ads")
    real_list = ads.list_resources
    monkeypatch.setattr(ads, "list_resources", lambda cid, rtype, *a, **k: list(sets) if rtype == "shared_set" else real_list(cid, rtype, *a, **k))
    t = Task(client_id=biz.client_id, business_id=biz.id, task_type="BUILD_CAMPAIGN", status="RUNNING", fields={"monthly_budget": 1500})
    db.add(t)
    db.flush()
    return planner.build_campaign_payload(db, t, biz, acct, DRAFT)


def _protos(p):
    return _adapter().build_operations("4872741745", p["operations"])


def test_shared_negative_list_has_its_type_and_every_reference_resolves(db, monkeypatch):
    p = _payload(db, monkeypatch, claims=[])
    assert validation.batch_integrity(p["operations"]) == []
    protos = _protos(p)
    kinds = [x.WhichOneof("operation") for x in protos]
    i_set = kinds.index("shared_set_operation")
    ss = protos[i_set].shared_set_operation.create
    assert ss.type_ == 2 and ss.name == "GAA account negatives"  # 2 = NEGATIVE_KEYWORDS (was missing: "required field was not present")
    crit = [x.shared_criterion_operation.create for x in protos if x.WhichOneof("operation") == "shared_criterion_operation"]
    assert sorted(c.keyword.text for c in crit) == ["diy", "free", "jobs"]  # the approved pattern negatives are kept
    assert all(c.shared_set == ss.resource_name for c in crit)  # "Resource was not found" was the missing set, not a wrong reference
    att = [x.campaign_shared_set_operation.create for x in protos if x.WhichOneof("operation") == "campaign_shared_set_operation"]
    camp = next(x.campaign_operation.create for x in protos if x.WhichOneof("operation") == "campaign_operation")
    assert len(att) == 1 and att[0].shared_set == ss.resource_name and att[0].campaign == camp.resource_name
    assert ss.resource_name.startswith("customers/4872741745/sharedSets/-")  # a temporary id in the same customer
    assert all(kinds.index("shared_set_operation") < i for i, k in enumerate(kinds) if k in ("shared_criterion_operation", "campaign_shared_set_operation"))
    ag = next(x.ad_group_operation.create for x in protos if x.WhichOneof("operation") == "ad_group_operation")
    assert ag.type_ == 2  # SEARCH_STANDARD now reaches Google too
    db.rollback()


def test_an_existing_campaign_list_is_reused_and_an_account_level_list_is_never_attached(db, monkeypatch):
    p = _payload(db, monkeypatch, sets=[{"resource_name": "customers/4872741745/sharedSets/777", "name": "GAA account negatives",
                                          "type": "NEGATIVE_KEYWORDS", "status": "ENABLED"}], claims=[])
    assert not [o for o in p["operations"] if o["resource"] in ("shared_set", "shared_criterion")]
    att = [o for o in p["operations"] if o["resource"] == "campaign_shared_set"]
    assert att[0]["fields"]["shared_set"] == "customers/4872741745/sharedSets/777"
    db.rollback()
    p2 = _payload(db, monkeypatch, sets=[{"resource_name": "customers/4872741745/sharedSets/9", "name": "GAA account negatives",
                                           "type": "ACCOUNT_LEVEL_NEGATIVE_KEYWORDS", "status": "ENABLED"}], claims=[])
    new = next(o for o in p2["operations"] if o["resource"] == "shared_set")
    assert new["fields"] == {"name": "GAA account negatives (campaigns)", "type": "NEGATIVE_KEYWORDS"}
    assert all(o["fields"]["shared_set"] != "customers/4872741745/sharedSets/9" for o in p2["operations"] if o["resource"] == "campaign_shared_set")
    _protos(p2)
    db.rollback()


def test_free_is_not_blocked_when_the_business_offers_something_free(db, monkeypatch):
    p = _payload(db, monkeypatch, claims=["Free first wellness exam"])
    texts = [o["fields"]["keyword"]["text"] for o in p["operations"] if o["resource"] == "shared_criterion"]
    assert texts == ["jobs", "diy"]
    db.rollback()


def test_batch_integrity_catches_missing_types_and_forward_references():
    ops = [{"resource": "shared_criterion", "op": "create", "fields": {"shared_set": "temp:-5", "keyword": {"text": "jobs"}}},
           {"resource": "shared_set", "op": "create", "temp_id": "-5", "fields": {"name": "x"}}]
    codes = [e["code"] for e in validation.batch_integrity(ops)]
    assert codes == ["BATCH_REFERENCE", "REQUIRED_FIELD"]
