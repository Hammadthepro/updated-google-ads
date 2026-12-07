"""The Main AI role (OpenRouter only): encrypted keys that never leave the server, masking, revocation, a passing test turning the role on,
workspace isolation, permissions, and routing of every AI call through the role."""
from __future__ import annotations

import httpx
import pytest

from app.adapters import registry
from app.adapters.ads_oauth import decrypt_token
from app.core import tenancy
from app.core.errors import IntegrationNotConfigured, NotFound, ValidationFailed
from app.db.session import session_scope
from app.models import AIRoleConfig, AIRun, User, Workspace
from app.services import ai_roles, ai_service, integrations_service as svc
from tests.conftest import ANALYST, SUPER, Api
from tests.fakes.ai import MockAIProvider

KEY = "sk-proj-abcdefghijklmnop1234"


@pytest.fixture
def ws():
    """The platform workspace, whose AI roles are the company's own (customer workspaces use the central catalogue), cleaned per test."""
    def clean():
        with session_scope() as db:
            db.query(AIRoleConfig).filter(AIRoleConfig.workspace_id == wid).delete()
        ai_roles.invalidate()
    with session_scope() as db:
        wid = tenancy.platform_workspace_id(db)
    clean()
    with svc.use_workspace(wid):
        yield wid
    clean()


def _user(db, email=SUPER):
    with tenancy.unscoped():
        return db.query(User).filter(User.email == email).one()


def _http(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_key_is_encrypted_at_rest_masked_and_never_returned(ws):
    with session_scope() as db:
        row = ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY, "enabled": True}, _user(db))
        assert row.secrets_ciphertext and KEY not in row.secrets_ciphertext and decrypt_token(row.secrets_ciphertext) == KEY
        out = ai_roles.overview(db)
    text = str(out)
    assert KEY not in text and out["roles"]["main"]["key"] == {"present": True, "source": "saved", "fingerprint": row.key_fingerprint,
                                                                 "unreadable": False}
    assert KEY[-4:] not in row.key_fingerprint  # a hash prefix, not a slice of the key
    v = ai_roles.resolve("main")
    assert v["configured"] and v["api_key"] == KEY  # server side only


def test_only_openrouter_can_be_saved_and_a_key_can_be_revoked(ws):
    with session_scope() as db:
        u = _user(db)
        for other in ("openai", "groq", "anthropic", "gemini", "mistral", "deepseek", "xai"):
            with pytest.raises(ValidationFailed):
                ai_roles.save(db, "main", {"provider": other, "model": "m", "api_key": KEY}, u)
        with pytest.raises(ValidationFailed):
            ai_roles.save(db, "main", {"enabled": True}, u)  # cannot turn on without a key
        with pytest.raises(NotFound):
            ai_roles.save(db, "challenger", {"provider": "openrouter", "model": "a/b", "api_key": KEY}, u)  # there is only the Main AI
        ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY, "enabled": True}, u)
        row = ai_roles.revoke(db, "main", u)
        assert row.secrets_ciphertext == "" and not row.enabled
    with pytest.raises(IntegrationNotConfigured):
        ai_roles.build_provider("main")


def test_a_legacy_row_of_another_provider_is_reported_unsupported_until_saved_with_openrouter(ws):
    with session_scope() as db:
        db.add(AIRoleConfig(workspace_id=ws, role="main", provider="groq", model="llama-x", enabled=True, credential_ref="integration:groq",
                            model_meta={}, models_cache=[], last_test_steps=[], pricing={}))
    ai_roles.invalidate()
    v = ai_roles.resolve("main")
    assert v["configured"] is False and "no longer supported" in v["reason"] and "OpenRouter" in v["reason"]
    with pytest.raises(IntegrationNotConfigured):
        ai_roles.build_provider("main")
    with session_scope() as db:
        assert list(ai_roles.overview(db)["roles"]) == ["main"] and [p["key"] for p in ai_roles.overview(db)["providers"]] == ["openrouter"]
        row = ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY, "enabled": True}, _user(db))
        assert row.provider == "openrouter" and row.credential_ref == ""
    ai_roles.invalidate()
    assert ai_roles.resolve("main")["configured"] is True and type(ai_roles.build_provider("main")).__name__ == "OpenRouterProvider"


def test_customer_workspaces_never_see_the_platform_roles_or_keys(ws):
    with session_scope() as db:
        ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY, "enabled": True}, _user(db))
    import uuid
    with session_scope() as db:
        other = Workspace(name="Other team", slug=f"ai-{uuid.uuid4().hex[:10]}")
        db.add(other)
        db.flush()
        oid = other.id
    with svc.use_workspace(oid):
        ai_roles.invalidate()
        assert ai_roles.resolve("main")["configured"] is False  # routed to the catalogue, which offers this workspace no model yet
        assert KEY not in str(ai_roles.resolve("main"))
    ai_roles.invalidate()
    assert ai_roles.resolve("main")["configured"] is True


def test_only_integration_managers_can_change_roles_and_no_response_contains_a_key():
    r = Api(ANALYST).put("/ai/roles/main", {"provider": "openrouter", "model": "x", "api_key": KEY})
    assert r.status_code == 403
    assert Api(ANALYST).get("/ai/roles").status_code == 200
    assert Api(ANALYST).get("/ai/usage").status_code == 403
    sup = Api(SUPER)
    r = sup.put("/ai/roles/main", {"provider": "openrouter", "model": "a/b", "api_key": "sk-or-secretkey12345678", "enabled": False})
    assert r.status_code == 200 and "sk-or-secretkey" not in r.text and r.json()["key"]["present"] is True
    assert "sk-or-secretkey" not in sup.get("/ai/roles").text and list(sup.get("/ai/roles").json()["roles"]) == ["main"]
    assert sup.put("/ai/roles/challenger", {"provider": "openrouter", "model": "a/b"}).status_code == 404
    assert sup.put("/ai/roles/main", {"provider": "groq", "model": "x", "api_key": "gsk_wrongprovider12345"}).status_code == 422
    sup.post("/ai/roles/main/revoke")


def test_connection_test_and_discovery_tell_a_bad_key_from_an_outage(ws):
    def ok(req):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "a/b"}, {"id": "img/gen", "architecture": {"output_modalities": ["image"]}}]})
        if req.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"label": "k"}})
        return httpx.Response(200, json={"model": "a/b", "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
    with session_scope() as db:
        u = _user(db)
        ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY}, u)
        found = ai_roles.discover(db, "main", {}, http=_http(ok))
        assert [m["id"] for m in found["models"]] == ["a/b"] and found["hidden"][0]["id"] == "img/gen"
        res = ai_roles.test(db, "main", {}, u, http=_http(ok))
        assert res["ok"] and res["recorded"] and res["steps"][1]["json"] is True
        assert ai_roles._row(db, "main").status == "CONNECTED"
        bad = ai_roles.test(db, "main", {"api_key": "sk-or-wrongwrongwrong"}, u,
                            http=_http(lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key"}})))
        assert not bad["ok"] and bad["error"]["kind"] == "auth_failure" and bad["recorded"] is False
        assert ai_roles._row(db, "main").status == "CONNECTED"  # testing an unsaved key never changes the saved status
        down = ai_roles.discover(db, "main", {"refresh": True}, http=_http(lambda r: httpx.Response(503, text="x")))
        assert down["error"]["kind"] == "outage" and down["manual_entry"] is True
        manual = ai_roles.test(db, "main", {"model": "not-a-model"}, u,
                               http=_http(lambda r: ok(r) if r.url.path.endswith(("/models", "/key")) else httpx.Response(404, json={"error": {"message": "The model `not-a-model` does not exist", "code": "model_not_found"}})))
        assert manual["error"]["kind"] == "unsupported_model"


def test_a_passing_test_turns_the_role_on_and_a_disabled_role_never_reads_connected(ws):
    def ok(req):
        if req.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"label": "k"}})
        return httpx.Response(200, json={"model": "a/b", "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
    with session_scope() as db:
        u = _user(db)
        row = ai_roles.save(db, "main", {"provider": "openrouter", "model": "a/b", "api_key": KEY}, u)
        assert row.enabled is False and ai_roles.serialize(db, row, "main")["status"] == "UNTESTED"
        failed = ai_roles.test(db, "main", {}, u, http=_http(lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key"}})))
        assert not failed["ok"] and row.enabled is False  # a failing test never turns it on
        assert ai_roles.test(db, "main", {}, u, http=_http(ok))["ok"]
        assert row.enabled is True and ai_roles.serialize(db, row, "main")["status"] == "CONNECTED"
        ai_roles.save(db, "main", {"enabled": False}, u)  # switched off on purpose: no longer shown as connected
        assert ai_roles.serialize(db, row, "main")["status"] == "DISABLED"
    ai_roles.invalidate()
    assert ai_roles.resolve("main")["enabled"] is False


def test_every_ai_call_is_routed_through_the_main_ai_and_recorded(ws):
    registry.override("ai", MockAIProvider())
    with session_scope() as db:
        _, run = ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
        assert run.role == "main" and run.request_id and run.cost_usd is None and run.cost_source == ""


def test_cost_is_recorded_only_when_known(ws):
    p = MockAIProvider()
    p.pricing = {"input": 2.0, "output": 8.0}
    registry.override("ai", p)
    with session_scope() as db:
        _, run = ai_service.generate(db, "EXPLAIN", {"headline": "x", "facts": {}})
        expected = round((run.tokens_in * 2.0 + run.tokens_out * 8.0) / 1e6, 6)
        assert run.cost_usd == expected and run.cost_source == "configured_price"


def test_usage_view_groups_by_role_provider_and_model_without_inventing_costs():
    import uuid as _u
    tag = f"usage-{_u.uuid4().hex[:6]}"
    with session_scope() as db:
        for i, (role, cost) in enumerate((("main", None), ("main", 0.002), ("main", None))):
            db.add(AIRun(purpose="EXPLAIN", provider=tag, model="m-x", prompt_template_id="explain", prompt_version="1", input_hash="h",
                         role=role, tokens_in=100, tokens_out=20, latency_ms=1000, validation_ok=i != 2, error_kind="" if i != 2 else "rate_limited",
                         cost_usd=cost, cost_source="provider" if cost else ""))
        db.add(AIRun(purpose="DRAFT_CAMPAIGN", provider=tag, model="m-x", prompt_template_id="d", prompt_version="1", input_hash="h", role="main",
                     tokens_in=9999, tokens_out=9999, provider_status="assembled", validation_ok=True))
    data = Api(SUPER).get("/ai/usage?days=1").json()
    rows = {r["role"]: r for r in data["models"] if r["provider"] == tag}
    assert rows["main"]["requests"] == 3 and rows["main"]["input_tokens"] == 300  # the assembled summary is not double-counted
    assert rows["main"]["cost_usd"] == 0.002 and rows["main"]["cost_note"] == "known for 1 of 3 requests"
    assert rows["main"]["errors"] == {"rate_limited": 1} and rows["main"]["failed"] == 1
