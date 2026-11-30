"""Geography as country / region / city / postal code, never as a bare abbreviation.

Regression (FMD Cabinets): the business address "…, <city>, CA 92801, USA" was reduced to its second-to-last comma part ("CA 92801"),
used as the "city", and SerpApi's location lookup for it returned "Ca Mau, Vietnam" first — SERP evidence for a California business
came from Vietnam. Addresses are now parsed into parts, US state codes expanded to names, and a provider location is accepted only when
its country (and state, when known) match the business.
"""
from __future__ import annotations

import re

from app.services.dataforseo_research import US_STATES

COUNTRY_TOKENS = {"usa": "US", "us": "US", "united states": "US", "united states of america": "US", "canada": "CA_COUNTRY",
                  "uk": "GB", "united kingdom": "GB", "australia": "AU"}
COUNTRY_NAMES = {"US": "United States", "GB": "United Kingdom", "AU": "Australia", "CA_COUNTRY": "Canada"}
_STATE_ZIP = re.compile(r"^(?P<state>[A-Za-z]{2})(?:\s+(?P<zip>\d{5})(?:-\d{4})?)?$")
_NAMES = {v.lower(): k for k, v in US_STATES.items()}


def parse_address(address: str | None, *, default_country: str = "US") -> dict:
    """{street, city, state (code), state_name, postal_code, country (ISO-2), country_name, label} from a free-text address. Parts that
    cannot be read are "" (never guessed)."""
    parts = [p.strip() for p in (address or "").split(",") if p.strip()]
    country = default_country
    if parts and parts[-1].lower().replace(".", "") in COUNTRY_TOKENS:
        country = COUNTRY_TOKENS[parts.pop().lower().replace(".", "")]
    state = postal = ""
    if parts:
        tail = parts[-1]
        m = _STATE_ZIP.match(tail)
        name = re.sub(r"\s+\d{5}(?:-\d{4})?$", "", tail).strip().lower()
        if m and m.group("state").upper() in US_STATES:
            state, postal = m.group("state").upper(), m.group("zip") or ""
            parts.pop()
        elif name in _NAMES:
            state = _NAMES[name]
            z = re.search(r"\d{5}", tail)
            postal = z.group(0) if z else ""
            parts.pop()
    if state or len(parts) >= 2:
        city = parts.pop() if parts else ""
    elif len(parts) == 1 and not re.search(r"\d", parts[0]):
        city = parts.pop()
    else:
        city = ""  # a lone street line is not a city
    street = ", ".join(parts)
    state_name = US_STATES.get(state, "") if country == "US" else ""
    cname = COUNTRY_NAMES.get(country, country)
    label = ", ".join(x for x in (city, state_name or state, cname) if x)
    return {"street": street, "city": city, "state": state, "state_name": state_name, "postal_code": postal, "country": country,
            "country_name": cname, "label": label}


def expand_state(code_or_name: str | None) -> str:
    v = (code_or_name or "").strip()
    return US_STATES.get(v.upper(), v) if len(v) == 2 else v


def location_matches(canonical: str, *, country_name: str, state_name: str = "") -> bool:
    """A provider location ("Anaheim,California,United States") is used only when it is in the business's country and state."""
    c = (canonical or "").lower()
    if country_name and country_name.lower() not in c:
        return False
    return not state_name or state_name.lower() in c


def place_in(text: str, place: str) -> bool:
    """Whole-word place match. Tokens of two letters or fewer ("ca", "ny") never match on their own (Ca Mau is not California)."""
    p = (place or "").strip().lower()
    if len(p) <= 2:
        return False
    return re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", (text or "").lower()) is not None


def in_country(location: str | None, country_name: str = "United States") -> bool:
    """Whether a provider location string lies in the country. US: it names the country or a US state; a single-part location
    ("Columbus") cannot be judged and is kept. "Ca Mau,Vietnam" is outside."""
    loc = (location or "").strip()
    parts = [p.strip() for p in re.split(r",", loc) if p.strip()]
    if len(parts) < 2:
        return True
    low = loc.lower()
    if country_name.lower() in low:
        return True
    if country_name == "United States":
        return any(place_in(low, n.lower()) for n in US_STATES.values())
    return False
