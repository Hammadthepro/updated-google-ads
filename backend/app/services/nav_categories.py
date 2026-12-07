"""Services read from a category-style main menu.

Many local-service sites have no "Services" menu: the top-level items ARE the service lines ("Air Conditioning", "Plumbing",
"Electrical"), each with its services underneath ("AC Repair", "Drain Cleaning"). This reads that shape, conservatively:
  - at least two top-level items with children, on the site's own host, whose labels are not company / content / commerce chrome;
  - children that are navigation chrome ("Back", the parent repeated, quotes, financing, warranties, memberships, shop links) are dropped;
  - a one-word child that repeats under several parents ("Installation") is named after its parent ("Heating Installation").
Nothing is invented: every service is a menu label linking into the site, and is still shown to the team as "needs verification".
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlparse

NOT_A_SERVICE_LINE = re.compile(
    r"\b(about|company|who we are|our story|team|careers?|jobs|blog|news|resources?|articles?|guides?|faq|contact|locations?|"
    r"service areas?|areas we serve|reviews?|testimonials?|gallery|portfolio|specials?|coupons?|offers?|deals?|promotions?|financ\w*|"
    r"shop|store|cart|account|log ?in|sign ?in|search|menu|home|more|why)\b", re.I)
CHROME_CHILD = re.compile(
    r"^(back|overview|all\b.*|view all.*|see all.*)$|\b(quote|estimate|buy|order|shop|online|financ\w*|warrant\w*|membership|"
    r"maintenance (plan|agreement|club)|coupons?|specials?|offers?|reviews?|careers?|blog|contact|schedule|book now)\b", re.I)


def _host(url: str) -> str:
    return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


def _label(s: str) -> str:
    return " ".join((s or "").split())


def category_menu_services(nav_tree: list[dict], home_url: str) -> list[tuple[str, str, str]]:
    """[(service name, service line, href)] from a category-style main menu, or [] when the menu does not have that shape."""
    host = _host(home_url)
    lines = [i for i in nav_tree or []
             if len(i.get("children") or []) >= 2 and _host(i.get("href") or home_url) == host
             and not NOT_A_SERVICE_LINE.search(_label(i.get("label", "")))]
    if len(lines) < 2:
        return []
    keep = lambda c, parent: (_label(c.get("label", "")) and _label(c.get("label", "")).lower() != parent.lower()  # noqa: E731
                              and not CHROME_CHILD.search(_label(c.get("label", ""))) and _host(c.get("href") or home_url) == host)
    counts = Counter(_label(c["label"]).lower() for i in lines for c in i["children"] if keep(c, _label(i["label"])))
    out, seen = [], set()
    for item in lines:
        parent = _label(item["label"])
        for c in item["children"]:
            if not keep(c, parent):
                continue
            name = _label(c["label"])
            if counts[name.lower()] > 1 and len(name.split()) == 1:
                name = f"{parent} {name}"
            if name.lower() not in seen:
                seen.add(name.lower())
                out.append((name, parent, c.get("href") or ""))
    return out
