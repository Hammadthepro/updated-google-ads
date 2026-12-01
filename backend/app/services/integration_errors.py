"""One vocabulary for why an integration is not working, used by the Integrations dashboard and by API error responses.

A failed step's detail (what the provider or the network actually said) is classified into the states a person can act on.
Classification only reads the recorded detail; it never turns a failure into success. `scrub` removes anything that looks like a
credential before a message is shown or logged."""
from __future__ import annotations

import re

# code -> (label shown on the card, what to do)
CATEGORIES: dict[str, tuple[str, str]] = {
    "credentials_unreadable": ("Credentials unreadable",
                               "The saved credentials cannot be decrypted: TOKEN_ENCRYPTION_KEY is not the key they were saved with. "
                               "Restore the previous key in .env (and restart), or enter the credentials again."),
    "invalid_credentials": ("Invalid credentials", "The provider rejected the key or client credentials. Check them, save, and test again."),
    "authentication_failed": ("Authentication failed",
                              "The saved authorization was rejected (expired, revoked or issued for another client). Reconnect (sign in "
                              "with Google again) or enter a new token, then test again."),
    "permission_denied": ("Permission denied", "The credentials are valid but this account may not use this resource. Check the account's access."),
    "api_not_enabled": ("API access not enabled",
                        "The API is not enabled for this project or account, or its access level does not include this method. "
                        "Enable it with the provider (e.g. Google Cloud console / API Center), then test again."),
    "rate_limited": ("Rate limited", "The provider is limiting requests or the quota is used up. Wait, or raise the quota, then test again."),
    "provider_unavailable": ("Provider unavailable",
                             "The provider could not be reached (network, DNS, timeout or a provider outage). Nothing was wrong with the "
                             "credentials as far as we know. Retry later."),
    "connection_test_failed": ("Connection test failed", "The test request failed. See the error for what the provider said."),
}

_RULES: list[tuple[str, re.Pattern]] = [
    ("credentials_unreadable", re.compile(r"cannot be decrypted|credentials_unreadable|TOKEN_ENCRYPTION_KEY changed", re.I)),
    ("api_not_enabled", re.compile(r"SERVICE_DISABLED|has not been used in project|API has not been (used|enabled)|accessNotConfigured|"
                                   r"api.{0,20}(not|isn't) enabled|DEVELOPER_TOKEN_NOT_APPROVED|explorer access|requires_approval|"
                                   r"not approved|CLOUD_PROJECT_NOT_APPROVED", re.I)),
    ("rate_limited", re.compile(r"rate.?limit|\b429\b|quota|RESOURCE_EXHAUSTED|RATE_EXCEEDED|too many requests", re.I)),
    ("authentication_failed", re.compile(r"invalid_grant|token (has been )?(expired|revoked)|expired or revoked|AUTHORIZATION_EXPIRED|"
                                         r"refresh token|reconnect", re.I)),
    ("invalid_credentials", re.compile(r"invalid_client|unauthorized_client|api key not valid|invalid api key|key (was )?rejected|"
                                       r"rejected the (api )?(key|login|password|credentials)|incorrect api key|invalid (subscription )?token|"
                                       r"SUBSCRIPTION_TOKEN_INVALID|auth_failure|\b401\b|unauthori[sz]ed|authentication failed|"
                                       r"535|username and password not accepted", re.I)),
    ("permission_denied", re.compile(r"permission_denied|PERMISSION_DENIED|USER_PERMISSION_DENIED|CUSTOMER_NOT_ENABLED|\b403\b|forbidden|"
                                     r"not allowed|insufficient (permission|scope)", re.I)),
    ("provider_unavailable", re.compile(r"outage|network error|ConnectError|ConnectTimeout|ReadTimeout|timed? ?out|timeout|gaierror|"
                                        r"Name or service not known|nodename nor servname|connection refused|unreachable|\b50[0234]\b|"
                                        r"service_unavailable|temporarily unavailable|did not answer", re.I)),
]

_SECRET = re.compile(r"(?i)(api[_-]?key|key|token|secret|password|passwd|authorization|bearer)([\"'\s:=]+)([A-Za-z0-9._\-/+]{12,})")
_LONG = re.compile(r"\b(?:sk|gsk|AIza|ya29|1//)[A-Za-z0-9._\-/+]{10,}")
_URL_CRED = re.compile(r"(://[^:/@\s]+):[^@\s]+@")


def scrub(text: str) -> str:
    """Remove credential-looking values (key=..., Bearer ..., provider key prefixes, passwords in URLs) from a message."""
    t = _URL_CRED.sub(r"\1:***@", text or "")
    t = _SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}***", t)
    return _LONG.sub("***", t)


def classify(detail: str) -> str:
    """The category of one failure from what was recorded about it (provider message, HTTP status, error kind)."""
    for code, rx in _RULES:
        if rx.search(detail or ""):
            return code
    return "connection_test_failed"


def describe(code: str, detail: str = "") -> dict:
    label, action = CATEGORIES[code]
    return {"code": code, "label": label, "action": action, "detail": scrub(detail)[:600]}


# AdapterError.kind (raised by adapters at run time) -> category
KIND_CATEGORY = {"auth_failure": "invalid_credentials", "permission_denied": "permission_denied", "rate_limited": "rate_limited",
                 "quota_exceeded": "rate_limited", "timeout": "provider_unavailable", "outage": "provider_unavailable",
                 "account_verification_required": "permission_denied", "insufficient_funds": "rate_limited"}


def for_adapter_error(kind: str, message: str, details: dict | None = None) -> str:
    d = details or {}
    if d.get("requires_approval") or d.get("reason") in ("SERVICE_DISABLED", "DEVELOPER_TOKEN_NOT_APPROVED") or d.get("cause") == "project_access":
        return "api_not_enabled"
    return KIND_CATEGORY.get(kind) or classify(message)
