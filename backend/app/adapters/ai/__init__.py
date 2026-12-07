"""AIProvider interface.

Providers only return raw text. Parsing, schema validation, retries and AIRun recording happen in
services/ai_service.py.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass


def serialize(user: dict) -> str:
    """The user message exactly as sent: compact JSON (no indentation or spaces after separators)."""
    return json.dumps(user, default=str, separators=(",", ":"), ensure_ascii=False)


@dataclass
class RawCompletion:
    text: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    finish_reason: str = ""      # "stop", or "length" when the output hit max_tokens (then the JSON is cut off)
    status: str = "ok"           # provider status for the record
    cost_usd: float | None = None  # only when the provider itself reports the charge (e.g. OpenRouter); never estimated here


class AIProvider(ABC):
    name = "ai"
    source = "LIVE"
    tpm_limit: int | None = None          # tokens per minute for a request, when the provider has such a limit and it is known
    supports_max_tokens = False           # complete() accepts max_tokens

    @abstractmethod
    def complete(self, purpose: str, system: str, user: dict) -> RawCompletion: ...

    def rate_wait(self, needed_tokens: int) -> tuple[float, str]:
        """Seconds to wait before a request of `needed_tokens` prompt tokens fits the provider's current window (0 = send now),
        computed only from the provider's own rate-limit metadata. Providers without such metadata never wait."""
        return 0.0, ""


def _duration(v) -> float:
    """Rate-limit reset durations: "9.42s", "1m3.2s", "250ms"."""
    import re as _re
    if v in (None, ""):
        return 0.0
    m = _re.fullmatch(r"(?:(\d+)m(?!s))?(?:([\d.]+)s)?(?:([\d.]+)ms)?", str(v).strip())
    if not m:
        try:
            return float(v)
        except ValueError:
            return 0.0
    return float(m.group(1) or 0) * 60 + float(m.group(2) or 0) + float(m.group(3) or 0) / 1000
