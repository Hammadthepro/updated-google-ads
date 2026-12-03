"""Service-to-service endpoints (mounted at the app root, outside /api and the OpenAPI docs): used only by the auth service."""
from __future__ import annotations

from fastapi import APIRouter, Header

from app.services.saas import google_connect, internal_token

router = APIRouter(prefix="/internal", include_in_schema=False)


@router.get("/google-client")
def google_client(x_countersign_internal: str | None = Header(default=None)) -> dict:
    """The platform Google OAuth client (saved on the admin Integrations page, else the environment) or {} when none is configured."""
    internal_token.require_internal(x_countersign_internal)
    return google_connect.platform_client()
