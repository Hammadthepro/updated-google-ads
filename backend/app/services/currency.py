"""Which currency a client's money is in, and what one currency is worth in another.

A client's money follows its linked Google Ads account's currency (USD until an account is linked). A budget stored in another
currency is never converted silently: `review` proposes a converted figure and `confirm` records the one a person accepted.
"""
from __future__ import annotations

import time

from app.adapters import registry
from app.adapters.base import AdapterError
from app.core.errors import IntegrationNotConfigured

DEFAULT = "USD"
CACHE_SECONDS = 12 * 3600
_cache: dict[str, tuple[float, dict]] = {}


def clear_cache() -> None:
    _cache.clear()


def _table(base: str) -> dict | None:
    hit = _cache.get(base)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        data = registry.get("fx").latest(base)
    except (AdapterError, IntegrationNotConfigured):
        return None
    _cache[base] = (time.monotonic(), data)
    return data


def rate(base: str, quote: str) -> dict | None:
    """{"rate", "as_of", "source"}: how many `quote` one `base` buys, or None when no rate is available (nothing is guessed).
    Every pair is read from the USD table, so one request serves all currencies."""
    base, quote = (base or DEFAULT).upper(), (quote or DEFAULT).upper()
    if base == quote:
        return {"rate": 1.0, "as_of": None, "source": None}
    t = _table(DEFAULT)
    if not t:
        return None
    rates = t["rates"]
    if base not in rates or quote not in rates or not rates[base]:
        return None
    return {"rate": rates[quote] / rates[base], "as_of": t.get("as_of"), "source": t.get("source")}


def convert(amount: float, base: str, quote: str) -> tuple[float | None, dict | None]:
    r = rate(base, quote)
    if r is None:
        return None, None
    return round(float(amount) * r["rate"], 2), r


def account_currency(db, business) -> str | None:
    """The linked Google Ads account's currency, or None when the business has no deployment account."""
    from app.services import accounts_service
    acct = accounts_service.deployment_binding(db, business)["account"]
    code = getattr(acct, "currency_code", None) if acct is not None else None
    return code.upper() if code else None


def money_currency(db, business) -> str:
    return account_currency(db, business) or DEFAULT


def client_currency(db, client) -> str:
    """A client's money currency: its (first) business's linked account currency, else USD."""
    biz = client.businesses[0] if getattr(client, "businesses", None) else None
    return money_currency(db, biz) if biz is not None else DEFAULT


def _review(amount: float | None, have: str | None, want: str) -> dict | None:
    have = (have or DEFAULT).upper()
    if not amount or have == want:
        return None
    proposed, info = convert(amount, have, want)
    return {"from": have, "to": want, "amount": float(amount), "proposed": proposed,
            "rate": round(info["rate"], 6) if info else None, "as_of": info.get("as_of") if info else None,
            "source": info.get("source") if info else None}


def review(db, business) -> dict | None:
    """None when the business's budget is already in its money currency (or is 0). Otherwise the conversion a person must confirm
    before the budget is used: {from, to, amount, proposed, rate, as_of, source}; proposed/rate are None when no rate is available."""
    return _review(business.monthly_budget_usd, business.budget_currency, money_currency(db, business))


def client_review(db, client) -> dict | None:
    return _review(client.monthly_budget_usd, client.budget_currency, client_currency(db, client))


def fields(db, obj, *, is_client: bool = False) -> dict:
    """The currency fields every client/business response carries."""
    cur = client_currency(db, obj) if is_client else money_currency(db, obj)
    return {"currency": cur, "budget_currency": (obj.budget_currency or DEFAULT).upper(),
            "currency_review": client_review(db, obj) if is_client else review(db, obj)}


def stamp_budget(db, obj, old_amount, new_amount, *, is_client: bool = False) -> None:
    """After a save: an EDITED budget is in the money currency the form showed; an unchanged one keeps its currency, so re-saving a
    form never relabels USD 1,500 as PKR 1,500."""
    if new_amount is not None and float(new_amount or 0) != float(old_amount or 0):
        obj.budget_currency = client_currency(db, obj) if is_client else money_currency(db, obj)
