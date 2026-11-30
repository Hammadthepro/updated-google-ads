"""Reliable drafting (the Napollo `length` failures): structure first, then one small request per ad group; a cut-off ad group is asked
again once in compact form (only that group); validated stages are checkpoints reused when the draft is retried; a draft has a hard
request/token budget; a truncated or invalid answer is never used; models that think by default get an explicit effort and a reasoning
allowance; the real provider and model are recorded."""
from __future__ import annotations

import uuid

import pytest

from app.adapters.ai import RawCompletion
from app.adapters.ai.claude import ClaudeAIProvider
from app.core.config import get_settings
from app.db.session import session_scope
from app.models import AIRun
from app.services import ai_service, drafting
from tests.integration.test_token_budget import Budgeted, _payload


def _run(p, payload, task_id=None):
    with session_scope() as db:
        db.info["commit_draft_stages"] = bool(task_id)  # as the task pipeline does
        draft, run, info = drafting.draft_campaign(db, payload, provider=p, label=ai_service.provider_display(p), task_id=task_id)
        return draft, info


def _groups(p, purpose="DRAFT_AD_GROUP_CONTENT"):
    return [tuple(g["name"] for g in s["user"]["ad_groups"]) for s in p.sent if s["purpose"] == purpose]


def test_default_is_structure_then_one_small_request_per_ad_group():
    p = Budgeted()
    draft, info = _run(p, _payload(4))
    assert [s["purpose"] for s in p.sent] == ["DRAFT_CAMPAIGN_SPEC"] + ["DRAFT_AD_GROUP_CONTENT"] * 4
    assert all(len(b) == 1 for b in _groups(p)) and len(draft.ad_groups) == 4
    content_caps = {s["max_tokens"] for s in p.sent if s["purpose"] == "DRAFT_AD_GROUP_CONTENT"}
    assert content_caps == {drafting.GROUP_ANSWER_TOKENS}  # bounded to what one ad group's schema needs
    assert info["mode"] == "staged" and info["requests"] == 5 and info["reused_checkpoints"] == 0


def test_a_cut_off_ad_group_is_retried_alone_in_compact_form():
    p = Budgeted()
    cut = {"n": 0}

    def cut_group_2_once(u, n):
        if u["ad_groups"][0]["name"].endswith("1") and "output_limits" not in u and cut["n"] == 0:
            cut["n"] += 1
            return RawCompletion(text='{"ad_groups": [{"name": "x", "keywo', model="m", tokens_out=2000, finish_reason="length")
        return None
    p.hooks["DRAFT_AD_GROUP_CONTENT"] = cut_group_2_once
    draft, _ = _run(p, _payload(3))
    sent = _groups(p)
    assert len(draft.ad_groups) == 3 and cut["n"] == 1
    target = [s for s in p.sent if s["purpose"] == "DRAFT_AD_GROUP_CONTENT" and s["user"]["ad_groups"][0]["name"].endswith("1")]
    assert len(target) == 2 and target[1]["user"]["output_limits"]["max_keywords"] == 20  # compact retry of that group only
    assert len(sent) == 4 and "DRAFT_CAMPAIGN_SPEC" == p.sent[0]["purpose"] and [s["purpose"] for s in p.sent].count("DRAFT_CAMPAIGN_SPEC") == 1


def test_a_group_that_never_fits_fails_with_an_exact_diagnosis_and_a_retry_reuses_the_finished_stages():
    task = uuid.uuid4().hex
    p = Budgeted()
    p.hooks["DRAFT_AD_GROUP_CONTENT"] = lambda u, n: (RawCompletion(text="{", model="claude-opus-5-5", tokens_out=8000, finish_reason="length",
                                                                    status="max_tokens=8000; ~0 answer tokens of 8000 output tokens; reasoning used the rest")
                                                      if u["ad_groups"][0]["name"].endswith("2") else None)
    with pytest.raises(ai_service.AIOutputInvalid) as e:
        _run(p, _payload(3), task_id=task)
    msg = e.value.message
    assert "ad group 3" in msg and "compact retry" in msg and "claude-opus-5-5" in msg and "reasoning used the rest" in msg
    assert "reused when the draft is retried" in msg
    with session_scope() as db:
        runs = db.query(AIRun).filter(AIRun.task_id == task).all()
        assert all(r.parsed_output is None for r in runs if r.finish_reason == "length")  # a cut-off answer is never kept as valid
    # retry: the plan and the finished groups are reused; only the failed group is asked again
    p2 = Budgeted()
    draft, info = _run(p2, _payload(3), task_id=task)
    assert [s["purpose"] for s in p2.sent] == ["DRAFT_AD_GROUP_CONTENT"] and _groups(p2)[0][0].endswith("2")
    assert info["reused_checkpoints"] == 3 and len(draft.ad_groups) == 3


def test_the_draft_budget_stops_runaway_requests(monkeypatch):
    monkeypatch.setattr(get_settings(), "AI_DRAFT_MAX_REQUESTS", 2)
    p = Budgeted()
    with pytest.raises(ai_service.AIOutputInvalid) as e:
        _run(p, _payload(4))
    assert e.value.details["error_kind"] == "draft_budget_exceeded" and len(p.sent) == 2


# ------------------------------------------------------------------ the Anthropic adapter
class _Resp:
    def __init__(self, text, stop, out, thinking=False):
        blocks = ([type("b", (), {"type": "thinking", "thinking": ""})()] if thinking else []) + [type("b", (), {"type": "text", "text": text})()]
        self.content, self.stop_reason, self.model = blocks, stop, "claude-opus-5-5"
        self.usage = type("u", (), {"input_tokens": 100, "output_tokens": out})()


class _Client:
    def __init__(self, resp):
        self.calls, self.resp = [], resp
        create = lambda **kw: (self.calls.append(kw), self.resp)[1]  # noqa: E731
        self.messages = type("m", (), {"create": staticmethod(create)})()
        self.beta = type("b", (), {"messages": type("m", (), {"create": staticmethod(create)})()})()


def test_models_that_think_by_default_get_an_effort_and_a_reasoning_allowance():
    c = _Client(_Resp('{"a": 1}', "end_turn", 300))
    ClaudeAIProvider("k", "claude-opus-5-5", client=c).complete("EXPLAIN", "s", {}, max_tokens=2000)
    kw = c.calls[0]
    assert kw["output_config"] == {"effort": get_settings().AI_ANTHROPIC_EFFORT}
    assert kw["max_tokens"] == 2000 + get_settings().AI_REASONING_HEADROOM_TOKENS and kw["fallbacks"] == "default"
    c2 = _Client(_Resp('{"a": 1}', "end_turn", 300))
    ClaudeAIProvider("k", "claude-opus-4-8", client=c2).complete("EXPLAIN", "s", {}, max_tokens=2000)
    assert "output_config" not in c2.calls[0] and c2.calls[0]["max_tokens"] == 2000  # thinking is off by default there


def test_a_cut_off_answer_says_where_the_budget_went():
    c = _Client(_Resp('{"ad_gr', "max_tokens", 8000, thinking=True))
    r = ClaudeAIProvider("k", "claude-opus-5-5", client=c).complete("EXPLAIN", "s", {}, max_tokens=2000)
    assert r.finish_reason == "length" and "reasoning used the rest" in r.status and "max_tokens=8000" in r.status


def test_the_real_provider_is_recorded_not_a_competition_side():
    p = Budgeted()
    _run(p, _payload(2), task_id=(task := uuid.uuid4().hex))
    with session_scope() as db:
        provs = {r.provider for r in db.query(AIRun).filter(AIRun.task_id == task)}
    assert provs == {"MockAIProvider"} and not any(x.startswith(("internal", "claude:")) for x in provs)
    assert ai_service.provider_display(ClaudeAIProvider("k", "claude-opus-5-5", client=_Client(None))) == "Anthropic"
