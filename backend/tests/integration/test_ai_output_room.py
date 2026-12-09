"""A reasoning model's hidden reasoning counts against max_tokens: found in a live run, where a free OpenRouter model was cut off at
6,000 tokens twice on the same request and onboarding lost its AI reading. The retry must get more room, and the request asks for
low reasoning effort."""
import json

from app.adapters.ai import AIProvider, RawCompletion
from app.adapters.ai.providers import OpenRouterProvider
from app.core.config import get_settings
from app.db.session import session_scope
from app.services import ai_service

GOOD = json.dumps({"services": [{"name": "Drain Cleaning", "page_url": "https://x.com/drains"}], "service_areas": [], "claims": [],
                   "brand_words": []})


class CutOnce(AIProvider):
    name, source, model = "Test", "TEST", "m"
    supports_max_tokens = True
    MAX_TOKENS = 1000
    model_meta = {"max_output": 5000}

    def __init__(self):
        self.sent: list[int | None] = []

    def complete(self, purpose, system, user, *, max_tokens=None):
        self.sent.append(max_tokens)
        if len(self.sent) == 1:
            return RawCompletion(text='{"services": [', model="m", tokens_out=1000, finish_reason="length")
        return RawCompletion(text=GOOD, model="m", tokens_out=900, finish_reason="stop")

    def rate_wait(self, needed_tokens):
        return 0.0, ""


def test_a_cut_off_answer_is_retried_with_more_output_room_up_to_the_model_maximum():
    p = CutOnce()
    with session_scope() as db:
        parsed, run = ai_service.generate(db, "EXTRACT_SERVICES", {"business_name": "X", "pages": []}, provider=p)
    assert parsed.services[0].name == "Drain Cleaning" and run.attempt == 2
    # first attempt: the purpose budget (3000); the retry doubles it, capped at the model maximum (5000)
    assert p.sent[0] == 3000 and p.sent[1] == 5000 == p.model_meta["max_output"]


def test_reasoning_is_capped_on_top_of_the_answer_budget_and_plain_models_get_nothing(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "AI_REASONING_EFFORT", "low")
    monkeypatch.setattr(s, "AI_REASONING_MAX_TOKENS", 1024)
    reasoning = OpenRouterProvider("k", "m", model_meta={"capabilities": {"reasoning": True}, "max_output": 5000})
    plain = OpenRouterProvider("k", "m", model_meta={"capabilities": {"reasoning": False}})
    assert reasoning._body("s", {}, 3000)["reasoning"] == {"max_tokens": 1024, "exclude": True}
    assert ai_service._with_reasoning_room(reasoning, 3000) == 4024
    assert ai_service._with_reasoning_room(reasoning, 4500) == 5000  # never above the model's own output limit
    assert ai_service._with_reasoning_room(reasoning, None) == 5000  # provider default 6000 + room, capped
    assert "reasoning" not in plain._body("s", {}, 100) and ai_service._with_reasoning_room(plain, 100) == 100
    monkeypatch.setattr(s, "AI_REASONING_MAX_TOKENS", 0)
    assert reasoning._body("s", {}, 100)["reasoning"] == {"effort": "low", "exclude": True}
    monkeypatch.setattr(s, "AI_REASONING_EFFORT", "off")
    assert reasoning._body("s", {}, 100)["reasoning"] == {"enabled": False}
    monkeypatch.setattr(s, "AI_REASONING_EFFORT", "default")
    assert "reasoning" not in reasoning._body("s", {}, 100)


def test_an_invalid_optional_sitelink_is_dropped_instead_of_failing_the_whole_answer():
    from pydantic import BaseModel, Field, ValidationError

    class Link(BaseModel):
        text: str = Field(max_length=25)

    class Spec(BaseModel):
        headline: str = Field(max_length=30)
        sitelinks: list[Link] = Field(default_factory=list)

    data = {"headline": "AC Repair", "sitelinks": [{"text": "Heating Repair"}, {"text": "Air Conditioning Installation"}]}
    try:
        Spec.model_validate(data)
    except ValidationError as exc:
        assert len(ai_service._drop_invalid_extras(data, exc)) == 1
    assert Spec.model_validate(data).sitelinks == [Link(text="Heating Repair")]
    bad = {"headline": "x" * 40, "sitelinks": [{"text": "y" * 30}]}
    try:
        Spec.model_validate(bad)
    except ValidationError as exc:
        assert ai_service._drop_invalid_extras(bad, exc) == [] and len(bad["sitelinks"]) == 1  # a required field is wrong too: nothing dropped


def test_reasoning_text_around_the_json_answer_is_ignored():
    text = 'Here is the answer {"services": []}\nand then I checked "quotes" {not json} again.'
    assert ai_service._extract_json(text) == {"services": []}


def test_echoed_schema_and_unknown_fields_are_dropped_but_a_missing_field_is_not_repaired():
    from pydantic import BaseModel, ConfigDict, ValidationError

    class Group(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str

    class Spec(BaseModel):
        model_config = ConfigDict(extra="forbid")
        ad_groups: list[Group]

    data = {"ad_groups": [{"name": "AC Repair", "search_evidence_note": "x"}], "$defs": {}, "other_ad_groups": []}
    try:
        Spec.model_validate(data)
    except ValidationError as exc:
        assert len(ai_service._drop_invalid_extras(data, exc)) == 3
    assert Spec.model_validate(data).ad_groups[0].name == "AC Repair"
    bad = {"$defs": {}, "properties": {}}
    try:
        Spec.model_validate(bad)
    except ValidationError as exc:
        assert ai_service._drop_invalid_extras(bad, exc) == [] and "$defs" in bad
