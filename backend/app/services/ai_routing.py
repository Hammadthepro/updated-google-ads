"""Model routing for the platform's Main AI: simple purposes may run on the optional light model, everything else on the main model.

One tier map (`LIGHT`), one provider lookup, one payload pruner. Customer workspaces keep their single chosen model for every purpose
(no light model there), and a caller that names its own provider is never re-routed.
"""
from __future__ import annotations

from app.adapters import registry
from app.core import tenancy
from app.services import research_events

# purposes simple enough for the light model; every other purpose (DRAFT_*, DIAGNOSE, RESOLVE_HUMAN_PLAN, EXTRACT_SERVICES) stays on the main model
LIGHT = frozenset({"LABEL_KEYWORDS", "EXPLAIN", "REPORT_SUMMARY", "AUDIT_SUMMARY", "AGENT_INTENT", "FIX_ADS", "EXTRACT_COMPETITOR_ADS"})


def tier(purpose: str) -> str:
    return "light" if purpose in LIGHT else "main"


def light_provider(purpose: str):
    """The light-model provider for this purpose, or None (not a light purpose, a customer workspace, or no light model configured)."""
    if purpose not in LIGHT or tenancy.is_tenant_workspace(tenancy.current()):
        return None
    return registry.optional("ai_light")


def announce_escalation(purpose: str, light, exc: Exception, stage: str = "") -> None:
    main = registry.get("ai")
    research_events.emit("ai_escalated", f"The light model ({getattr(light, 'model', '')}) gave no valid {purpose.replace('_', ' ').lower()} answer; "
                         f"the main model ({getattr(main, 'model', '')}) took over", level="warn", purpose=purpose,
                         light_model=getattr(light, "model", None), main_model=getattr(main, "model", None),
                         reason=str(exc)[:300], step=stage or None)


def prune_empty(value):
    """The payload as it is SENT: dict entries that are None, "", [] or {} are dropped (recursively inside dicts). List items are never
    removed or changed, so positional rows such as ["keyword", null, null] stay intact."""
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        v = prune_empty(v)
        if v is None or v == "" or v == [] or v == {}:
            continue
        out[k] = v
    return out
