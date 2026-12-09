"""Runs AI calls: builds versioned prompts, validates output against strict schemas, retries once,
records every attempt as an AIRun. Malformed output is rejected and never executed."""
from __future__ import annotations

import json
import time
import uuid

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.adapters import registry
from app.adapters.ai import serialize
from app.adapters.ai.prompts import BASE_RULES, PROMPTS
from app.adapters.ai.schemas import SCHEMAS
from app.adapters.base import AdapterError
from app.core.errors import AppError
from app.core.util import payload_hash
from app.models import AIRun
from app.services import ai_reuse, ai_routing, research_events, token_caps
from app.services.saas import entitlements

TRUNCATION_CEILING = 16000  # a cut-off answer is retried with up to this many output tokens when the model states no maximum
RATE_WAIT_MAX = 65.0  # a provider's per-minute window: wait for the window it names (up to a minute), never forever
RATE_BACKOFF = (15.0, 45.0)  # waits before attempts 2 and 3 when a 429 names no window


class AIOutputInvalid(AppError):
    status_code = 502
    code = "ai_output_invalid"


class TokenBudgetExceeded(AIOutputInvalid):
    """The request is larger than the provider's per-minute token limit: sending it (again) cannot succeed; a smaller request can."""
    code = "ai_token_budget"


class TokenCapExceeded(AIOutputInvalid):
    """Over an application token cap set by an administrator (per request, task, client day or month). Nothing was sent."""
    status_code = 429
    code = "ai_token_cap"


class OutputTruncated(AIOutputInvalid):
    """The provider stopped at the output-token limit: the JSON is incomplete and is never used."""
    code = "ai_output_truncated"


ERROR_TEXT = {
    "tpm_exceeded": "request larger than the per-minute token limit", "rate_limited": "per-minute token budget used up",
    "context_length": "request longer than the model's context window", "output_truncated": "output cut off at the output-token limit",
    "malformed_json": "malformed JSON", "schema_invalid": "output did not match the required schema",
    "app_cap_exceeded": "over an application token cap",
}


def _strip_titles(node):
    if isinstance(node, dict):
        return {k: _strip_titles(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
    if isinstance(node, list):
        return [_strip_titles(v) for v in node]
    return node


def system_prompt(purpose: str) -> str:
    """Rules + task + the JSON schema the answer must match. The schema is sent compact and without pydantic's generated titles
    (they repeat the field names); types, required fields, enums and length limits are all kept."""
    spec = PROMPTS[purpose]
    schema = _strip_titles(SCHEMAS[purpose].model_json_schema())
    return f"{BASE_RULES}\n\nTASK: {spec['task']}\n\nJSON SCHEMA:\n{json.dumps(schema, separators=(',', ':'))}"


def estimate_tokens(*texts: str) -> int:
    """A deliberately conservative prompt-size estimate (it over-counts): used to size requests BEFORE sending them."""
    from app.core.config import get_settings
    cpt = max(1.5, float(get_settings().AI_CHARS_PER_TOKEN or 3.3))
    return int(sum(len(t) for t in texts) / cpt) + 8


def request_tokens(purpose: str, payload: dict) -> int:
    return estimate_tokens(system_prompt(purpose), serialize(payload))


def budget_for(provider) -> int | None:
    """The largest prompt (in estimated tokens) this provider takes in one request, or None when it has no per-minute limit we know of."""
    from app.core.config import get_settings
    limit = getattr(provider, "tpm_limit", None)
    if not limit:
        return None
    return int(limit * (1 - float(get_settings().AI_TOKEN_SAFETY_MARGIN or 0)))


def _caps(role: str) -> dict:
    from app.services import ai_roles
    try:
        return dict(ai_roles.resolve(role).get("caps") or {})
    except Exception:  # noqa: BLE001 - no role config (e.g. an overridden provider in tests): no application caps
        return {}


def _workspace(db: Session) -> str:
    from app.services import integrations_service
    return integrations_service.workspace_id(db)


def _readable(exc: Exception) -> str:
    """'sitelinks.5.text: at most 25 characters (got "Air Conditioning Installation")' instead of pydantic's multi-line text and docs link."""
    if not isinstance(exc, ValidationError):
        return str(exc)
    parts = []
    for e in exc.errors()[:8]:
        where = ".".join(str(x) for x in e.get("loc") or ()) or "answer"
        got = e.get("input")
        parts.append(f"{where}: {e.get('msg', 'invalid')}" + (f" (got {json.dumps(got)[:80]})" if isinstance(got, (str, int, float)) else ""))
    more = len(exc.errors()) - 8
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


OPTIONAL_EXTRAS = {"sitelinks", "callouts", "structured_snippets", "campaign_negatives", "negatives"}


def _node(data, path):
    for part in path:
        data = data[part]
    return data


def _drop_invalid_extras(data: dict, exc: ValidationError) -> list[str]:
    """Two harmless faults no longer fail a whole answer (both found live on a free model, repeatedly):
    - an item of an OPTIONAL extension list (sitelinks, callouts, negatives) that breaks the schema is removed;
    - a key the schema does not have (an echoed `$defs`, `other_ad_groups`, an invented `..._note`) is removed: it carries nothing used.
    Any other fault (a missing field, a wrong headline, keyword or ad) drops nothing, and the normal retry handles it."""
    items: dict[int, tuple[list, set]] = {}
    keys: list[tuple[dict, str]] = []
    try:
        for err in exc.errors():
            loc = tuple(err.get("loc") or ())
            if err.get("type") == "extra_forbidden" and loc:
                parent = _node(data, loc[:-1])
                if isinstance(parent, dict):
                    keys.append((parent, loc[-1]))
                    continue
                return []
            i = next((n for n, part in enumerate(loc[:-1]) if part in OPTIONAL_EXTRAS and isinstance(loc[n + 1], int)), None)
            if i is None:
                return []
            lst = _node(data, loc[:i + 1])
            items.setdefault(id(lst), (lst, set()))[1].add(loc[i + 1])
    except (KeyError, IndexError, TypeError):
        return []
    out = []
    for lst, idx in items.values():
        for k in sorted(idx, reverse=True):
            out.append(json.dumps(lst[k])[:60])
            del lst[k]
    for parent, k in keys:
        if k in parent:
            out.append(f"extra field {k}")
            del parent[k]
    return out


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in response")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as first:
        # some free models write their reasoning as text around the answer (found live): take the largest complete JSON object
        dec, best = json.JSONDecoder(), None
        for i in (i for i, ch in enumerate(text) if ch == "{"):
            if best and i < best[1]:
                continue  # inside the object already found
            try:
                obj, stop = dec.raw_decode(text, i)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and (best is None or stop - i > best[1] - best[0]):
                best = (i, stop, obj)
        if best is None:
            raise first
        return best[2]


def provider_display(provider) -> str:
    """The real provider behind a request, as shown to people (never a role or competition-side label)."""
    return (getattr(provider, "display_name", None) or getattr(provider, "name", None) or "AI provider")[:20]


def purpose_output_budget(purpose: str, payload: dict) -> int | None:
    """First-attempt ANSWER budget for a purpose whose output size follows from its input (None: the provider default applies).
    Measured on a reasoning model: the old default (6,000 + 1,024 reasoning) was cut off because a labelling answer wrote ~65 tokens per
    keyword (80 keywords = 5,300 tokens) and an extraction could ramble; the prompts now ask for short answers and each request is
    sized from what its answer needs. Reasoning room is added on top later (_with_reasoning_room)."""
    from app.core.config import get_settings
    s = get_settings()
    if purpose == "EXTRACT_SERVICES":
        return max(1000, int(s.AI_EXTRACT_MAX_OUTPUT_TOKENS))
    if purpose == "LABEL_KEYWORDS":
        n = len((payload or {}).get("keywords") or [])
        return max(1000, int(s.AI_LABEL_BASE_TOKENS) + int(s.AI_LABEL_TOKENS_PER_KEYWORD) * n)
    return None


def _with_reasoning_room(provider, max_output_tokens):
    """The answer keeps its whole budget: a model's capped hidden reasoning is added on top, within the model's own output limit."""
    room = provider.reasoning_room() if hasattr(provider, "reasoning_room") else 0
    if not room or not getattr(provider, "supports_max_tokens", False):
        return max_output_tokens
    total = int(max_output_tokens or getattr(provider, "MAX_TOKENS", 0) or 0) + room
    ceiling = int((getattr(provider, "model_meta", None) or {}).get("max_output") or 0)
    return min(total, ceiling) if ceiling else total


def _complete(provider, purpose, system, user, max_output_tokens):
    if max_output_tokens and getattr(provider, "supports_max_tokens", False):
        return provider.complete(purpose, system, user, max_tokens=max_output_tokens)
    return provider.complete(purpose, system, user)


def _cost(provider, raw) -> tuple[float | None, str]:
    """Only a real number: the provider's own charge, or the admin-configured price per 1M tokens. Otherwise unknown (None)."""
    if raw.cost_usd is not None:
        return round(float(raw.cost_usd), 6), "provider"
    price = getattr(provider, "pricing", None) or {}
    if isinstance(price, dict) and price.get("input") is not None and price.get("output") is not None:
        return round((raw.tokens_in * float(price["input"]) + raw.tokens_out * float(price["output"])) / 1_000_000, 6), "configured_price"
    return None, ""


def generate(db: Session, purpose: str, payload: dict, *, provider=None, check=None, **kw) -> tuple[BaseModel, AIRun]:
    """Ask the AI for `purpose`. Routing and reuse wrap `_generate` (the request/validate/retry loop, documented there):
    a simple purpose runs on the optional light model when one is set (and the caller named no provider), falling back once to the
    main model if the light one gives no valid answer; a validated earlier answer to an identical request is reused without asking."""
    light = None if provider else ai_routing.light_provider(purpose)
    served = provider or light or registry.get("ai")
    hit = ai_reuse.find(db, purpose, payload, served, check, kw.get("stage", ""))
    if hit:
        return hit
    try:
        # the light model never waits out a rate limit: the main model is there to take over at once
        return _generate(db, purpose, payload, provider=served, check=check, wait_on_rate_limit=light is None, **kw)
    except AIOutputInvalid as exc:
        if light is None or isinstance(exc, TokenCapExceeded):
            raise
        ai_routing.announce_escalation(purpose, light, exc, kw.get("stage", ""))
        return _generate(db, purpose, payload, provider=registry.get("ai"), check=check, **kw)


def _generate(db: Session, purpose: str, payload: dict, **kw) -> tuple[BaseModel, AIRun]:
    """Only a successful AI run counts against a plan's AI-run allowance (the owner's rule): each attempt reserves one run before it
    is sent (so concurrent requests cannot pass the cap); the runs of failed or rejected attempts are given back afterwards."""
    held: list = []
    try:
        result = _generate_attempts(db, purpose, payload, held=held, **kw)
    except BaseException:
        for ent in held:
            entitlements.release_ai_run(db, ent)
        raise
    for ent in held[:-1]:  # the last reservation is the attempt whose answer was accepted
        entitlements.release_ai_run(db, ent)
    return result


def _generate_attempts(db: Session, purpose: str, payload: dict, *, held: list, task_id: str | None = None,
                       max_attempts: int = 2, provider,
                       label: str | None = None, max_output_tokens: int | None = None, stage: str = "",
                       split_on_truncation: bool = False, check=None, role: str | None = None, wait_on_rate_limit: bool = True,
                       client_id: str | None = None) -> tuple[BaseModel, AIRun]:
    """`provider`/`label` let a caller name the provider that serves the request and how it is shown (label <= 20 chars); default: the Main AI.
    `max_output_tokens` caps the answer; `stage` names a step of a staged draft; `check(parsed) -> [errors]` adds rules the schema
    cannot express (treated exactly like schema errors). With `split_on_truncation`, a cut-off answer or a request over the per-minute
    limit raises at once (OutputTruncated / TokenBudgetExceeded) so the caller can send smaller requests instead of repeating this one."""
    # One routing point for every AI call: `generate` picks the provider (the Main AI, or its light model for simple purposes).
    role = role or "main"
    spec = PROMPTS[purpose]
    schema = SCHEMAS[purpose]
    system = system_prompt(purpose)
    sent = ai_routing.prune_empty(payload)  # empty values are not sent; the input hash below is still of the original payload
    user = dict(sent)
    last_error = ""
    attempt = 0
    if max_output_tokens is None:
        max_output_tokens = purpose_output_budget(purpose, payload)
    who = label or provider.name
    what = purpose.replace("_", " ").lower() + (f" ({stage})" if stage else "")
    caps = _caps("main")
    if client_id is None and task_id:
        from app.models import Task
        t = db.get(Task, task_id)
        client_id = t.client_id if t else None
    wsid = _workspace(db) if caps else None
    while attempt < max_attempts:  # (max_attempts can grow when a rate-limit window is being waited out)
        attempt += 1
        if last_error:
            user = {**sent, "previous_attempt_error": last_error[:1500],
                    "instruction": "Your previous output was rejected. Return valid JSON matching the schema exactly."}
        estimate = estimate_tokens(system, serialize(user))
        run = AIRun(task_id=task_id, purpose=purpose, provider=who[:20], prompt_template_id=spec["id"],
                    prompt_version=spec["version"], input_hash=payload_hash(payload), attempt=attempt, stage=stage[:60],
                    prompt_estimate=estimate, role=role[:20], request_id=uuid.uuid4().hex, client_id=client_id)
        db.add(run)
        model = getattr(provider, "model", None) or getattr(provider, "name", "")
        limit = budget_for(provider)
        if limit and estimate > limit:  # never send a request the plan cannot accept
            run.model, run.error_kind, run.provider_status = model, "tpm_exceeded", "not_sent"
            run.error = f"tpm_exceeded: ~{estimate:,} tokens estimated, the per-minute budget is {limit:,}"
            db.flush()
            research_events.emit("ai_failed", f"{who}: the {what} request (~{estimate:,} tokens) is larger than the per-minute budget ({limit:,})",
                                 level="warn" if split_on_truncation else "error", purpose=purpose, provider=who, model=model,
                                 error_kind="tpm_exceeded", estimate=estimate, limit=limit, step=stage or None,
                                 reason=f"request of ~{estimate:,} tokens is larger than the {limit:,}-token per-minute budget")
            raise TokenBudgetExceeded(f"The {what} request needs ~{estimate:,} tokens but {model} allows about {limit:,} per minute; "
                                      "nothing was sent", details={"error_kind": "tpm_exceeded", "estimate": estimate, "limit": limit})
        # plan entitlements of a customer workspace (subscription, AI runs, tokens, rate): checked before anything is sent
        catalog_model = getattr(provider, "catalog_model_id", None)
        ent = entitlements.check_ai_call(db, estimate, catalog_model)
        if ent is not None:
            held.append(ent)
        send_out = _with_reasoning_room(provider, max_output_tokens)
        taken, reserved = [], 0
        if caps:  # the application's own caps: checked and reserved before anything is sent
            try:
                p = token_caps.plan(caps, estimate=estimate, requested_output=send_out,
                                    default_output=getattr(provider, "MAX_TOKENS", None), task_id=task_id, client_id=client_id)
                taken, reserved = token_caps.reserve(wsid, "main", p), p.reserve
            except token_caps.CapExceeded as exc:
                run.model, run.error_kind, run.provider_status = model, "app_cap_exceeded", "not_sent"
                run.error = f"app_cap_exceeded: {exc.message}"
                db.flush()
                research_events.emit("ai_failed", f"{who}: {exc.message}", level="error", purpose=purpose, provider=who, model=model,
                                     error_kind="app_cap_exceeded", reason=exc.message, step=stage or None, **{f"cap_{k}": v for k, v in exc.details.items()})
                raise TokenCapExceeded(exc.message, details={**exc.details, "error_kind": "app_cap_exceeded", "role": "main"}) from None
            if p.max_output and getattr(provider, "supports_max_tokens", False):
                send_out = p.max_output
        wait, why = provider.rate_wait(estimate)
        if wait > 0:
            wait = min(wait, RATE_WAIT_MAX)
            research_events.emit("ai_waiting", f"{who}: waiting {wait:.0f}s for the per-minute token window before the {what}",
                                 level="warn", purpose=purpose, provider=who, model=model, seconds=round(wait, 1), reason=why, step=stage or None)
            time.sleep(wait)
        research_events.emit("ai_request", f"Asking {who} ({model}) for {what}", purpose=purpose, provider=who, model=model, role=role,
                             attempt=attempt, approx_input=estimate, max_output=send_out, requested_output=max_output_tokens, step=stage or None)
        try:
            raw = _complete(provider, purpose, system, user, send_out)
        except AdapterError as exc:
            token_caps.settle(wsid, "main", taken, reserved, 0) if taken else None
            kind = exc.details.get("error_kind") or ("tpm_exceeded" if exc.details.get("too_large") else exc.kind)
            if kind == "invalid_response":  # the provider answered with unusable output: same handling as malformed JSON
                kind = "malformed_json"
            run.error = f"{kind}: {exc.message}"
            run.error_kind = kind
            run.provider_status = f"http_{exc.details['status']}" if exc.details.get("status") else exc.kind
            run.model = model
            db.flush()
            if kind == "tpm_exceeded":  # the same request can never fit: report it now, the caller sends smaller ones
                research_events.emit("ai_failed", f"{who}: {exc.message}", level="warn" if split_on_truncation else "error", purpose=purpose,
                                     provider=who, model=model, error_kind=kind, limit=exc.details.get("limit") or None,
                                     requested=exc.details.get("requested") or None, reason=exc.message, step=stage or None)
                raise TokenBudgetExceeded(f"{exc.message}; nothing was executed", details={**exc.to_dict(), "error_kind": kind}) from exc
            if exc.retryable and exc.kind == "rate_limited" and wait_on_rate_limit:
                # the provider said when its window reopens: wait for exactly that (bounded). Without that hint (an upstream
                # provider's 429 relayed by OpenRouter, common on free models) back off on a fixed, bounded schedule.
                max_attempts = max(max_attempts, 3)
                if attempt < max_attempts:
                    last_error = ""  # the same request is still right; only the window was full
                    hinted = float(exc.details.get("retry_after") or 0)
                    wait = min(hinted, RATE_WAIT_MAX) if hinted > 0 else RATE_BACKOFF[min(attempt, len(RATE_BACKOFF)) - 1]
                    research_events.emit("ai_waiting", f"{who} is rate-limited; waiting {wait:.0f}s before attempt {attempt + 1}",
                                         level="warn", purpose=purpose, provider=who, model=model, seconds=round(wait, 1),
                                         reason=exc.message, step=stage or None)
                    time.sleep(wait)
                    continue
            if kind == "malformed_json" and attempt < max_attempts and not split_on_truncation:
                last_error = f"{exc.message}. Return a complete, compact JSON object: keep text fields short and do not repeat content."
                research_events.emit("ai_failed", f"{who}: {exc.message} (attempt {attempt}); asking again", level="warn", purpose=purpose,
                                     provider=who, model=model, error_kind=kind, reason=exc.message, step=stage or None)
                continue
            if kind == "malformed_json" and split_on_truncation:  # the provider gives no reason for malformed JSON; treat like a cut-off answer
                research_events.emit("ai_failed", f"{who}: {exc.message}", level="warn", purpose=purpose, provider=who, model=model,
                                     error_kind=kind, reason=exc.message, step=stage or None)
                raise OutputTruncated(f"{exc.message}; nothing was executed", details={**exc.to_dict(), "error_kind": kind}) from exc
            if exc.retryable and attempt < max_attempts and exc.kind != "rate_limited":
                last_error = run.error
                continue
            research_events.emit("ai_failed", f"{who}: {exc.message}", level="error", purpose=purpose, provider=who, model=model,
                                 error_kind=kind, role=role, limit=exc.details.get("limit") or None, requested=exc.details.get("requested") or None,
                                 reason=exc.message, step=stage or None)
            reason = exc.message if kind in ("auth_failure", "invalid_input", "invalid_response", "malformed_json", "context_length") \
                else f"AI provider error ({kind}): {exc.message}"
            raise AIOutputInvalid(f"{reason}; nothing was executed", details={**exc.to_dict(), "error_kind": kind}) from exc
        except Exception:
            token_caps.settle(wsid, "main", taken, reserved, 0) if taken else None
            raise
        if taken:  # replace the worst-case reservation by what the provider reports it used
            token_caps.settle(wsid, "main", taken, reserved, (raw.tokens_in or 0) + (raw.tokens_out or 0) or reserved)
        run.model, run.raw_output = raw.model, raw.text[:60000]
        run.tokens_in, run.tokens_out, run.latency_ms = raw.tokens_in, raw.tokens_out, raw.latency_ms
        run.finish_reason, run.provider_status = (raw.finish_reason or "")[:30], (raw.status or "ok")[:40]
        run.cost_usd, run.cost_source = _cost(provider, raw)
        entitlements.record_ai_usage(db, ent, (raw.tokens_in or 0) + (raw.tokens_out or 0), catalog_model, run.cost_usd or 0.0)
        if raw.finish_reason == "length":  # cut off: the JSON is incomplete, whatever it parses to
            run.error_kind, run.validation_ok = "output_truncated", False
            detail = raw.status if raw.status and raw.status != "ok" else f"max_tokens={send_out or 'provider default'}"
            run.provider_status = "max_tokens"
            run.error = (f"output_truncated: {who} ({raw.model}) stopped at the output-token limit after {raw.tokens_out:,} tokens "
                         f"[{detail}]; the partial JSON was discarded")
            db.flush()
            research_events.emit("ai_failed", f"{who}: the answer was cut off at the output-token limit ({raw.tokens_out:,} tokens)",
                                 level="warn", purpose=purpose, provider=who, model=raw.model, error_kind="output_truncated",
                                 reason=f"output cut off after {raw.tokens_out:,} tokens", step=stage or None,
                                 usage_in=raw.tokens_in, usage_out=raw.tokens_out)
            if split_on_truncation:
                raise OutputTruncated(f"The {what} answer from {who} ({raw.model}) was cut off at the output-token limit "
                                      f"({raw.tokens_out:,} tokens; {detail}); nothing was used",
                                      details={"error_kind": "output_truncated", "tokens_out": raw.tokens_out, "model": raw.model,
                                               "provider": who, "max_output": send_out, "detail": detail})
            last_error = "Your previous answer was cut off at the output limit. Return a complete, compact JSON object: keep text short."
            ceiling = int((getattr(provider, "model_meta", None) or {}).get("max_output") or TRUNCATION_CEILING)
            used = send_out or getattr(provider, "MAX_TOKENS", None) or raw.tokens_out or 0
            if used and used < ceiling:  # the same limit would cut it off again: give the retry room (app caps still apply)
                max_output_tokens = min(ceiling, max(used * 2, (raw.tokens_out or 0) * 2))
            continue
        try:
            data = _extract_json(raw.text)
        except ValueError as exc:
            run.error, run.error_kind, run.validation_ok = f"malformed_json: Invalid AI output: {str(exc)[:1500]}", "malformed_json", False
            db.flush()
            last_error = f"Invalid AI output: {str(exc)[:1500]}"
            research_events.emit("ai_failed", f"{who} returned malformed JSON (attempt {attempt})", level="warn", purpose=purpose, provider=who,
                                 model=raw.model, error_kind="malformed_json", detail=str(exc)[:300], reason="returned malformed JSON",
                                 step=stage or None)
            continue
        try:
            try:
                parsed = schema.model_validate(data)
            except ValidationError as first:
                dropped = _drop_invalid_extras(data, first)
                if not dropped:
                    raise
                parsed = schema.model_validate(data)  # still strict: anything else wrong fails as before
                research_events.emit("ai_repaired", f"{who}: dropped {len(dropped)} invalid optional item(s): {'; '.join(dropped)[:300]}",
                                     level="warn", purpose=purpose, provider=who, model=raw.model, dropped=dropped[:10], step=stage or None)
            extra = list(check(parsed)) if check else []
            if extra:
                raise ValueError("; ".join(extra))
        except (ValueError, ValidationError) as exc:
            why = _readable(exc)
            run.error, run.error_kind, run.validation_ok = f"schema_invalid: Invalid AI output: {why[:1500]}", "schema_invalid", False
            db.flush()
            last_error = f"Invalid AI output: {why[:1500]}"
            research_events.emit("ai_failed", f"{who} returned output that does not match the required format (attempt {attempt})",
                                 level="warn", purpose=purpose, provider=who, model=raw.model, error_kind="schema_invalid",
                                 detail=str(exc)[:300], reason="returned output that does not match the required format", step=stage or None)
            continue
        run.parsed_output = parsed.model_dump()
        run.validation_ok = True
        db.flush()
        research_events.emit("ai_result", f"{who} returned a valid {what}", purpose=purpose, provider=who, model=raw.model, role=role,
                             latency_ms=raw.latency_ms,
                             usage_in=raw.tokens_in, usage_out=raw.tokens_out, attempt=attempt, finish_reason=raw.finish_reason or None,
                             step=stage or None)
        return parsed, run
    raise AIOutputInvalid(f"AI output for {purpose}{f' ({stage})' if stage else ''} failed schema validation after {max_attempts} attempts; "
                          "nothing was executed", details={"last_error": last_error[:500], "error_kind": "schema_invalid"})
