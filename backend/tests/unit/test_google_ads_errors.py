"""Monitoring sync failures (Codespace: 22 of 22 accounts failed): enums from the raw-protobuf client are ints (AttributeError on
.name), and Google's own error was hidden behind "Google Ads rejected the request"."""
import importlib
import pkgutil

import google.ads.googleads as g
import pytest

from app.adapters.base import InvalidInput
from app.adapters.google_ads.real import RealGoogleAdsAdapter, enum_name, failure_details

V = sorted(m.name for m in pkgutil.iter_modules(g.__path__) if m.name.startswith("v"))[-1]


def _pb(module: str, cls: str):
    return getattr(importlib.import_module(f"google.ads.googleads.{V}.{module}"), cls).pb()


def test_enum_names_from_raw_protobuf_ints():
    ce = _pb("resources.types.change_event", "ChangeEvent")(client_type=2, resource_change_operation=2)
    assert isinstance(ce.client_type, int)  # what use_proto_plus=False returns: .name would raise AttributeError
    assert enum_name(ce, "client_type") == "GOOGLE_ADS_WEB_CLIENT" and enum_name(ce, "resource_change_operation") == "CREATE"


class _GAX(Exception):
    """Shaped like GoogleAdsException: .failure (GoogleAdsFailure), .request_id, .error (grpc call)."""

    def __init__(self, code_kind, code_value, message, field):
        F = _pb("errors.types.errors", "GoogleAdsFailure")
        self.failure = F()
        e = self.failure.errors.add()
        e.message = message
        setattr(e.error_code, code_kind, code_value)
        e.location.field_path_elements.add().field_name = field
        self.request_id = "req-abc123"
        self.error = type("call", (), {"code": staticmethod(lambda: type("s", (), {"name": "INVALID_ARGUMENT"})())})()
        super().__init__("GoogleAdsException")


class _Client:
    def __init__(self, exc):
        self.exc = exc

    def get_service(self, name):
        exc = self.exc

        class S:
            def search_stream(self, **kw):
                raise exc
        return S()


def test_the_real_google_error_code_field_and_request_id_are_surfaced_with_the_request_context():
    ad = RealGoogleAdsAdapter(client_factory=lambda: _Client(_GAX("query_error", 4, "Unrecognized field 'campaign.foo'.", "query")))
    ad._sleep = lambda s: None
    with pytest.raises(InvalidInput) as e:
        ad._search("123-456-7890", "SELECT campaign.foo FROM campaign", login="1000000000")
    m = e.value.message
    assert "query_error.BAD_VALUE" in m and "Unrecognized field" in m and "[field query]" in m and "req-abc123" in m
    assert e.value.details["request"] == {"customer_id": "1234567890", "login_customer_id": "1000000000", "resource": "campaign",
                                          "query": "SELECT campaign.foo FROM campaign"}  # the exact failing GAQL (no credentials)
    assert e.value.details["google_ads"]["grpc_status"] == "INVALID_ARGUMENT" and e.value.details["code"] == "BAD_VALUE"
    d = failure_details(_GAX("query_error", 4, "x", "query"))
    assert d["errors"][0]["code"] == "query_error.BAD_VALUE" and d["request_id"] == "req-abc123"
