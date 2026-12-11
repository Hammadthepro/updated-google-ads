"""Exchange rates and a business's money currency (plan: docs/superpowers/plans/2026-12-11-account-currency.md, Task 1)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.adapters import registry
from app.services import currency
from tests.fakes.fx import FakeFx


@pytest.fixture
def fx():
    fake = FakeFx()
    registry.override("fx", fake)
    currency.clear_cache()
    yield fake
    currency.clear_cache()


def test_same_currency_is_one(fx):
    assert currency.rate("USD", "USD")["rate"] == 1.0
    assert currency.rate("PKR", "PKR")["rate"] == 1.0


def test_convert_uses_fake_rate(fx):
    amount, info = currency.convert(1500, "USD", "PKR")
    assert amount == 420000.0
    assert info["rate"] == 280.0 and info["source"] == "fake-fx" and info["as_of"]


def test_inverse_rate(fx):
    assert currency.convert(420000, "PKR", "USD")[0] == 1500.0


def test_cross_rate_goes_through_usd(fx):
    assert currency.convert(280, "PKR", "EUR")[0] == 0.92


def test_rate_unavailable_returns_none(fx):
    fx.fail = True
    assert currency.rate("USD", "PKR") is None
    assert currency.convert(10, "USD", "PKR") == (None, None)


def test_rates_are_cached(fx):
    currency.rate("USD", "PKR")
    currency.rate("USD", "EUR")
    assert fx.calls == 1


def test_money_currency_defaults_to_usd_without_account(monkeypatch):
    from app.services import accounts_service
    monkeypatch.setattr(accounts_service, "deployment_binding", lambda db, b: {"account": None})
    biz = SimpleNamespace()
    assert currency.account_currency(None, biz) is None
    assert currency.money_currency(None, biz) == "USD"
    monkeypatch.setattr(accounts_service, "deployment_binding", lambda db, b: {"account": SimpleNamespace(currency_code="pkr")})
    assert currency.money_currency(None, biz) == "PKR"
