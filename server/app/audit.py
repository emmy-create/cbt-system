"""Audit log recording helper."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from server.app.models import AuditLog, utc_now


def record_audit(
    db: Session,
    *,
    user_id: int | None,
    action: str,
    target: str | None = None,
    detail: str | None = None,
    ip: str | None = None,
    at: datetime | None = None,
) -> AuditLog:
    """Add an immutable audit log entry to the current database session."""
    entry = AuditLog(
        user_id=user_id,
        action=action,
        target=target,
        detail=detail,
        ip=ip,
        at=at or utc_now(),
    )
    db.add(entry)
    return entry
