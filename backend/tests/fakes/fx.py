"""Fixed exchange rates for tests: the real open.er-api.com adapter never runs in tests."""
from __future__ import annotations

from app.adapters.base import AdapterError

RATES = {"USD": 1.0, "PKR": 280.0, "EUR": 0.92, "GBP": 0.79}


class FakeFx:
    name = "fx"
    source = "MOCK"

    def __init__(self, rates: dict | None = None):
        self.rates = dict(rates or RATES)
        self.fail = False
        self.calls = 0

    def latest(self, base: str) -> dict:
        self.calls += 1
        if self.fail:
            raise AdapterError("exchange rates unavailable (test)", adapter=self.name)
        b = self.rates[base.upper()]
        return {"base": base.upper(), "rates": {k: v / b for k, v in self.rates.items()}, "as_of": "2026-12-11T00:00:00Z",
                "source": "fake-fx"}
