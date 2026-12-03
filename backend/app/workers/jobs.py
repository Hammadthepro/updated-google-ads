"""Plain job functions (called by Celery tasks, the CLI, and TEST_MODE time-advance)."""
from __future__ import annotations

import logging

from sqlalchemy import select

from app.core import clock, tenancy
from app.db.session import session_scope
from app.models import Client, JobRun

log = logging.getLogger("gaa.jobs")


def _workspaces(feature: str | None) -> list[str]:
    """Active workspaces that have clients (and, for a plan-gated job, whose plan includes `feature`)."""
    from app.models import Workspace
    from app.services.saas import entitlements
    with session_scope() as db, tenancy.unscoped():
        ids = list(db.scalars(select(Workspace.id).where(Workspace.status == "ACTIVE",
                                                         Workspace.id.in_(select(Client.workspace_id).distinct())).order_by(Workspace.id)))
        platform = tenancy.platform_workspace_id(db)  # always runs: pre-SaaS data and platform-wide sweeps
        ids = [platform, *(w for w in ids if w != platform)]
        return [w for w in ids if not feature or entitlements.for_workspace(db, w).has(feature)]


def _run(job: str, fn, *, feature: str | None = None):
    """Run `fn(db)` once per workspace, each inside its own tenant scope and transaction; one workspace's failure never stops the rest."""
    with session_scope() as db:
        row = JobRun(job=job, status="RUNNING", started_at=clock.now())
        db.add(row)
        db.flush()
        rid = row.id
    results, errors = {}, {}
    try:
        workspaces = _workspaces(feature)
    except Exception as exc:  # noqa: BLE001
        log.exception("job %s could not list workspaces", job)
        workspaces, errors["*"] = [], f"{type(exc).__name__}: {str(exc)[:300]}"
    for wid in workspaces:
        try:
            with tenancy.scope(wid), session_scope() as db:
                out = fn(db)
            results[wid] = out if isinstance(out, (dict, list, int, float, str, type(None))) else str(out)[:500]
        except Exception as exc:  # noqa: BLE001 — failures are recorded and surface in the emergency brake
            log.exception("job %s failed for workspace %s", job, wid)
            errors[wid] = f"{type(exc).__name__}: {str(exc)[:300]}"
    status = "FAILED" if errors else "SUCCEEDED"
    err = "; ".join(f"{w}: {e}" for w, e in errors.items())[:1000]
    with session_scope() as db:
        row = db.get(JobRun, rid)
        row.status, row.error, row.finished_at = status, err, clock.now()
        merged = {}
        for wid, out in results.items():  # per-client results (keyed by client) merge across workspaces
            merged.update(out if isinstance(out, dict) else {wid: out})
        row.details = {**merged, **({"_errors": errors} if errors else {})}
    return {"job": job, "status": status, "error": err}


def daily_sync():
    from app.services import monitoring
    return _run("monitoring.daily_sync_all", monitoring.run_daily_all)


def audit_measurement():
    from app.services import monitoring
    return _run("measurement.audit_all", lambda db: {"businesses": monitoring.audit_measurement_all(db)})


def hourly_brake():
    from app.services import emergency
    return _run("emergency.hourly_check", lambda db: {"events": emergency.hourly_check(db)})


def optimize_all():
    from app.services import optimization
    return _run("optimization.run_all", lambda db: {c.name: optimization.run_for_client(db, c) for c in db.scalars(select(Client))},
                feature="optimization")


def insights_all():
    from app.services import performance_insights
    return _run("insights.run_all", performance_insights.run_all)


def recheck_fixes():
    from app.services import fixes_service
    return _run("fixes.recheck_measurable", lambda db: {"checked": fixes_service.recheck_measurable(db)})


def approvals_sweep():
    from app.services import approvals
    return _run("approvals.expiry_sweep", approvals.expiry_sweep)


def weekly_reports():
    from app.services import weekly_intelligence
    # once per client and completed reporting week (client day + timezone); safe to run every hour, after restarts, on two workers
    return _run("reporting.weekly_reviews", weekly_intelligence.run_scheduled)


def evaluate_predictions():
    from app.services import learning
    return _run("learning.evaluate_predictions", lambda db: {"evaluated": learning.evaluate_predictions(db)})


def run_daily_cycle() -> list[dict]:
    """One daily cycle: the same jobs Celery beat runs on a schedule."""
    out = [daily_sync(), audit_measurement(), optimize_all(), insights_all(), hourly_brake(), recheck_fixes(), approvals_sweep(), evaluate_predictions()]
    out.append(weekly_reports())  # idempotent: generates only the reports that are due
    return out
