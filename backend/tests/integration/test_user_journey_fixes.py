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


def test_a_catalogue_model_added_before_the_model_list_was_read_gets_its_reasoning_metadata(monkeypatch):
    """A catalogue model saved with empty metadata had no reasoning cap: the free model spent 4k-8k output tokens thinking and the
    campaign plan was cut off on every attempt, for customers only (the platform role config had the metadata)."""
    import uuid

    from app.adapters.ads_oauth import encrypt_token
    from app.adapters.ai import providers as P
    from app.models import AIModel, AIProvider, User
    from app.services.saas import ai_catalog_admin

    name = f"vendor/thinker-{uuid.uuid4().hex[:8]}:free"
    listing = [P.ModelInfo(id=name, name="Thinker", max_output=32000, capabilities={"reasoning": True, "structured_output": True})]
    calls = []
    monkeypatch.setattr(P, "list_models", lambda provider, key, **kw: calls.append(provider) or listing)
    with session_scope() as db:
        admin = db.scalar(select(User).where(User.email == ADMIN))
        p = db.scalar(select(AIProvider).where(AIProvider.provider == "openrouter"))
        if p is None:
            p = AIProvider(provider="openrouter", label="OpenRouter")
            db.add(p)
        saved = (p.secrets_ciphertext or "", p.models_cache or [])
        p.secrets_ciphertext, p.models_cache = encrypt_token("sk-or-test"), []
        db.flush()
        # adding by id with an unread list: the list is read once and the model gets its metadata
        ai_catalog_admin.save_model(db, admin, {"provider_id": p.id, "model": name, "display_name": "Thinker"})
        m = db.scalar(select(AIModel).where(AIModel.model == name))
        assert calls == ["openrouter"] and m.model_meta["capabilities"]["reasoning"] is True and m.max_output_tokens == 32000
        assert P.build("openrouter", "k", name, model_meta=m.model_meta).reasoning()  # so the adapter caps the hidden reasoning
        # a model already saved without metadata is filled in when the list is refreshed
        m.model_meta, m.max_output_tokens = {}, None
        ai_catalog_admin.discover_models(db, admin, p.id)
        assert m.model_meta["capabilities"]["reasoning"] is True and m.max_output_tokens == 32000
        db.delete(m)
        p.secrets_ciphertext, p.models_cache = saved


def test_only_a_successful_ai_run_counts_against_the_plan_allowance():
    """Owner's rule: failed or rejected AI attempts give their run back; their tokens still count (they were spent)."""
    import uuid

    from app.adapters.ai import RawCompletion
    from app.services import ai_service
    from app.services.saas import entitlements, usage
    from tests.integration.test_token_budget import Budgeted

    _, wid = _customer()
    p = Budgeted()
    p.hooks["EXPLAIN"] = lambda u, n: RawCompletion(text="not json", model="m", tokens_in=10, tokens_out=5, finish_reason="stop") if n == 1 else None
    with tenancy.scope(wid), session_scope() as db:
        ent = entitlements.current(db)
        ai_service.generate(db, "EXPLAIN", {"headline": f"retry-then-ok {uuid.uuid4().hex}", "facts": {}}, provider=p)
        assert len(p.sent) == 2 and usage.used(db, wid, "ai_runs", ent.period_key) == 1
        assert usage.used(db, wid, "tokens", ent.period_key) > 0  # the failed attempt's tokens are still recorded

        p.sent.clear()
        p.hooks["EXPLAIN"] = lambda u, n: RawCompletion(text="not json", model="m", tokens_out=5, finish_reason="stop")
        with pytest.raises(ai_service.AIOutputInvalid):
            ai_service.generate(db, "EXPLAIN", {"headline": f"always bad {uuid.uuid4().hex}", "facts": {}}, provider=p)
        assert len(p.sent) == 2 and usage.used(db, wid, "ai_runs", ent.period_key) == 1  # nothing added for two failed attempts


def test_the_hourly_emergency_check_skips_a_workspace_without_google_ads_instead_of_failing(monkeypatch):
    """Found in the worker log: every new customer workspace (no Google Ads connected yet) logged a failed job with a traceback each hour."""
    import uuid

    from app.adapters import registry
    from app.models import GoogleAdsAccount
    from app.services import emergency

    _, wid = _customer()
    asked: list[str] = []

    def not_connected(name):
        asked.append(name)
        raise IntegrationNotConfigured(name, "Google Ads API")
    monkeypatch.setattr(registry, "get", not_connected)
    with tenancy.scope(wid), session_scope() as db:
        assert emergency.hourly_check(db) == [] and asked == []  # no accounts: the connection is not even asked for

        client = Client(name="Hourly check client")
        db.add(client)
        db.flush()
        # not ENABLED, so other tests that pick "any enabled account" never land on this customer-workspace row
        acct = GoogleAdsAccount(customer_id=str(uuid.uuid4().int)[:10], descriptive_name="Disconnected", is_manager=False, status="CANCELED", client_id=client.id)
        db.add(acct)
        db.flush()
        out = emergency.hourly_check(db)
        assert len(out) == 1 and "not connected" in out[0]["skipped"]
        db.delete(acct)
