"""Network Assist API for issuing one-time release codes (Tutor & Admin only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.deps import get_client_ip, get_db, require_staff
from server.app.models import ReleaseCode, User
from server.app.release_codes import (
    TTL_SECONDS,
    generate_release_code,
    get_or_create_release_secret,
    normalize_code,
    normalize_pc_name,
    normalize_purpose,
)


router = APIRouter(prefix="/api/network-assist", tags=["network-assist"])


class IssueReleaseCodeRequest(BaseModel):
    request_code: str = Field(..., min_length=4, max_length=32)
    computer_name: str = Field(..., min_length=1, max_length=128)
    purpose: str = Field(..., min_length=4, max_length=16)


@router.post("/issue")
def issue_release_code(
    body: IssueReleaseCodeRequest,
    request: Request,
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Issue a one-time HMAC release code for NETWORK or EXIT.

    The release code value is returned once to the caller and NEVER stored in
    release_codes, audit_log, or application logs.
    """
    try:
        purpose = normalize_purpose(body.purpose)
        computer_name = normalize_pc_name(body.computer_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    request_code = normalize_code(body.request_code)
    if not request_code or not request_code.isalnum() or len(request_code) < 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request code must be at least 4 letters or numbers.",
        )

    secret = get_or_create_release_secret(db)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=TTL_SECONDS)

    code = generate_release_code(
        secret=secret,
        purpose=purpose,
        computer_name=computer_name,
        request_code=request_code,
        now_seconds=now.timestamp(),
    )

    row = ReleaseCode(
        issued_by=current_user.id,
        purpose=purpose,
        request_code=request_code,
        computer_name=computer_name,
        expires_at=expires_at,
        used_at=None,
    )
    db.add(row)
    record_audit(
        db,
        user_id=current_user.id,
        action="RELEASE_CODE_ISSUED",
        target=computer_name,
        detail=f"purpose={purpose}; request_code={request_code}; issued_by={current_user.email}",
        ip=get_client_ip(request),
        at=now,
    )
    db.commit()

    return {
        "id": row.id,
        "release_code": code,
        "purpose": purpose,
        "request_code": request_code,
        "computer_name": computer_name,
        "expires_at": expires_at.isoformat(),
        "expires_in_seconds": TTL_SECONDS,
    }


@router.get("/history")
def list_issued_history(
    limit: int = Query(default=20, ge=1, le=100),
    _current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return recent issued release code records without any code values."""
    rows = (
        db.execute(
            select(ReleaseCode, User.full_name, User.email)
            .outerjoin(User, ReleaseCode.issued_by == User.id)
            .order_by(desc(ReleaseCode.id))
            .limit(limit)
        )
        .all()
    )
    items = [
        {
            "id": rc.id,
            "purpose": rc.purpose,
            "request_code": rc.request_code,
            "computer_name": rc.computer_name,
            "issued_by_name": full_name or email or "Staff",
            "expires_at": rc.expires_at.isoformat() if rc.expires_at else None,
            "used_at": rc.used_at.isoformat() if rc.used_at else None,
        }
        for rc, full_name, email in rows
    ]
    return {"items": items}
