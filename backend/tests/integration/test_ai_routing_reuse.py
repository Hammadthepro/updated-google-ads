"""Model routing by difficulty (light model for simple purposes) and answer reuse (never ask the same question twice).
Every provider here is a scripted fake: no network, no real model."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.adapters import registry
from app.adapters.ai import AIProvider, RawCompletion
from app.adapters.ai.prompts import PROMPTS
from app.core import clock, tenancy
from app.db.session import session_scope
from app.models import AIRoleConfig, AIRun, User, Workspace
from app.services import ai_roles, ai_routing, ai_service, research_events, integrations_service as svc
from app.core.util import payload_hash
from tests.conftest import SUPER

LABELS = json.dumps({"labels": [{"keyword": "x", "label": "SERVICE", "service": "s", "reason": ""}]})
SERVICES = json.dumps({"services": [], "service_areas": ["Austin"], "claims": [], "brand_words": []})
EXPLAIN = json.dumps({"summary": "ok", "highlights": []})


class Fake(AIProvider):
    """Answers with the given raw text for every request; records what it was sent."""
    source = "LIVE"

    def __init__(self, model, text):
        self.name, self.model, self.text, self.calls, self.seen = "Fake", model, text, 0, []  # text: one answer, or {purpose: answer}

    def complete(self, purpose, system, user):
        self.calls += 1
        self.seen.append(user)
        return RawCompletion(text=self.text[purpose] if isinstance(self.text, dict) else self.text, model=self.model)


@pytest.fixture(autouse=True)
def _clean():
    yield
    registry.clear_overrides()
    registry.reset()


def _uid() -> str:
    return uuid.uuid4().hex


def _gen(purpose, payload, **kw):
    with session_scope() as db:
        parsed, run = ai_service.generate(db, purpose, payload, **kw)
        return parsed, run.id, run.model


def _runs(purpose, h) -> list[AIRun]:
    with session_scope() as db:
        return list(db.scalars(select(AIRun).where(AIRun.purpose == purpose, AIRun.input_hash == h)))


# ------------------------------------------------------------------------------------------------ routing
def test_the_tier_map_is_one_place_and_matches_the_spec():
    assert ai_routing.LIGHT == {"LABEL_KEYWORDS", "EXPLAIN", "REPORT_SUMMARY", "AUDIT_SUMMARY", "AGENT_INTENT", "FIX_ADS", "EXTRACT_COMPETITOR_ADS"}
    for heavy in ("DRAFT_CAMPAIGN", "DRAFT_CAMPAIGN_SPEC", "DRAFT_AD_GROUP", "DRAFT_AD", "DIAGNOSE", "RESOLVE_HUMAN_PLAN", "EXTRACT_SERVICES"):
        assert ai_routing.tier(heavy) == "main"


def test_a_light_purpose_uses_the_light_model_and_a_heavy_purpose_the_main_model():
    main, light = Fake("main-m", SERVICES), Fake("light-m", EXPLAIN)
    registry.override("ai", main)
    registry.override("ai_light", light)
    _, _, model = _gen("EXPLAIN", {"headline": _uid(), "facts": {}})
    assert model == "light-m" and light.calls == 1 and main.calls == 0
    _, _, model = _gen("EXTRACT_SERVICES", {"pages": [_uid()]})
    assert model == "main-m" and main.calls == 1 and light.calls == 1


def test_without_a_light_model_the_main_model_does_everything():
    main = Fake("main-m", EXPLAIN)
    registry.override("ai", main)  # no ai_light override and no saved light model: nothing to route to
    _, _, model = _gen("EXPLAIN", {"headline": _uid(), "facts": {}})
    assert model == "main-m" and main.calls == 1


def test_a_caller_that_names_its_provider_is_never_rerouted():
    main, light, mine = Fake("main-m", EXPLAIN), Fake("light-m", EXPLAIN), Fake("mine-m", EXPLAIN)
    registry.override("ai", main)
    registry.override("ai_light", light)
    _, _, model = _gen("EXPLAIN", {"headline": _uid(), "facts": {}}, provider=mine)
    assert model == "mine-m" and light.calls == 0 and main.calls == 0


def test_a_failing_light_model_escalates_once_to_the_main_model_and_says_so():
    main, light = Fake("main-m", EXPLAIN), Fake("light-m", "not json at all")
    registry.override("ai", main)
    registry.override("ai_light", light)
    rid = "esc" + uuid.uuid4().hex[:29]
    payload = {"headline": _uid(), "facts": {}}
    with research_events.bind(None, run_id=rid):
        _, _, model = _gen("EXPLAIN", payload)
    assert model == "main-m" and light.calls == 2 and main.calls == 1  # the light model's own two attempts, then the main model once
    with session_scope() as db:
        evs = research_events.list_events(db, run_id=rid)
    esc = [e for e in evs if e["kind"] == "ai_escalated"]
    assert len(esc) == 1 and "light-m" in esc[0]["title"] and "main-m" in esc[0]["title"]
    models = {r.model for r in _runs("EXPLAIN", payload_hash(payload))}
    assert models == {"main-m", "light-m"}  # each run records the model that actually served it


def test_when_both_models_fail_the_error_is_raised_after_one_escalation():
    main, light = Fake("main-m", "nope"), Fake("light-m", "nope")
    registry.override("ai", main)
    registry.override("ai_light", light)
    with pytest.raises(ai_service.AIOutputInvalid):
        _gen("EXPLAIN", {"headline": _uid(), "facts": {}})
    assert main.calls == 2 and light.calls == 2


def test_customer_workspaces_never_use_a_light_model():
    registry.override("ai_light", Fake("light-m", EXPLAIN))
    with session_scope() as db:
        other = Workspace(name="Routing tenant", slug=f"rt-{_uid()[:10]}")
        db.add(other)
        db.flush()
        oid = other.id
        tenancy.platform_workspace_id(db)
    with svc.use_workspace(oid), tenancy.scope(oid):
        assert ai_routing.light_provider("EXPLAIN") is None


def test_the_light_model_is_saved_with_its_meta_serialized_and_clears_the_resolve_cache():
    with session_scope() as db:
        wid = tenancy.platform_workspace_id(db)
        db.query(AIRoleConfig).filter(AIRoleConfig.workspace_id == wid).delete()
    ai_roles.invalidate()
    try:
        with svc.use_workspace(wid):
            meta = {"id": "a/light", "context_window": 8000}

            def save(body):
                with session_scope() as db:  # committed, as the API does: resolve() reads in its own session
                    row = ai_roles.save(db, "main", body, db.query(User).filter(User.email == SUPER).one())
                    return ai_roles.serialize(db, row, "main"), row.light_model_meta

            save({"provider": "openrouter", "model": "a/main", "api_key": "sk-or-abcdefgh12345678", "enabled": True})
            with session_scope() as db:
                db.query(AIRoleConfig).filter(AIRoleConfig.workspace_id == wid).one().models_cache = [meta, {"id": "a/main"}]
            assert ai_roles.resolve("main")["light_model"] == ""  # primes the 15 s cache
            out, saved_meta = save({"light_model": " a/light "})
            assert out["light_model"] == "a/light" and out["model"] == "a/main" and saved_meta == meta
            v = ai_roles.resolve("main")  # not the cached copy
            assert v["light_model"] == "a/light" and v["light_model_meta"] == meta
            assert ai_roles.build_light_provider("main").model == "a/light" and registry.get("ai_light").model == "a/light"
            out, _ = save({"light_model": ""})
            assert out["light_model"] == "" and out["light_model_meta"] == {} and ai_roles.resolve("main")["light_model"] == ""
    finally:
        with session_scope() as db:
            db.query(AIRoleConfig).filter(AIRoleConfig.workspace_id == wid).delete()
        ai_roles.invalidate()


# ------------------------------------------------------------------------------------------------ pruning
def test_empty_values_are_dropped_from_dicts_but_list_items_stay_intact():
    p = {"keep": 0, "flag": False, "a": None, "b": "", "c": [], "d": {}, "n": {"x": None, "y": {"z": []}, "w": 1},
         "rows": [["kw", None, None], {"inner": None}, "", []]}
    assert ai_routing.prune_empty(p) == {"keep": 0, "flag": False, "n": {"w": 1}, "rows": [["kw", None, None], {"inner": None}, "", []]}
    assert p["a"] is None  # the original is untouched


def test_the_sent_payload_is_pruned_but_the_input_hash_is_of_the_original():
    prov = Fake("main-m", LABELS)
    registry.override("ai", prov)
    payload = {"keywords": [["x", None, None]], "services": [], "note": "", "nonce": _uid(), "extra": {"a": None}}
    _gen("LABEL_KEYWORDS", payload)
    assert prov.seen == [{"keywords": [["x", None, None]], "nonce": payload["nonce"]}]
    assert len(_runs("LABEL_KEYWORDS", payload_hash(payload))) == 1


# ------------------------------------------------------------------------------------------------ reuse
def test_an_identical_request_reuses_the_earlier_validated_answer_without_a_provider_call():
    prov = Fake("reuse-m", SERVICES)
    registry.override("ai", prov)
    payload = {"pages": [_uid()]}
    first, rid, _ = _gen("EXTRACT_SERVICES", payload)
    rid2 = "reu" + uuid.uuid4().hex[:29]
    with research_events.bind(None, run_id=rid2):
        again, run2, _ = _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 1 and run2 == rid and again.service_areas == first.service_areas == ["Austin"]
    assert len(_runs("EXTRACT_SERVICES", payload_hash(payload))) == 1  # no new AIRun
    with session_scope() as db:
        ev = [e for e in research_events.list_events(db, run_id=rid2) if e["kind"] == "ai_reused"]
    assert len(ev) == 1 and "no new request" in ev[0]["title"]


def test_a_light_purpose_is_reused_too_and_a_heavy_non_reusable_one_is_not():
    light = Fake("light-m", {"LABEL_KEYWORDS": LABELS, "EXPLAIN": EXPLAIN})
    registry.override("ai", Fake("main-m", EXPLAIN))
    registry.override("ai_light", light)
    payload = {"keywords": [["x", 1, 2]], "nonce": _uid()}
    _gen("LABEL_KEYWORDS", payload)
    _gen("LABEL_KEYWORDS", payload)
    assert light.calls == 1
    explain = {"headline": _uid(), "facts": {}}  # EXPLAIN is a light purpose but its answer is not reusable
    _gen("EXPLAIN", explain)
    _gen("EXPLAIN", explain)
    assert light.calls == 3


def _seed(payload, **over):
    prov = Fake("seed-m", SERVICES)
    registry.override("ai", prov)
    _, rid, _ = _gen("EXTRACT_SERVICES", payload)
    if over:
        with session_scope() as db, tenancy.unscoped():
            for k, v in over.items():
                setattr(db.get(AIRun, rid), k, v)
    return prov


def test_no_reuse_across_workspaces():
    payload = {"pages": [_uid()]}
    with session_scope() as db:
        other = Workspace(name="Reuse tenant", slug=f"ru-{_uid()[:10]}")
        db.add(other)
        db.flush()
        oid = other.id
    prov = _seed(payload, workspace_id=oid)
    _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 2


def test_no_reuse_for_a_different_model():
    payload = {"pages": [_uid()]}
    _seed(payload)
    other = Fake("another-m", SERVICES)
    registry.override("ai", other)
    _gen("EXTRACT_SERVICES", payload)
    assert other.calls == 1


def test_no_reuse_for_a_different_prompt_version(monkeypatch):
    payload = {"pages": [_uid()]}
    prov = _seed(payload)
    monkeypatch.setitem(PROMPTS["EXTRACT_SERVICES"], "version", "99.0")
    _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 2


def test_no_reuse_of_an_answer_older_than_seven_days():
    payload = {"pages": [_uid()]}
    prov = _seed(payload, created_at=clock.real_now() - timedelta(days=7, minutes=1))
    _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 2
    payload2 = {"pages": [_uid()]}
    prov2 = _seed(payload2, created_at=clock.real_now() - timedelta(days=6, hours=23))
    _gen("EXTRACT_SERVICES", payload2)
    assert prov2.calls == 1  # still inside the window


def test_no_reuse_when_the_callers_check_rejects_the_stored_answer():
    payload = {"pages": [_uid()]}
    prov = _seed(payload)
    with pytest.raises(ai_service.AIOutputInvalid):  # the stored answer fails the check, so it is asked again (and this answer fails it too)
        _gen("EXTRACT_SERVICES", payload, check=lambda parsed: ["needs a service"] if not parsed.services else [])
    assert prov.calls == 3  # the seed call + the two attempts of the second request; nothing was reused


def test_a_failed_or_unvalidated_run_is_never_reused():
    payload = {"pages": [_uid()]}
    prov = _seed(payload, validation_ok=False)
    _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 2
    payload2 = {"pages": [_uid()]}
    prov2 = _seed(payload2, parsed_output=None)
    _gen("EXTRACT_SERVICES", payload2)
    assert prov2.calls == 2


def test_reuse_consumes_no_token_cap(monkeypatch):
    prov = Fake("cap-m", SERVICES)
    registry.override("ai", prov)
    payload = {"pages": [_uid()]}
    _gen("EXTRACT_SERVICES", payload)
    from app.services import token_caps
    monkeypatch.setattr(token_caps, "reserve", lambda *a, **k: pytest.fail("a reused answer must not reserve tokens"))
    monkeypatch.setattr(ai_service, "_caps", lambda role: {"max_total_tokens": 1})
    _gen("EXTRACT_SERVICES", payload)
    assert prov.calls == 1


class _RateLimitedLight(Fake):
    def complete(self, purpose, system, user):
        from app.adapters.base import RateLimited
        self.calls += 1
        raise RateLimited("OpenRouter rate limit (rate limited): Provider returned error", adapter="openrouter", details={"too_large": False})


def test_a_rate_limited_light_model_hands_over_at_once_without_waiting(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    main, light = Fake("main-m", EXPLAIN), _RateLimitedLight("light-m", "")
    registry.override("ai", main)
    registry.override("ai_light", light)
    _, _, model = _gen("EXPLAIN", {"headline": _uid(), "facts": {}})
    assert model == "main-m" and light.calls == 1 and main.calls == 1 and not slept
