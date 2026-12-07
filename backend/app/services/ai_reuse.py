"""Never ask the same question twice: a validated answer to an identical request is reused instead of asking the model again.

Only for purposes whose answer depends on nothing but the payload (`REUSABLE`). A stored answer is reused when the same workspace got it
for the same purpose, input hash, prompt version and model within the last 7 days, and it still passes the schema and the caller's own
checks. A reuse makes no provider call and consumes no entitlement or token cap.
"""
from __future__ import annotations

from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ai.prompts import PROMPTS
from app.adapters.ai.schemas import SCHEMAS
from app.core import clock
from app.core.util import payload_hash
from app.models import AIRun
from app.services import integrations_service, research_events

REUSABLE = frozenset({"EXTRACT_SERVICES", "LABEL_KEYWORDS", "EXTRACT_COMPETITOR_ADS"})
MAX_AGE = timedelta(days=7)


def find(db: Session, purpose: str, payload: dict, provider, check=None, stage: str = ""):
    """(parsed, earlier_run) when a valid earlier answer can be reused, else None."""
    if purpose not in REUSABLE:
        return None
    model = getattr(provider, "model", None) or getattr(provider, "name", "")
    q = (select(AIRun).where(AIRun.purpose == purpose, AIRun.input_hash == payload_hash(payload),
                             AIRun.prompt_version == PROMPTS[purpose]["version"], AIRun.model == model,
                             AIRun.validation_ok.is_(True), AIRun.parsed_output.isnot(None),
                             AIRun.workspace_id == integrations_service.workspace_id(db),
                             AIRun.created_at >= clock.real_now() - MAX_AGE)
         .order_by(AIRun.created_at.desc()).limit(3))
    for run in db.scalars(q):
        try:
            parsed = SCHEMAS[purpose].model_validate(run.parsed_output)
            if check and list(check(parsed)):
                continue
        except (ValueError, ValidationError):
            continue
        when = run.created_at.strftime("%Y-%m-%d %H:%M UTC")
        research_events.emit("ai_reused", f"Reused the validated {purpose.replace('_', ' ').lower()} answer from {when}; no new request",
                             purpose=purpose, model=model, reused_run_id=run.id, step=stage or None)
        return parsed, run
    return None
