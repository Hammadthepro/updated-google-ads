"""Ad-text rules shared by the validator: Google Ads RSA limits and a simplified editorial-policy check.

These are deterministic rules that run on any ad text (AI-drafted or user-edited). They are not data.
"""
from __future__ import annotations

import re

HEADLINE_MAX, DESCRIPTION_MAX, PATH_MAX = 30, 90, 15
ALLOWED_CAPS = {"HVAC", "USA", "DUI", "LLC", "24/7", "AC", "CPR", "ER", "DDS", "FAQ"}


def caps_from(texts: list[str] | None) -> set[str]:
    """All-caps words the business itself writes that way (brand or product names such as CEREC in its verified claims): these are
    names, not shouting, so the capitalisation rule accepts them."""
    return {w for t in texts or [] for w in re.findall(r"[A-Za-z]{2,}", t or "") if w.isupper()}


def policy_issues_for_text(text: str, kind: str, allowed_caps: set[str] | None = None) -> list[str]:
    """Simplified subset of Google Ads editorial policy applied by our validator. `allowed_caps`: the business's own all-caps names."""
    issues = []
    if kind == "headline" and "!" in text:
        issues.append(f"Headline '{text}': exclamation marks are not allowed in headlines")
    if "!!" in text or "??" in text:
        issues.append(f"'{text}': repeated punctuation is not allowed")
    for word in re.findall(r"[A-Za-z/0-9]{4,}", text):
        if word.isupper() and word.isalpha() and word not in ALLOWED_CAPS and word not in (allowed_caps or ()):
            issues.append(f"'{text}': excessive capitalisation ('{word}')")
            break
    if re.search(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", text):
        issues.append(f"'{text}': phone numbers are not allowed in ad text (use a call asset)")
    return issues
