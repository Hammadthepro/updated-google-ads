"""The final budget recommendation is produced AFTER drafting, from the keywords selected into the draft, and a team decision continues
from the budget analysis with the same draft (no second AI draft)."""
from __future__ import annotations

from app.db.session import session_scope
from app.models import AIRun, CampaignPlan, FeasibilityResult
from tests.conftest import ADMIN, Api, inject
from tests.integration.test_intake_budget_targets import _setup

STEP = "Budget analysis (after drafting)"


def _drafts(task_id):
    with session_scope() as db:
        return db.query(AIRun).filter(AIRun.task_id == task_id, AIRun.purpose.like("DRAFT%")).count()


def test_budget_is_recommended_after_the_draft_from_its_selected_keywords():
    admin = Api(ADMIN)
    c, b = _setup(admin)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"weekly_target": 2, "services": ["Drain Cleaning"]}}).json()
    assert t["status"] in ("AWAITING_APPROVAL", "VALIDATION_FAILED", "AWAITING_BUDGET_DECISION"), (t["status"], t["error"])
    names = [s["name"] for s in t["steps"]]
    assert names.index("Keyword research") < names.index("AI draft") < names.index(STEP)
    if "AI challenger" in names:
        assert names.index(STEP) < names.index("AI challenger")
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        plan = db.get(CampaignPlan, t["plan_id"])
        an = fr.summary["post_draft"]
        drafted = {k["text"] for g in plan.draft["ad_groups"] for k in g["keywords"]}
    assert an["stage"] == "post_draft" and {r["keyword"] for r in an["keywords"]} == drafted  # exactly the drafted keywords
    for r in an["keywords"]:  # provenance per keyword; unmeasured stays unmeasured
        assert "metric_source" in r and (r["measured"] or r["avg_monthly_searches"] is None)
    assert an["disclaimer"].endswith("not guaranteed.") and an["confidence"] in ("low", "medium", "high")
    assert t["fields"]["budget_source"].startswith("recommended_after_draft")
    if an["recommended_monthly_budget"]:
        assert t["fields"]["monthly_budget"] == an["recommended_monthly_budget"]
    if t["approval_id"]:
        appr = admin.get(f"/approvals/{t['approval_id']}").json()
        assert appr["context"]["budget_recommendation"]["stage"] == "post_draft"


def _measured_cpc(monkeypatch, value=6.0):
    """The mock keyword research returns no CPC or bid for these keywords; a forecast (and so a budget decision) needs CPC evidence, never
    a default CPC (Software Pro regression). This stands in for a keyword source that measured a CPC."""
    from app.services import budget_analysis
    monkeypatch.setattr(budget_analysis, "keyword_cpc", lambda row: (value, "measured_cpc") if row else (None, "not_measured"))


def test_without_cpc_evidence_a_supplied_budget_gets_no_default_cpc_forecast():
    # the targeted measurement is attempted, and Google returns nothing for the shortlisted / drafted keywords
    inject("keyword_research", "empty", method="historical_metrics", times=-1)
    admin = Api(ADMIN)
    c, b = _setup(admin)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"monthly_budget": 600, "weekly_target": 40, "services": ["Drain Cleaning"],
                                                   "clarifications": {"IMPLAUSIBLE_CPL": "Client confirmed: low-ticket service with cheap clicks"}}}).json()
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        assert fr.status == "INSUFFICIENT_DATA" and fr.inputs["basis"] == "no_cpc_evidence" and fr.inputs["cpc_range"] is None
        assert fr.summary["expected_weekly_conversions"] is None and fr.summary["recommended_monthly_budget"] is None
        assert fr.summary["post_draft"]["forecast_status"] == "unavailable"  # the workflow and the breakdown agree
    bd = admin.get(f"/tasks/{t['id']}/budget-breakdown").json()
    assert bd["forecast_status"] == "unavailable" and bd["recommended_monthly_budget"] is None


def test_the_team_budget_is_kept_and_a_higher_budget_is_only_an_option(monkeypatch):
    """Team budget $600, goal 40/week: the forecast is far below the goal. The plan is still built within $600 (no forced decision, no
    automatic raise); the higher budget is an optional scenario; only an authorized person's plan edit changes the budget."""
    _measured_cpc(monkeypatch)
    admin = Api(ADMIN)
    c, b = _setup(admin)
    t = admin.post("/tasks?sync=true", {"task_type": "BUILD_CAMPAIGN", "client_id": c, "business_id": b,
                                        "fields": {"monthly_budget": 600, "weekly_target": 40, "services": ["Drain Cleaning"],
                                                   "clarifications": {"IMPLAUSIBLE_CPL": "Client confirmed: low-ticket service with cheap clicks"}}}).json()
    assert t["status"] in ("AWAITING_APPROVAL", "VALIDATION_FAILED"), (t["status"], t["error"])  # never AWAITING_BUDGET_DECISION
    assert t["fields"]["monthly_budget"] == 600  # the team's budget, unchanged
    with session_scope() as db:
        fr = db.query(FeasibilityResult).filter(FeasibilityResult.task_id == t["id"]).order_by(FeasibilityResult.created_at.desc()).first()
        bd = fr.summary["post_draft"]["breakdown"]
    w = bd["within_budget"]
    assert w["monthly_budget"] == 600 and w["leads_per_week"]["base"] < 40 and w["diagnosis"]
    if not w["demand_spend_available"]:  # the mock research has no measured volume: said plainly, no invented leads
        assert any("Insufficient evidence" in x for x in w["diagnosis"]) and w["leads_per_week"]["base"] == 0
    if bd["higher_budget"]:
        assert bd["higher_budget"]["requires_team_approval"] is True and bd["higher_budget"]["monthly_budget"] > 600
    assert bd["calculation_version"]
    api = admin.get(f"/tasks/{t['id']}/budget-breakdown").json()  # the report / decision screen use the same versioned calculation
    assert api["calculation_version"] == fr.summary["post_draft"]["calculation_version"] and api["reconciliation"]["same"] is True
    if t.get("approval_id"):  # the team (and only the team) may raise it: a plan edit = a new version that needs approval again
        r = admin.post(f"/approvals/{t['approval_id']}/plan-edit", {"edits": [{"op": "set_budget", "monthly_budget": 3000}], "note": "Client agreed"})
        assert r.status_code == 200, r.text
        assert admin.get(f"/tasks/{t['id']}").json()["fields"]["monthly_budget"] == 3000

