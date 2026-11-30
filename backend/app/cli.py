"""Command line: python -m app.cli <command>

  purge-demo-data      list leftover demo/simulated data from older versions (add --apply to delete it)
  create-super-admin   EMAIL [NAME]
  daily-cycle          run one daily job cycle now
  docs-env             regenerate .env.example and docs/ENVIRONMENT_VARIABLES.md from the variable registry
  populate-env         fill blank .env values from the environment (names only): [--env-file PATH] [--dry-run]
  check-env            audit the environment/.env (never prints values): [--env-file PATH] [--file-only] [--json] [--brief] [--strict]
  website-preview      URL [--json] [--check [--expect-name NAME]]: run the onboarding website research on a live site and print
                       every field with its evidence. --check also runs the extraction acceptance checks (exit 1 on a failure).
                       Reads the site only; nothing is saved, no form is submitted.
  budget-breakdown     TASK_ID [--json]: the keyword-level budget calculation recomputed from the task's stored research and plan
                       (read-only; no provider is called): per keyword, per ad group, formulas, scenarios, current vs recommended.
  research-trace       TASK_ID [--json]: read-only end-to-end trace of a task's keyword research (business, advertiser, manager,
                       OAuth identity, API access level, Keyword Planner and DataForSEO requests/answers, metric mapping, persistence)
                       with the diagnosed cause(s) of missing metrics. Calls no provider.
  mcc-report           [--refresh] [--sync] [--json]: read-only MCC verification: every discovered advertiser account (linked or not),
                       its eligibility, sync outcome, GA4 and write state, plus checks (exit 1 on a failure). --refresh re-reads the
                       account hierarchy, --sync runs the read-only monitoring sync first. Never writes to Google Ads.
  kp-probe             CUSTOMER_ID "seed keyword" [--location geoTargetConstants/ID]: ONE read-only Keyword Planner request with
                       include_average_cpc; prints, per idea, whether Google returned average_cpc_micros (field presence), the bids and
                       the volume, then how many ideas carried an average CPC. Nothing is stored.
  db-status            [--json]: read-only database check: the configured database (password masked), whether it answers, the
                       migration revision against the code's head, pending migrations and tables without row-level security.
                       Exit 1 unless the database is reachable and at head. Changes nothing; `alembic upgrade head` migrates.
  sync-trace           CUSTOMER_ID [--json] [--twice]: run the read-only monitoring sync for ONE advertiser and print every step
                       (operation, rows read / stored / duplicates merged) and, for a failed step, Google's error code, message,
                       field path, request ID, resource and the GAQL query. --twice runs it again to prove it is repeatable.
                       Exit 1 unless the sync stored data (OK / NO_DATA / PARTIAL). Never writes to Google Ads.
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "docs-env":
        from app.core import env_docs
        print("wrote: " + ", ".join(env_docs.write_all()))
        return 0
    if cmd == "populate-env":
        from app.core import env_audit
        from app.core.config import REPO_ROOT
        path = argv[argv.index("--env-file") + 1] if "--env-file" in argv else str(REPO_ROOT / ".env")
        res = env_audit.populate(path, dry_run="--dry-run" in argv)
        print(env_audit.render_populate(res, path) + ("\n(dry run: nothing was written)" if "--dry-run" in argv else ""))
        return 0
    if cmd == "db-status":
        from app.core.config import get_settings
        from app.db import status
        from app.db.session import session_scope
        try:
            with session_scope() as db:
                rep = status.report(db, get_settings().DATABASE_URL)
        except Exception as exc:  # noqa: BLE001 - the class only, never the connection string
            rep = {"database": status.masked_url(get_settings().DATABASE_URL), "reachable": False, "error": type(exc).__name__}
        if "--json" in argv:
            print(json.dumps(rep, indent=2, default=str))
        else:
            sch = rep.get("schema") or {}
            print(f"Database:   {rep['database']}")
            print(f"Reachable:  {'yes (PostgreSQL ' + str(rep.get('server_version')) + ')' if rep['reachable'] else 'NO (' + rep.get('error', '?') + ')'}")
            if rep["reachable"]:
                print(f"Migrations: {sch.get('state')} (database {sch.get('current') or 'none'}, code {sch.get('head')})")
                if sch.get("pending"):
                    print(f"Pending:    {', '.join(sch['pending'])}  → run `alembic upgrade head` (additive; review first on a production database)")
                print(f"Tables:     {rep.get('tables')}")
                print(f"RLS:        {'every table' if not rep.get('rls_missing') else 'MISSING on ' + ', '.join(rep['rls_missing'])}")
        return 0 if rep["reachable"] and (rep.get("schema") or {}).get("state") == "ok" else 1
    if cmd == "check-env":  # no database or logging needed
        from app.core import env_audit
        path = argv[argv.index("--env-file") + 1] if "--env-file" in argv else None
        return env_audit.run(path, as_json="--json" in argv, brief="--brief" in argv, strict="--strict" in argv, file_only="--file-only" in argv)
    from app.core.logging import configure_logging
    configure_logging("WARNING")
    if cmd == "purge-demo-data":
        from app.db.session import session_scope
        from app.services import demo_purge
        with session_scope() as db:
            print(json.dumps(demo_purge.purge(db, apply="--apply" in argv), indent=2, default=str))
        if "--apply" not in argv:
            print("(dry run: nothing was changed; re-run with --apply to delete the listed demo data)")
    elif cmd == "create-super-admin":
        from sqlalchemy import select
        from app.db.session import session_scope
        from app.models import Role, User
        email = argv[1].lower()
        with session_scope() as db:
            u = db.scalar(select(User).where(User.email == email))
            if u:
                u.role, u.is_active = Role.SUPER_ADMIN, True
            else:
                db.add(User(email=email, name=argv[2] if len(argv) > 2 else "", role=Role.SUPER_ADMIN, is_bootstrap_admin=True))
        print(f"Super Admin ready: {email}")
    elif cmd == "website-preview":
        from app.services import onboarding
        fields, log = onboarding.research(argv[1])
        checks = None
        if "--check" in argv:
            from app.services import website_intelligence as wi
            expect = argv[argv.index("--expect-name") + 1] if "--expect-name" in argv else ""
            checks = wi.acceptance_checks(fields, log, expect_name=expect)
        if "--json" in argv:
            print(json.dumps({"fields": fields, "research": log, **({"checks": checks} if checks is not None else {})}, indent=2, default=str))
            return 0 if checks is None or all(c["ok"] for c in checks) else 1
        print(f"Pages read: {len(log.get('pages_read') or [])}")
        for n in log.get("notes") or []:
            print(f"  note: {n}")
        for k in onboarding.FIELDS:
            r = fields.get(k) or {}
            if "items" in r:
                print(f"{k}:")
                for i in r["items"]:
                    extra = " ".join(f"{x}={i[x]}" for x in ("group", "kind", "type", "role") if i.get(x))
                    print(f"  - {i['value']}  [{i['status']}; {i['source']}{'; ' + extra if extra else ''}]")
            else:
                print(f"{k}: {r.get('value')}  [{r.get('status')}; {r.get('method', '')}; confidence {r.get('confidence', '')}]"
                      + (f"  conflicts: {r['conflicts']}" if r.get("conflicts") else "") + (f"\n    {r['note']}" if r.get("note") else ""))
        intel = log.get("intelligence") or {}
        print("rejected as services:", ", ".join(f"{x['label']} ({x['reason']})" for x in intel.get("rejected_services", [])) or "none")
        print("conflicts:", "; ".join(c["message"] for c in intel.get("conflicts", [])) or "none")
        print("places (not all are targets):", ", ".join(f"{g['label']} [{g['type']}, {g['role']}]" for g in intel.get("geography", [])) or "none")
        if checks is not None:
            print("\nAcceptance checks:")
            for c in checks:
                print(f"  {'PASS' if c['ok'] else 'FAIL'}  {c['check']}" + (f"  — {c['detail']}" if c["detail"] else ""))
            failed = sum(1 for c in checks if not c["ok"])
            print(f"{len(checks) - failed} passed, {failed} failed")
            return 1 if failed else 0
    elif cmd == "budget-breakdown":
        from app.db.session import session_scope
        from app.models import Task
        from app.services import tasks_service
        with session_scope() as db:
            out = tasks_service.budget_breakdown(db, db.get(Task, argv[1]))
            db.rollback()
        if "--json" in argv:
            print(json.dumps(out, indent=2, default=str))
            return 0
        b = out["breakdown"]
        print(f"Plan v{out['plan_version']} · {out['forecast_headline']} · recommended ${out['recommended_monthly_budget'] or 0:,.0f}/month "
              f"(${out['recommended_daily_budget'] or 0:,.2f}/day) · current {('$%s' % format(out['current_budget'], ',.0f')) if out['current_budget'] else 'none'}")
        print(f"Average planning CPC: {out['average_cpc']} ({out['average_cpc_basis']})")
        print("\nKeywords:")
        for k in b["keywords"]:
            print(f"  {k['keyword'][:40]:40} {k['ad_group'][:20]:20} vol={k['avg_monthly_searches']} bids={k['low_top_of_page_bid']}-{k['high_top_of_page_bid']} "
                  f"plan_cpc={k['planning_cpc']} clicks={k['forecast_clicks']} spend={k['spend_contribution']} "
                  f"{'in model' if k['included'] else 'excluded: ' + str(k['excluded_reason'])}  [{k['metric_source']} {str(k['retrieved_at'] or '')[:10]}]")
        print("\nAd groups:")
        for g in b["ad_groups"]:
            print(f"  {g['ad_group']}: {g['keywords_in_model']}/{g['selected_keywords']} keywords in model, demand {g['search_demand']}, "
                  f"CPC {g['planning_cpc_range']}, allocation {g['allocation_percent']}% ({g['allocation_basis']}), leads {g['expected_leads']}, CPL {g['expected_cpl']}")
        print("\nFormulas:")
        for f_ in b["formulas"]:
            print(f"  - {f_}")
        print("\nScenarios:", json.dumps(b["scenarios"]))
        if b["vs_current"]:
            print("\nWhy:", b["vs_current"]["explanation"])
        return 0
    elif cmd == "research-trace":
        from app.db.session import session_scope
        from app.services import research_trace
        with session_scope() as db:
            tr = research_trace.trace(db, argv[1])
        if "--json" in argv:
            print(json.dumps(tr, indent=2, default=str))
            return 0
        for st in tr["steps"]:
            print(f"[{st['state'].upper():7}] {st['step']}: {st['detail']}")
            for k, v in st["evidence"].items():
                if v not in (None, "", [], {}) and k != "events":
                    print(f"           {k}: {json.dumps(v, default=str)[:400]}")
            for e in (st["evidence"].get("events") or [])[:8]:
                print(f"           event {e['at'][:19]} {e['level']}: {e['title'][:200]}")
        print("\nDiagnosis:" if tr["diagnosis"] else "\nDiagnosis: no problem found in the stored records")
        for d in tr["diagnosis"]:
            print(f"  - {d['message']}")
        return 0
    elif cmd == "mcc-report":
        from app.db.session import session_scope
        from app.services import mcc_verification
        with session_scope() as db:
            rep = mcc_verification.report(db, refresh="--refresh" in argv, sync="--sync" in argv)
        failed = [c for c in rep["checks"] if not c["ok"]]
        if "--json" in argv:
            print(json.dumps(rep, indent=2, default=str))
            return 1 if failed else 0
        m = rep["manager"]
        print(f"Manager: {m['name'] or '-'} ({m['customer_id'] or 'none'})")
        if rep["sync"]:
            print(f"Sync: {rep['sync']}")
        print(f"{'customer_id':<12} {'lvl':<3} {'status':<10} {'client':<7} {'eligible':<8} {'sync':<14} {'cur':<4} {'ga4':<12} {'writes':<6} name / reason")
        for r in rep["accounts"]:
            if r["manager"]:
                print(f"{r['customer_id']:<12} {r['level']:<3} {r['status']:<10} {'MANAGER':<7} {'-':<8} {'-':<14} {'':<4} {'':<12} {'':<6} {r['name']}")
                continue
            print(f"{r['customer_id']:<12} {r['level']:<3} {r['status']:<10} {'linked' if r['linked_client'] else 'no':<7} {'yes' if r['eligible'] else 'no':<8} "
                  f"{r['sync_status']:<14} {r['currency']:<4} {r['ga4'] or '-':<12} {'YES' if r['writes_allowed'] else 'no':<6} {r['name']}"
                  + (f"  [{r['reason']}]" if r["reason"] else "") + (f"  [{r['sync_error']}]" if r["sync_error"] else ""))
        print(f"\nCounts: {rep['counts']}")
        print("\nChecks:")
        for c in rep["checks"]:
            print(f"  {'PASS' if c['ok'] else 'FAIL'}  {c['check']}  — {c['detail']}")
        print(f"{len(rep['checks']) - len(failed)} passed, {len(failed)} failed")
        return 1 if failed else 0
    elif cmd == "kp-probe":
        if len(argv) < 3:
            print('usage: kp-probe CUSTOMER_ID "seed keyword" [--location geoTargetConstants/ID]')
            return 1
        from app.adapters import registry
        loc = argv[argv.index("--location") + 1] if "--location" in argv else None
        kw = registry.get("keyword_research")
        rows = kw.generate_ideas(argv[1].replace("-", ""), [argv[2]], location_ids=[loc] if loc else None)
        n = sum(1 for r in rows if r.get("average_cpc_micros"))
        print(f"{'keyword':<45} {'volume':>9} {'avg CPC (historical)':>21} {'top-of-page bids':>20}")
        for r in rows[:40]:
            bids = (f"${(r.get('low_top_of_page_bid_micros') or 0) / 1e6:.2f}-${r['high_top_of_page_bid_micros'] / 1e6:.2f}"
                    if r.get("high_top_of_page_bid_micros") else "not returned")
            print(f"{r['keyword'][:45]:<45} {r.get('avg_monthly_searches') if r.get('avg_monthly_searches') is not None else '-':>9} "
                  f"{('$%.2f' % r['cpc']) if r.get('cpc') is not None else 'NOT RETURNED':>21} {bids:>20}")
        print(f"\nGoogle returned average_cpc_micros for {n} of {len(rows)} idea(s) (requested with include_average_cpc=True; "
              f"location {loc or 'geoTargetConstants/2840'}).")
        return 0
    elif cmd == "sync-trace":
        if len(argv) < 2:
            print("usage: sync-trace CUSTOMER_ID [--json] [--twice]")
            return 1
        from app.db.session import session_scope
        from app.models import GoogleAdsAccount
        from app.services import account_monitoring, monitoring
        from sqlalchemy import select
        cid = argv[1].replace("-", "")
        outs = []
        for _ in range(2 if "--twice" in argv else 1):
            with session_scope() as db:
                a = db.scalar(select(GoogleAdsAccount).where(GoogleAdsAccount.customer_id == cid))
                if a is None:
                    print(f"No Google Ads account {cid} in this database (refresh the MCC hierarchy first).")
                    return 1
                res = account_monitoring.sync_account(db, a)
                db.commit()
                outs.append({"status": res["status"], "error": res.get("error"), "trace": monitoring.last_sync_trace(db, a)})
        if "--json" in argv:
            print(json.dumps(outs, indent=2, default=str))
        for i, o in enumerate(outs, 1):
            if "--json" in argv:
                break
            t = o["trace"] or {}
            print(f"Run {i}: {o['status']}" + (f" — {o['error']}" if o["error"] else "") + (f"  window {t.get('window')}" if t.get("window") else ""))
            for op in t.get("operations", []):
                extra = "".join(f" {k}={op[k]}" for k in ("rows", "unique", "stored", "duplicates_merged") if op.get(k) is not None)
                print(f"  [{op['status']:<10}] {op['operation']}{extra}")
                if op["status"] == "failed":
                    for k in ("code", "kind", "request_id", "grpc_status", "customer_id", "login_customer_id", "resource", "query", "error"):
                        if op.get(k):
                            print(f"      {k}: {op[k]}")
                    for e in op.get("google_errors") or []:
                        print(f"      google: {e.get('code')} — {e.get('message')}" + (f" [field {e['field_path']}]" if e.get("field_path") else ""))
        return 0 if all(o["status"] in ("OK", "NO_DATA", "PARTIAL") for o in outs) else 1
    elif cmd == "daily-cycle":
        from app.workers import jobs
        print(json.dumps(jobs.run_daily_cycle(), default=str))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
