"""Fixes from a sign-up-to-draft walk-through as an ordinary customer: the agent understands "build a Search campaign" without the AI,
joins research that a new client already started instead of failing, drafting repairs what code can repair instead of spending AI
retries, and a customer is told what they can do when no AI model is on their plan."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core import tenancy
from app.core.errors import IntegrationNotConfigured
from app.db.session import session_scope
from app.models import AuditReport, Business, Client
from app.services import agent_service as agent
from app.services import ai_roles, audit_report, drafting
from app.services.saas import ai_catalog
from tests.conftest import ADMIN, Api
from tests.integration.test_intake_v2 import _fixture_client
from tests.integration.test_saas import _customer


@pytest.mark.parametrize("text", ["Build a new Search campaign for this client, ready for my approval.",
                                  "Set up a Google Ads campaign for them", "create a new campaign",
                                  "Create a Google Ads search campaign for Parker & Sons in Phoenix. Budget is $1500 per month."])
def test_rules_read_a_request_to_build_a_campaign_as_a_draft_request(text):
    scores = agent.score_intents(text)
    assert scores and scores[0][0] == "create_draft"


def _group(name: str, headlines: list[str], descriptions: list[str] | None = None):
    return SimpleNamespace(name=name, ads=[{"headlines": headlines, "descriptions": descriptions or ["Licensed local team.", "Upfront pricing."]}])


def test_a_phone_number_that_code_can_remove_does_not_cost_an_ai_retry():
    repairable = _group("A", ["Call 602-344-9027 today for a quote", "Fast Local Plumbers", "Licensed Pros"])
    assert drafting.phone_unfixable([repairable]) == []
    bare = _group("A", ["Call (602) 344-9027", "Fast Local Plumbers", "Licensed Pros"])  # nothing left: the ad would keep 2 headlines
    errs = drafting.phone_unfixable([bare])
    assert len(errs) == 1 and "Call (602) 344-9027" in errs[0]
    spare = _group("A", ["Call (602) 344-9027", "Fast Local Plumbers", "Licensed Pros", "Same Day Service"])  # 3 remain: fine
    assert drafting.phone_unfixable([spare]) == []


def test_extra_or_repeated_ad_groups_are_dropped_and_only_a_missing_one_is_an_error():
    want = [SimpleNamespace(name="Garage Renovation")]
    check = drafting._batch_check(want)
    first, again, other = (_group("Garage Renovation", ["Garage Remodels", "Local Builders", "Free Estimates"]),
                           _group("Garage Renovation", ["Second Copy", "Local Builders", "Free Estimates"]),
                           _group("Air Quality", ["Clean Air", "Local Experts", "Free Estimates"]))
    assert check(SimpleNamespace(ad_groups=[first, again, other])) == []
    kept = drafting._only([first, again, other], ["Garage Renovation"])
    assert kept == [first]  # the first answer for a name wins
    errs = check(SimpleNamespace(ad_groups=[other]))
    assert errs and "missing: Garage Renovation" in errs[0]


def test_the_agent_joins_research_already_running_for_the_business_instead_of_failing(monkeypatch):
    api = Api(ADMIN)
    cid, bid = _fixture_client(api, "Join Running Research Co")
    with session_scope() as db:  # the analysis a new client starts, still running when the user asks the agent
        running = audit_report.start(db, db.get(Business, bid), db.get(Client, cid), None).id
    waited = []

    def finish_it(_seconds):
        waited.append(_seconds)
        audit_report.run(running)
    monkeypatch.setattr(agent.time, "sleep", finish_it)
    conv = api.post("/agent/conversations", {"client_id": cid}).json()["id"]
    r = api.post(f"/agent/conversations/{conv}/messages?sync=true", {"text": "audit"})
    assert r.status_code == 200, r.text
    run = list(r.json()["runs"].values())[-1]
    assert run["status"] in ("COMPLETED", "COMPLETED_WITH_BLOCKERS"), run.get("error")
    assert waited  # it waited for the running research
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(AuditReport).where(AuditReport.business_id == bid)) == 1  # not started twice


def test_a_customer_without_an_ai_model_is_told_what_to_do_not_sent_to_the_integrations_page(monkeypatch):
    _, wid = _customer()
    monkeypatch.setattr(ai_catalog, "resolve_for_workspace", lambda _wid: {
        "role": "main", "configured": False, "enabled": False, "reason": "No AI model is available on your plan yet; contact support"})
    with tenancy.scope(wid), pytest.raises(IntegrationNotConfigured) as exc:
        ai_roles.build_provider("main")
    assert exc.value.message == "No AI model is available on your plan yet; contact support."
    assert "Integrations page" not in exc.value.message and exc.value.details["path"] == "/ai-model"


def test_a_dns_hiccup_is_retried_and_only_a_lasting_failure_blocks_the_page(monkeypatch):
    import socket

    from app.adapters import crawler
    monkeypatch.setattr(crawler.time, "sleep", lambda _s: None)
    calls = []

    def flaky(host, port):
        calls.append(host)
        if len(calls) == 1:
            raise socket.gaierror(-3, "Temporary failure in name resolution")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))]
    crawler.check_url_safe("https://www.example.com/page", resolver=flaky)  # recovered on the second attempt
    assert len(calls) == 2

    def down(host, port):
        raise socket.gaierror(-2, "Name or service not known")
    with pytest.raises(crawler.SSRFBlocked, match="DNS resolution failed for www.example.com"):
        crawler.check_url_safe("https://www.example.com/page", resolver=down)
