"""The OpenRouter adapter (the only AI provider) against recorded HTTP shapes (mocked transport only; no network): authentication,
endpoint, request format, response parsing, token usage, finish reasons, model discovery and the precise error kind of each failure."""
from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.ai import providers as P
from app.adapters.base import AdapterError, Unsupported

KEY = "sk-or-test-0123456789abcdef"


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chat_ok(model="m", content='{"ok": true}', finish="stop", usage=None):
    return {"id": "x", "model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": usage or {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16}}


def test_only_openrouter_is_supported():
    assert list(P.SPECS) == ["openrouter"]
    for other in ("openai", "groq", "anthropic", "gemini", "mistral", "deepseek", "xai"):
        with pytest.raises(Unsupported):
            P.build(other, KEY, "m")


def test_openrouter_sends_its_own_request_and_parses_usage_and_cost():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers.get("authorization"), json.loads(req.content)
        return httpx.Response(200, json=_chat_ok("the-model", usage={"prompt_tokens": 11, "completion_tokens": 5, "cost": 0.00042}),
                              headers={"x-ratelimit-limit-tokens": "30000", "x-ratelimit-remaining-tokens": "29000", "x-ratelimit-reset-tokens": "2s"})
    p = P.build("openrouter", KEY, "the-model", http=_client(handler), model_meta={"capabilities": {"structured_output": True}})
    raw = p.complete("EXPLAIN", "system text", {"a": 1}, max_tokens=321)
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions" and seen["auth"] == f"Bearer {KEY}"
    assert seen["body"]["max_tokens"] == 321 and seen["body"]["model"] == "the-model" and seen["body"]["usage"] == {"include": True}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "system text"} and seen["body"]["messages"][1]["content"] == '{"a":1}'
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert (raw.text, raw.tokens_in, raw.tokens_out, raw.finish_reason, raw.cost_usd) == ('{"ok": true}', 11, 5, "stop", 0.00042)
    assert p.tpm_limit == 30000 and KEY not in repr(p)


def test_json_mode_is_sent_only_when_the_models_own_metadata_lists_it():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json=_chat_ok())
    P.build("openrouter", KEY, "a/b", http=_client(handler)).complete("EXPLAIN", "s", {})
    assert "response_format" not in seen


def test_model_discovery_reports_only_provider_stated_capabilities():
    data = {"data": [{"id": "a/b", "name": "B", "context_length": 200000, "supported_parameters": ["tools", "response_format"],
                      "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                      "pricing": {"prompt": "0.000003", "completion": "0.000015"}},
                     {"id": "img/gen", "architecture": {"output_modalities": ["image"]}},
                     {"id": "free/model:free", "pricing": {"prompt": "0", "completion": "0"}}]}
    models = P.list_models("openrouter", KEY, http=_client(lambda r: httpx.Response(200, json=data)))
    assert [m.id for m in models if not m.hidden_reason] == ["a/b", "free/model:free"] and [m.id for m in models if m.hidden_reason] == ["img/gen"]
    assert models[0].capabilities == {"tools": True, "structured_output": True, "reasoning": False, "vision": True}
    assert models[0].pricing == {"input": 3.0, "output": 15.0} and models[0].context_window == 200000
    assert models[2].capabilities == {} and models[2].pricing == {"input": 0.0, "output": 0.0}  # no parameters stated: none claimed


CASES = [
    (401, {"error": {"message": "Incorrect API key provided"}}, {}, "auth_failure"),
    (402, {"error": {"message": "Insufficient credits"}}, {}, "insufficient_credits"),
    (429, {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}}, {}, "insufficient_credits"),
    (429, {"error": {"message": "Rate limit reached on tokens per minute (TPM)"}}, {"retry-after": "7"}, "tpm_exceeded"),
    (429, {"error": {"message": "Rate limit reached on requests per minute (RPM)"}}, {}, "rpm_exceeded"),
    (404, {"error": {"message": "The model `nope` does not exist", "code": "model_not_found"}}, {}, "unsupported_model"),
    (400, {"error": {"message": "This model's maximum context length is 8192 tokens"}}, {}, "context_length"),
    (400, {"error": {"message": "response_format json_object is not supported with this model"}}, {}, "unsupported_capability"),
    (413, {"error": {"message": "Request too large"}}, {}, "tpm_exceeded"),
    (503, {"error": {"message": "overloaded"}}, {}, "outage"),
]


@pytest.mark.parametrize("status,body,headers,kind", CASES)
def test_every_failure_has_a_precise_kind(status, body, headers, kind):
    p = P.build("openrouter", KEY, "nope", http=_client(lambda r: httpx.Response(status, json=body, headers=headers)))
    with pytest.raises(AdapterError) as e:
        p.complete("EXPLAIN", "s", {})
    assert e.value.details["error_kind"] == kind and KEY not in e.value.message
    if kind == "tpm_exceeded" and headers:
        assert e.value.details["retry_after"] == 7


def test_timeouts_and_network_errors_are_told_apart():
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)

    def down(req):
        raise httpx.ConnectError("refused", request=req)
    with pytest.raises(AdapterError) as e:
        P.build("openrouter", KEY, "m", http=_client(slow)).complete("EXPLAIN", "s", {})
    assert e.value.details["error_kind"] == "timeout"
    with pytest.raises(AdapterError) as e:
        P.build("openrouter", KEY, "m", http=_client(down)).complete("EXPLAIN", "s", {})
    assert e.value.details["error_kind"] == "network"


def test_key_check_distinguishes_a_bad_key_from_an_outage():
    with pytest.raises(AdapterError) as e:
        P.check_key("openrouter", KEY, http=_client(lambda r: httpx.Response(401, json={"error": {"message": "No auth credentials found"}})))
    assert e.value.details["error_kind"] == "auth_failure"
    with pytest.raises(AdapterError) as e:
        P.check_key("openrouter", KEY, http=_client(lambda r: httpx.Response(503, text="down")))
    assert e.value.details["error_kind"] == "outage"
    P.check_key("openrouter", KEY, http=_client(lambda r: httpx.Response(200, json={"data": {"label": "k"}}) if r.url.path.endswith("/key") else httpx.Response(404)))
