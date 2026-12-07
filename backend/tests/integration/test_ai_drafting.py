"""AI drafting: primary/fallback behaviour, output parsing and schema rules, and how provider errors are classified and reported.
Each test drives the real consolidation / ai_service code with a scripted provider; nothing here talks to a network."""
from __future__ import annotations

import json

import pytest

from app.adapters import registry
from app.adapters.ai import AIProvider, RawCompletion
from app.adapters.base import InvalidResponse, RateLimited, ServiceUnavailable
from app.db.session import session_scope
from app.models import AIRun
from app.services import ai_service, consolidation, planner
from tests.fakes.ai import MockAIProvider
from tests.integration.test_consolidation import CLAIMS, TABLE, _payload


def _compete():
    with session_scope() as db:
        return consolidation.run(db, scope="CAMPAIGN", payload=_payload(), table=TABLE, verified_claims=CLAIMS, conversion_bidding=None, task_id=None)


class Down(AIProvider):
    """Fails every drafting call with a given adapter error."""
    source = "LIVE"

    def __init__(self, name, exc):
        self.name, self.exc, self.calls = name, exc, 0

    def complete(self, *a, **k):
        self.calls += 1
        raise self.exc


class Scripted(AIProvider):
    """Returns the given raw texts in order (then repeats the last one), recording what it was asked."""
    name, source = "Scripted", "LIVE"

    def __init__(self, *texts):
        self.texts, self.seen = list(texts), []

    def complete(self, purpose, system, user):
        self.seen.append(user)
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        if isinstance(text, Exception):
            raise text
        return RawCompletion(text=text, model="scripted-1")


def _valid_draft() -> dict:
    return MockAIProvider()._h_draft_campaign(_payload())


# ------------------------------------------------------------------ primary / fallback
def test_the_main_ai_drafts_once_and_nothing_reviews_it():
    res = _compete()
    assert res["draft"]["ad_groups"] and list(res["record"]["providers"]) == ["internal"] and "challenges" not in res["record"]


def test_a_main_ai_failure_names_the_provider_reason_and_creates_nothing(monkeypatch):
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: None)
    registry.override("ai", Down("OpenRouterProvider", ServiceUnavailable("OpenRouter API unreachable", adapter="openrouter")))
    with pytest.raises(ai_service.AIOutputInvalid) as e:
        _compete()
    msg = e.value.message
    assert msg.startswith("The Main AI did not produce a valid draft; nothing was created.")
    assert "OpenRouter API unreachable" in msg and set(e.value.details["providers"]) == {"main"}


# ------------------------------------------------------------------ output parsing and schema rules
def test_invalid_json_is_rejected_then_re_asked_with_the_error():
    p = Scripted('{"campaign_name": "x", "ad_groups": [ {"name": ', json.dumps(_valid_draft()))
    registry.override("ai", p)
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "DRAFT_CAMPAIGN", _payload())
        assert run.attempt == 2 and run.validation_ok and parsed.ad_groups
        first = db.query(AIRun).filter(AIRun.input_hash == run.input_hash, AIRun.attempt == 1).order_by(AIRun.created_at.desc()).first()
        assert first.validation_ok is False and first.error_kind == "malformed_json" and "Invalid AI output" in first.error
    assert "previous_attempt_error" in p.seen[1] and "previous_attempt_error" not in p.seen[0]


def test_markdown_wrapped_json_is_accepted():
    registry.override("ai", Scripted("```json\n" + json.dumps(_valid_draft()) + "\n```"))
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "DRAFT_CAMPAIGN", _payload())
    assert run.attempt == 1 and parsed.campaign_name


def test_missing_required_fields_fail_validation_and_nothing_is_returned():
    d = _valid_draft()
    d.pop("ad_groups")
    registry.override("ai", Scripted(json.dumps(d)))
    with session_scope() as db, pytest.raises(ai_service.AIOutputInvalid) as e:
        ai_service.generate(db, "DRAFT_CAMPAIGN", _payload())
    assert "failed schema validation after 2 attempts" in e.value.message and "ad_groups" in e.value.details["last_error"]


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(bidding_strategy="TARGET_IMPRESSION_SHARE"),          # not an allowed strategy
    lambda d: d.update(ad_groups=[]),                                         # a campaign needs at least one ad group
    lambda d: d["ad_groups"][0]["keywords"].append({"text": "x", "match_type": "BROADISH"}),  # unknown match type
    lambda d: d["budget_allocation"].append({"ad_group": "x", "percent": 140}),               # share over 100%
])
def test_invalid_campaign_data_is_rejected(mutate):
    d = _valid_draft()
    mutate(d)
    registry.override("ai", Scripted(json.dumps(d)))
    with session_scope() as db, pytest.raises(ai_service.AIOutputInvalid):
        ai_service.generate(db, "DRAFT_CAMPAIGN", _payload())


# ------------------------------------------------------------------ retries and waits
def test_a_cut_off_json_answer_is_re_asked_with_a_compact_instruction():
    p = Scripted(InvalidResponse("m did not return valid JSON (json_validate_failed)", adapter="openrouter"), json.dumps(_valid_draft()))
    registry.override("ai", p)
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "DRAFT_CAMPAIGN", _payload())
    assert run.attempt == 2 and parsed.ad_groups
    assert "compact JSON" in p.seen[1]["previous_attempt_error"]


def test_rate_limit_wait_follows_the_providers_requested_window_up_to_the_cap(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    p = Scripted(RateLimited("OpenRouter rate limit reached", adapter="openrouter", details={"retry_after": 52.7, "too_large": False}),
                 RateLimited("OpenRouter rate limit reached", adapter="openrouter", details={"retry_after": 500, "too_large": False}),
                 json.dumps({"summary": "ok", "highlights": []}))
    registry.override("ai", p)
    with session_scope() as db:
        ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
    assert slept == [52.7, ai_service.RATE_WAIT_MAX]


# ------------------------------------------------------------------ the draft request itself
def test_compact_keyword_input_never_invents_volumes_and_is_bounded():
    rows = [{"keyword": f"drain cleaning {i}", "label": "SERVICE", "service": "Drain Cleaning", "selected": True,
             "avg_monthly_searches": (100 - i) if i % 2 else None} for i in range(60)]
    rows += [{"keyword": f"junk {i}", "label": "IRRELEVANT", "selected": False} for i in range(80)]
    rows += [{"keyword": "unselected", "label": "SERVICE", "service": "Drain Cleaning", "selected": False, "avg_monthly_searches": 5000}]
    out = planner.compact_keywords(rows)
    pairs = out["keywords_by_service"]["Drain Cleaning"]
    assert len(pairs) == planner.PER_SERVICE and "unselected" not in [k for k, _, _ in pairs]
    assert pairs[0] == ["drain cleaning 1", 99, None]  # strongest known volume first; no CPC was reported, so none is given
    assert all(v is None for k, v, _ in pairs if int(k.rsplit(" ", 1)[1]) % 2 == 0)  # unknown stays unknown (null), never 0
    assert len(out["irrelevant_terms"]) == planner.MAX_IRRELEVANT
    assert len({k for k, _, _ in pairs}) == len(pairs)  # each keyword once
    assert len(json.dumps(out)) < len(json.dumps(rows)) / 3
