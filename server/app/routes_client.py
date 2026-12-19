"""Client discovery metadata and signed client-token endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from server.app.config import CLIENT_TOKEN_EXPIRE_HOURS, Settings
from server.app.deps import get_db, get_settings_dep
from server.app.release_codes import get_or_create_release_secret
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
def issue_client_token(
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Issue a signed client token and release secret for in-memory offline verification."""
    token = create_client_token(
        server_id=request.app.state.server_id,
        secret=request.app.state.jwt_secret,
        expire_hours=CLIENT_TOKEN_EXPIRE_HOURS,
    )
    release_secret = get_or_create_release_secret(db)
    return {
        "client_token": token,
        "release_secret": release_secret,
        "server_id": request.app.state.server_id,
        "server_code": request.app.state.server_code,
        "expires_in": CLIENT_TOKEN_EXPIRE_HOURS * 3600,
    }
