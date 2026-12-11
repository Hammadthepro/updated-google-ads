"""The AI provider adapter: OpenRouter, the only provider the Main AI supports.

OpenRouter speaks the OpenAI-style Chat Completions API and fronts many models; which model answers is chosen per workspace. The spec
holds the endpoint, authentication, discovery support and API-level features as OpenRouter documents them, and OpenRouterProvider
implements the real API. It returns raw text plus usage; ai_service parses and validates. Model capabilities are reported only when
OpenRouter's own model metadata states them ("unknown" otherwise): nothing here claims tools, vision, structured output or reasoning
support on a guess. Keys are only ever sent to OpenRouter, in a header, never in a URL or a log line.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

from app.adapters.ai import AIProvider, RawCompletion, serialize
from app.adapters.base import (AdapterError, AdapterTimeout, AuthError, ContextLengthExceeded, InvalidInput, InvalidResponse, NotFoundError,
                               PermissionDenied, QuotaExceeded, RateLimited, ServiceUnavailable, Unsupported)
from app.core.config import get_settings

PROVIDER = "openrouter"


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    base_url: str
    docs: str
    key_hint: str                       # what a key looks like (format hint only)
    discovery: bool                     # the provider has a model-listing endpoint
    api_features: tuple[str, ...]       # provider-level API features as documented (not a per-model guarantee)
    console: str = ""                   # where keys are created


SPECS: dict[str, ProviderSpec] = {PROVIDER: ProviderSpec(
    PROVIDER, "OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/docs/api-reference/overview", "sk-or-…", True,
    ("per-model parameters (from model metadata)",), "https://openrouter.ai/settings/keys")}

TIMEOUT = httpx.Timeout(90.0, connect=10.0)


# --------------------------------------------------------------------------------------------- errors
def _retry_after(headers, text: str) -> float:
    for h in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
        v = (headers or {}).get(h)
        if v:
            from app.adapters.ai import _duration
            secs = _duration(v)
            if secs:
                return secs
    m = re.search(r"try again in\s+(?:(\d+)m)?([\d.]+)s", text or "")
    if m:
        return float(m.group(1) or 0) * 60 + float(m.group(2))
    return 0.0


def _message(body, text: str) -> tuple[str, str]:
    """(message, code) from the common provider error shapes."""
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("status") or text)[:500], str(err.get("code") or err.get("type") or err.get("status") or "")
        if isinstance(err, str):
            return err[:500], ""
        if body.get("message"):
            return str(body["message"])[:500], str(body.get("type") or "")
    return (text or "")[:500], ""


def classify(provider: str, status: int, body, text: str, headers, model: str) -> AdapterError:
    """One provider HTTP error -> one precise kind. Secrets never appear: messages come from the provider's error body."""
    label = SPECS[provider].label if provider in SPECS else provider
    msg, code = _message(body, text)
    low = f"{msg} {code}".lower()
    details = {"status": status, "provider": provider, "model": model, "provider_code": code[:80]}
    if status in (401,) or "invalid api key" in low or "api key not valid" in low or "incorrect api key" in low or "invalid x-api-key" in low:
        return AuthError(f"{label} rejected the API key", adapter=provider, details={**details, "error_kind": "auth_failure"})
    if status == 402 or "insufficient_quota" in low or "credit balance" in low or "insufficient balance" in low or "insufficient credits" in low \
            or "exceeded your current quota" in low:
        return QuotaExceeded(f"{label}: the account has insufficient credits or quota ({msg[:200]})", adapter=provider,
                             details={**details, "error_kind": "insufficient_credits"})
    if status == 403:
        return PermissionDenied(f"{label} refused access ({msg[:200]})", adapter=provider, details={**details, "error_kind": "permission_denied"})
    if status == 404 or "model_not_found" in low or "does not exist" in low or "no endpoints found" in low and "model" in low:
        return NotFoundError(f"{label}: model '{model}' was not found or is not available to this key", adapter=provider,
                             details={**details, "error_kind": "unsupported_model"})
    if status == 413:
        return RateLimited(f"{label}: the request is larger than this plan allows ({msg[:200]})", adapter=provider,
                           details={**details, "too_large": True, "error_kind": "tpm_exceeded"})
    if status == 429 or "resource_exhausted" in low:
        wait = _retry_after(headers, text)
        kind = "tpm_exceeded" if ("token" in low and "minute" in low) or "tpm" in low else "rpm_exceeded" if ("request" in low and "minute" in low) or "rpm" in low else "rate_limited"
        m = re.search(r"Limit\s+(\d+).*?Requested\s+(\d+)", msg, re.S)
        too_large = bool(m and int(m.group(2)) > int(m.group(1)))
        return RateLimited(f"{label} rate limit ({kind.replace('_', ' ')}): {msg[:200]}", adapter=provider,
                           details={**details, "retry_after": wait, "too_large": too_large, "error_kind": "tpm_exceeded" if too_large else kind,
                                    **({"limit": int(m.group(1)), "requested": int(m.group(2))} if m else {})})
    if status in (400, 422):
        if any(w in low for w in ("context length", "context_length", "maximum context", "context window", "prompt is too long", "too many tokens",
                                  "input token count", "reduce the length")):
            return ContextLengthExceeded(f"{label}: the request is longer than {model}'s context window", adapter=provider,
                                         details={**details, "error_kind": "context_length"})
        if any(w in low for w in ("response_format", "json mode", "json_object", "not supported", "does not support", "unsupported")):
            return Unsupported(f"{label}: {model} does not support a parameter this task needs ({msg[:200]})", adapter=provider,
                               details={**details, "error_kind": "unsupported_capability"})
        if "json_validate_failed" in low:
            return InvalidResponse(f"{label}: {model} returned malformed JSON", adapter=provider, details={**details, "error_kind": "malformed_json"})
        return InvalidInput(f"{label} rejected the request (HTTP {status}): {msg[:200]}", adapter=provider, details={**details, "error_kind": "invalid_input"})
    if status in (500, 502, 503, 504, 529):
        return ServiceUnavailable(f"{label} is unavailable (HTTP {status})", adapter=provider, details={**details, "error_kind": "outage"})
    return ServiceUnavailable(f"{label} API error (HTTP {status}): {msg[:200]}", adapter=provider, details={**details, "error_kind": "outage"})


def _send(provider: str, http: httpx.Client, method: str, url: str, model: str = "", **kw) -> httpx.Response:
    try:
        r = http.request(method, url, **kw)
    except httpx.TimeoutException as exc:
        raise AdapterTimeout(f"{SPECS[provider].label} did not answer in time", adapter=provider, details={"error_kind": "timeout"}) from exc
    except httpx.TransportError as exc:
        raise ServiceUnavailable(f"Could not reach {SPECS[provider].label} ({type(exc).__name__})", adapter=provider,
                                 details={"error_kind": "network"}) from exc
    if r.status_code >= 400:
        try:
            body = r.json()
        except ValueError:
            body = None
        raise classify(provider, r.status_code, body, r.text[:2000], r.headers, model)
    return r


# --------------------------------------------------------------------------------------------- model metadata
@dataclass
class ModelInfo:
    id: str
    name: str = ""
    context_window: int | None = None
    max_output: int | None = None
    capabilities: dict = field(default_factory=dict)   # only keys the provider stated: {"tools": True, "vision": False, ...}
    deprecated: bool | None = None
    pricing: dict | None = None                         # provider-stated USD per 1M tokens {"input": x, "output": y}
    hidden_reason: str = ""                             # why it is not offered for these tasks (still enterable manually)
    raw_note: str = ""

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", {}, [])}


def _per_million(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f * 1_000_000, 4) if f >= 0 else None


def parse_models(data: dict) -> list[ModelInfo]:
    """OpenRouter's /models listing: context window, output limit, supported parameters, modalities and USD prices per token."""
    out: list[ModelInfo] = []
    for m in data.get("data", []):
        caps: dict = {}
        hidden = ""
        params = m.get("supported_parameters") or []
        if params:
            caps = {"tools": "tools" in params, "structured_output": "response_format" in params or "structured_outputs" in params,
                    "reasoning": "reasoning" in params}
        arch = m.get("architecture") or {}
        if arch.get("input_modalities"):
            caps["vision"] = "image" in arch["input_modalities"]
        if arch.get("output_modalities") and "text" not in arch["output_modalities"]:
            hidden = "does not produce text (provider metadata)"
        p = m.get("pricing") or {}
        pricing = ({"input": _per_million(p["prompt"]), "output": _per_million(p["completion"])}
                   if p.get("prompt") is not None and p.get("completion") is not None else None)
        out.append(ModelInfo(m.get("id", ""), m.get("name") or "", m.get("context_length"),
                             (m.get("top_provider") or {}).get("max_completion_tokens"), caps, None, pricing, hidden))
    return out


# --------------------------------------------------------------------------------------------- OpenRouter
class OpenRouterProvider(AIProvider):
    """Chat Completions over HTTPS, with OpenRouter's usage accounting (its own charge per call)."""

    provider = PROVIDER
    supports_max_tokens = True
    MAX_TOKENS = 6000

    def __init__(self, api_key: str, model: str, *, http: httpx.Client | None = None, model_meta: dict | None = None,
                 pricing: dict | None = None):
        if not api_key:
            raise AuthError("OpenRouter API key is not configured", adapter=PROVIDER)
        self.name = SPECS[PROVIDER].label
        self.source = "LIVE"
        self.model = model
        self._key = api_key
        self.http = http or httpx.Client(timeout=TIMEOUT)
        self.model_meta = model_meta or {}
        self.pricing = pricing
        self.rate: dict = {}
        self.tpm_limit = None

    # auth headers stay inside the adapter; repr never shows them
    def __repr__(self) -> str:
        return f"<OpenRouterProvider model={self.model}>"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json", "X-Title": "Auto Ads Pilot"}

    def _url(self, path: str) -> str:
        return SPECS[PROVIDER].base_url.rstrip("/") + path

    def _json_ok(self) -> bool:  # only when the model's own metadata lists response_format (else OpenRouter may reject the call)
        return bool((self.model_meta.get("capabilities") or {}).get("structured_output"))

    def _body(self, system: str, user: dict, max_tokens: int) -> dict:
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": serialize(user)}],
                "max_tokens": max_tokens, "temperature": 0.2, "usage": {"include": True}}
        if self._json_ok():
            body["response_format"] = {"type": "json_object"}
        reasoning = self.reasoning()
        if reasoning:
            body["reasoning"] = reasoning
        return body

    def reasoning_room(self) -> int:
        """Output tokens to add on top of an answer's budget for its capped hidden reasoning (ai_service adds it before the app's caps)."""
        return int((self.reasoning() or {}).get("max_tokens") or 0)

    def reasoning(self) -> dict | None:
        """OpenRouter's `reasoning` setting for a model that reasons. Hidden reasoning tokens count against max_tokens: measured on a free
        model, the same extraction took 2,636 reasoning tokens / 21 s by default, 1,639 / 14 s at effort "low", 511 / 9 s capped at 512 and
        0 / 2 s off, with the same answer. So reasoning is capped (AI_REASONING_MAX_TOKENS), or set by effort, or turned off."""
        if not (self.model_meta.get("capabilities") or {}).get("reasoning"):
            return None
        s = get_settings()
        effort = (s.AI_REASONING_EFFORT or "default").lower()
        if effort == "default":
            return None
        if effort == "off":
            return {"enabled": False}
        if s.AI_REASONING_MAX_TOKENS > 0:
            return {"max_tokens": int(s.AI_REASONING_MAX_TOKENS), "exclude": True}
        return {"effort": effort, "exclude": True}

    def _note_rate(self, headers) -> None:
        try:
            limit, remaining = headers.get("x-ratelimit-limit-tokens"), headers.get("x-ratelimit-remaining-tokens")
            if limit and remaining is not None:
                from app.adapters.ai import _duration
                self.tpm_limit = int(limit)
                self.rate = {"limit": int(limit), "remaining": int(remaining), "reset": _duration(headers.get("x-ratelimit-reset-tokens")),
                             "at": time.monotonic()}
        except (TypeError, ValueError):
            pass

    def rate_wait(self, needed_tokens: int) -> tuple[float, str]:
        r = self.rate
        if not r:
            return 0.0, ""
        elapsed = time.monotonic() - r["at"]
        remaining = r["remaining"] if not r["reset"] else min(r["limit"], r["remaining"] + (r["limit"] - r["remaining"]) * elapsed / r["reset"])
        if remaining >= needed_tokens:
            return 0.0, ""
        return max(0.0, r["reset"] - elapsed) + 0.5, f"needs ~{needed_tokens:,} tokens, about {int(remaining):,} of {r['limit']:,}/minute left"

    def complete(self, purpose, system, user, *, max_tokens: int | None = None) -> RawCompletion:
        started = time.monotonic()
        r = _send(PROVIDER, self.http, "POST", self._url("/chat/completions"), self.model, headers=self._headers(),
                  json=self._body(system, user, int(max_tokens or self.MAX_TOKENS)), timeout=TIMEOUT)
        self._note_rate(r.headers)
        try:
            data = r.json()
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError) as exc:
            raise InvalidResponse(f"{self.name} returned an unexpected response shape", adapter=PROVIDER,
                                  details={"error_kind": "malformed_json"}) from exc
        usage = data.get("usage") or {}
        cost = usage.get("cost")
        return RawCompletion(text=(choice.get("message") or {}).get("content") or "", model=data.get("model") or self.model,
                             tokens_in=int(usage.get("prompt_tokens") or 0), tokens_out=int(usage.get("completion_tokens") or 0),
                             latency_ms=int((time.monotonic() - started) * 1000), finish_reason=str(choice.get("finish_reason") or ""),
                             status=f"http_{r.status_code}", cost_usd=float(cost) if isinstance(cost, (int, float)) else None)  # OpenRouter's own charge

    # discovery + checks ---------------------------------------------------------------------------
    def check_key(self) -> None:
        """Proves the key with an authenticated read (no generation, no cost)."""
        _send(PROVIDER, self.http, "GET", self._url("/key"), headers=self._headers(), timeout=30)

    def list_models(self) -> list[ModelInfo]:
        r = _send(PROVIDER, self.http, "GET", self._url("/models"), headers=self._headers(), timeout=30)
        return parse_models(r.json())


def build(provider: str, api_key: str, model: str, *, http: httpx.Client | None = None, model_meta: dict | None = None,
          pricing: dict | None = None) -> AIProvider:
    """The adapter for the Main AI. Only OpenRouter is supported."""
    if provider != PROVIDER:
        raise Unsupported(f"AI provider '{provider}' is not supported: the Main AI uses OpenRouter only", adapter=provider,
                          details={"error_kind": "unsupported_model"})
    if not model:
        raise InvalidInput("No model is selected for OpenRouter", adapter=PROVIDER, details={"error_kind": "unsupported_model"})
    p = OpenRouterProvider(api_key, model, http=http, model_meta=model_meta, pricing=pricing)
    p.pricing = pricing if pricing is not None else getattr(p, "pricing", None)
    p.provider_key = PROVIDER
    return p


def check_key(provider: str, api_key: str, *, http: httpx.Client | None = None) -> None:
    """Authenticated read that proves the key. Raises AuthError / QuotaExceeded / ServiceUnavailable / ... with a precise kind."""
    OpenRouterProvider(api_key, "-", http=http).check_key()


def list_models(provider: str, api_key: str, *, http: httpx.Client | None = None) -> list[ModelInfo]:
    return OpenRouterProvider(api_key, "-", http=http).list_models()
