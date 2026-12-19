"""Client discovery metadata and signed client-token endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from server.app.config import CLIENT_TOKEN_EXPIRE_HOURS, Settings
from server.app.deps import get_settings_dep
from server.app.security import create_client_token


router = APIRouter(prefix="/api/client", tags=["client"])


@router.get("/info")
def client_info(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Return server identity and connection metadata for discovery verification."""
    return {
        "app": "cbt",
        "server_id": request.app.state.server_id,
        "server_code": request.app.state.server_code,
        "port": settings.port,
        "mdns_name": settings.mdns_name,
    }


@router.post("/token")
def issue_client_token(request: Request) -> dict[str, Any]:
    """Issue a signed client token that the Electron app attaches to every request."""
    token = create_client_token(
        server_id=request.app.state.server_id,
        secret=request.app.state.jwt_secret,
        expire_hours=CLIENT_TOKEN_EXPIRE_HOURS,
    )
    return {
        "client_token": token,
        "server_id": request.app.state.server_id,
        "server_code": request.app.state.server_code,
        "expires_in": CLIENT_TOKEN_EXPIRE_HOURS * 3600,
    }
