"""Exchange rates from open.er-api.com (free, no key, covers PKR; updated about daily).

Used only to PROPOSE a converted budget that a person confirms, and to put keyword costs reported in another currency into the
client's currency for the budget analysis. Nothing is published on a rate alone."""
from __future__ import annotations

import httpx

from app.adapters.base import InvalidResponse
from app.adapters.research.http import classify, json_of, request

SOURCE = "open.er-api.com"


class OpenErApiFx:
    name = "fx"
    source = "LIVE"
    BASE = "https://open.er-api.com/v6/latest"

    def __init__(self):
        self.client = httpx.Client(timeout=15.0)

    def latest(self, base: str) -> dict:
        resp = request(self.client, "GET", f"{self.BASE}/{base.upper()}", "Exchange rates (open.er-api.com)")
        classify(resp, "Exchange rates (open.er-api.com)")
        data = json_of(resp, "Exchange rates (open.er-api.com)")
        if not isinstance(data, dict) or data.get("result") != "success" or not isinstance(data.get("rates"), dict):
            raise InvalidResponse("open.er-api.com answered without rates", adapter=self.name)
        return {"base": base.upper(), "rates": {k.upper(): float(v) for k, v in data["rates"].items()},
                "as_of": data.get("time_last_update_utc") or "", "source": SOURCE}
