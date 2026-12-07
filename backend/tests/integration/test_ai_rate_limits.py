"""Provider rate limits: transient 429s are waited out, 'request can never fit' is reported clearly."""
from __future__ import annotations

import json

import pytest

from app.adapters import registry
from app.adapters.ai import AIProvider, RawCompletion
from app.adapters.base import RateLimited
from app.db.session import session_scope
from app.services import ai_service


class _Flaky(AIProvider):
    name, source = "Flaky", "LIVE"

    def __init__(self, fails, details):
        self.fails, self.details, self.calls = fails, details, 0

    def complete(self, purpose, system, user):
        self.calls += 1
        if self.calls <= self.fails:
            raise RateLimited("OpenRouter rate limit reached", adapter="Flaky", details=self.details)
        return RawCompletion(text=json.dumps({"summary": "ok", "highlights": []}), model="m")


def test_ai_service_waits_for_the_rate_limit_window_then_succeeds(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    p = _Flaky(2, {"retry_after": 7, "too_large": False})
    registry.override("ai", p)
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
    assert p.calls == 3 and slept == [7.0, 7.0] and run.validation_ok


def test_a_request_that_can_never_fit_fails_fast_with_a_clear_message(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    p = _Flaky(99, {"too_large": True, "limit": 8000, "requested": 9500})
    registry.override("ai", p)
    with session_scope() as db, pytest.raises(ai_service.AIOutputInvalid) as e:
        ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
    assert p.calls == 1 and not slept and "rate_limited" in str(e.value.details)


def test_a_rate_limit_without_a_window_backs_off_on_a_bounded_schedule(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    p = _Flaky(2, {"too_large": False})  # upstream 429 relayed without retry_after
    registry.override("ai", p)
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
    assert p.calls == 3 and slept == list(ai_service.RATE_BACKOFF) and run.validation_ok


def test_a_persistent_rate_limit_without_a_window_gives_up_after_three_attempts(monkeypatch):
    slept = []
    monkeypatch.setattr(ai_service.time, "sleep", lambda s: slept.append(s))
    p = _Flaky(99, {"too_large": False})
    registry.override("ai", p)
    with session_scope() as db, pytest.raises(ai_service.AIOutputInvalid) as e:
        ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
    assert p.calls == 3 and len(slept) == 2 and "rate_limited" in str(e.value.details)
