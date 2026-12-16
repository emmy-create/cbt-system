"""Admin-only API endpoints for Phase 1B (unlock and audit log)."""

from __future__ import annotations

from datetime import datetime, time, timezone
import logging
import math

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.deps import get_client_ip, get_db, require_admin
from server.app.models import AuditLog, User


router = APIRouter(prefix="/api/admin", tags=["admin"])
logger = logging.getLogger("cbt.admin")


def _parse_date_bound(raw: str, *, end_of_day: bool) -> datetime:
    """Parse an ISO date (YYYY-MM-DD) or ISO datetime string into a UTC datetime."""
    cleaned = raw.strip()
    if len(cleaned) == 10:
        try:
            d = datetime.strptime(cleaned, "%Y-%m-%d").date()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid date format: {raw}",
            ) from exc
        t = time.max if end_of_day else time.min
        return datetime.combine(d, t, tzinfo=timezone.utc)

    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid datetime format: {raw}",
        ) from exc

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


@router.post("/users/{user_id}/unlock")
def unlock_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Unlock a locked staff account and reset failed_attempts."""
    target_user = db.get(User, user_id)
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    target_user.failed_attempts = 0
    target_user.locked_until = None
    record_audit(
        db,
        user_id=admin.id,
        action="ACCOUNT_UNLOCKED",
        target=target_user.email,
        detail=f"Unlocked user_id={target_user.id}",
        ip=get_client_ip(request),
    )
    db.commit()

    logger.info("Admin user_id=%s unlocked target_user_id=%s", admin.id, target_user.id)
    return {
        "id": target_user.id,
        "email": target_user.email,
        "failed_attempts": 0,
        "locked": False,
    }


@router.get("/audit")
def list_audit_logs(
    user_id: int | None = Query(default=None),
    user: str | None = Query(default=None),
    action: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Return filtered and paginated audit log entries (admin only)."""
    filters = []
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if user is not None and user.strip():
        term = f"%{user.strip()}%"
        filters.append(
            or_(
                User.email.ilike(term),
                User.full_name.ilike(term),
                AuditLog.target.ilike(term),
            )
        )
    if action is not None and action.strip():
        filters.append(AuditLog.action == action.strip())
    if date_from is not None and date_from.strip():
        filters.append(AuditLog.at >= _parse_date_bound(date_from, end_of_day=False))
    if date_to is not None and date_to.strip():
        filters.append(AuditLog.at <= _parse_date_bound(date_to, end_of_day=True))

    count_stmt = (
        select(func.count(AuditLog.id))
        .select_from(AuditLog)
        .outerjoin(User, AuditLog.user_id == User.id)
        .where(*filters)
    )
    total = int(db.scalar(count_stmt) or 0)

    offset = (page - 1) * page_size
    rows_stmt = (
        select(AuditLog, User.email, User.full_name)
        .outerjoin(User, AuditLog.user_id == User.id)
        .where(*filters)
        .order_by(AuditLog.at.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.execute(rows_stmt).all()

    items = [
        {
            "id": entry.id,
            "user_id": entry.user_id,
            "user_email": user_email,
            "user_name": user_name,
            "action": entry.action,
            "target": entry.target,
            "detail": entry.detail,
            "at": entry.at.isoformat() if entry.at else None,
            "ip": entry.ip,
        }
        for entry, user_email, user_name in rows
    ]

    pages = math.ceil(total / page_size) if total > 0 else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
    }
