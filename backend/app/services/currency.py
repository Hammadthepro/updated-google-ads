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


# Tasks whose figures may still be converted: not yet sent anywhere and not running. Executed, enabled, executing, queued and
# running tasks keep the currency they were built in (their amounts are the record of what was, or is being, sent).
CONVERTIBLE_TASK_STATUSES = ("AWAITING_BUDGET_DECISION", "AWAITING_APPROVAL", "STOPPED", "FAILED", "NEEDS_INPUT", "DRAFT")


def amount_in(amount, have: str | None, want: str | None) -> float | None:
    """`amount` in `want` at today's rate; the same amount when the currencies match; None when it is missing or no rate is available."""
    if amount in (None, ""):
        return None
    if (have or DEFAULT).upper() == (want or DEFAULT).upper():
        return float(amount)
    value, _ = convert(float(amount), have, want)
    return value


def confirm(db, actor, business, monthly_budget: float, note: str = ""):
    """A person accepts the budget in the business's money currency. Stores it, moves the client's budget along when it was in the
    same old currency, rescales open tasks' budget and max CPC by the same ratio, and logs the rate the proposal used."""
    from sqlalchemy import select
    from sqlalchemy.orm.attributes import flag_modified

    from app.core.errors import ValidationFailed
    from app.models import Client, Task
    from app.services import activity
    amount = float(monthly_budget or 0)
    if amount <= 0:
        raise ValidationFailed("Enter a monthly budget above zero.")
    to = money_currency(db, business)
    old_cur, old_amount = (business.budget_currency or DEFAULT).upper(), float(business.monthly_budget_usd or 0)
    info = rate(old_cur, to) if old_cur != to else None
    business.monthly_budget_usd, business.budget_currency = amount, to
    client = db.get(Client, business.client_id)
    if client is not None and (client.budget_currency or DEFAULT).upper() == old_cur:
        client.monthly_budget_usd, client.budget_currency = amount, to
    # Open tasks: a budget in the business's old currency moves by the ratio the person accepted; any other figure (max CPC, or a task in
    # yet another currency) by today's exchange rate. A task whose figures cannot be converted keeps them and offers its own review.
    open_tasks = db.scalars(select(Task).where(Task.business_id == business.id, Task.status.in_(CONVERTIBLE_TASK_STATUSES)))
    for t in open_tasks:
        f = dict(t.fields or {})
        have = (f.get("budget_currency") or old_cur).upper()
        if have == to:
            continue
        new = {}
        if f.get("monthly_budget"):
            new["monthly_budget"] = (round(float(f["monthly_budget"]) * amount / old_amount, 2) if have == old_cur and old_amount
                                     else amount_in(f["monthly_budget"], have, to))
        if f.get("max_cpc"):
            new["max_cpc"] = amount_in(f["max_cpc"], have, to)
        if any(v is None for v in new.values()):
            continue
        f.update(new)
        f["budget_currency"] = to
        t.fields = f
        flag_modified(t, "fields")
    activity.log(db, "budget.currency_confirmed", actor=actor, entity="business", entity_id=business.id, client_id=business.client_id,
                 details={"from": old_cur, "to": to, "old_amount": old_amount, "new_amount": amount,
                          "rate": round(info["rate"], 6) if info else None, "as_of": info.get("as_of") if info else None,
                          "source": info.get("source") if info else None, "note": note})
    return business


def take_stopped_tasks(db, business) -> list[str]:
    """Tasks that stopped only because the budget's currency was unconfirmed and can now run: queued again, ids returned to dispatch."""
    from sqlalchemy import select
    from app.models import Task
    ids = []
    for t in db.scalars(select(Task).where(Task.business_id == business.id, Task.status == "AWAITING_BUDGET_DECISION")):
        f = dict(t.fields or {})
        if not f.pop("currency_stop", None) or (f.get("budget_currency") or "").upper() != money_currency(db, business):
            continue
        t.fields, t.status, t.error = f, "QUEUED", ""
        ids.append(t.id)
    return ids


_COST_MICROS = ("low_top_of_page_bid_micros", "high_top_of_page_bid_micros", "average_cpc_micros")


def rows_in(rows: list[dict] | None, to: str) -> list[dict]:
    """Keyword research rows with their costs in `to` (copies; the stored research table is not changed). A row records the currency its
    costs were reported in (`cpc_currency`; rows from before currencies were recorded are USD). A row whose costs cannot be converted
    has them removed (`cpc_unconverted` says from what), so the budget analysis treats it as unmeasured instead of mixing currencies."""
    to = (to or DEFAULT).upper()
    out = []
    for r in rows or []:
        r = dict(r)
        have = (r.get("cpc_currency", DEFAULT) or "UNKNOWN").upper()
        if have != to:
            info = rate(have, to) if have != "UNKNOWN" else None
            k = info["rate"] if info else None
            if k is None:
                r["cpc_unconverted"] = have
                r["cpc"] = None
                for f in _COST_MICROS:
                    r[f] = None
            else:
                if isinstance(r.get("cpc"), (int, float)):
                    r["cpc"] = round(r["cpc"] * k, 2)
                for f in _COST_MICROS:
                    if isinstance(r.get(f), (int, float)):
                        r[f] = int(round(r[f] * k))
            m = r.get("metrics")
            if isinstance(m, dict) and isinstance(m.get("cpc"), dict) and isinstance(m["cpc"].get("value"), (int, float)):
                r["metrics"] = {**m, "cpc": {**m["cpc"], "value": round(m["cpc"]["value"] * k, 2) if k else None}}
        r["cpc_currency"] = to
        out.append(r)
    return out


# The currency explanation text is written in. Set for the length of a task run (or agent step); text built elsewhere says USD.
import contextvars as _cv  # noqa: E402
display: _cv.ContextVar[str] = _cv.ContextVar("currency_display", default=DEFAULT)


def cs(code: str | None = None) -> str:
    """The prefix for an amount in text: "$" for USD, else the code and a space ("PKR 420,000")."""
    c = (code or display.get() or DEFAULT).upper()
    return "$" if c == "USD" else f"{c} "
