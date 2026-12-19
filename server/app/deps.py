"""Shared FastAPI dependencies for DB sessions, authentication, and role guards."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.models import Student, User
from server.app.security import decode_access_token


_bearer_scheme = HTTPBearer(auto_error=False)
STAFF_ROLES = {"ADMIN", "TUTOR"}


def get_settings_dep(request: Request) -> Settings:
    """Return the runtime Settings attached to the FastAPI app."""
    return request.app.state.settings


def get_client_ip(request: Request) -> str:
    """Return the client IP address for rate limiting and audit logging."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def get_db(request: Request) -> Generator[Session, None, None]:
    """Yield a database session bound to the current app's engine."""
    session_factory = request.app.state.session_factory
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def _is_locked(user: User) -> bool:
    if user.locked_until is None:
        return False
    locked_until = user.locked_until
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    return locked_until > datetime.now(timezone.utc)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Decode Bearer JWT and return the active staff user, or raise 401."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    try:
        payload = decode_access_token(credentials.credentials, request.app.state.jwt_secret)
        if payload.get("role") not in STAFF_ROLES:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        user_id = int(payload["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )

    user = db.get(User, user_id)
    if user is None or user.status != "ACTIVE" or _is_locked(user):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return user


def require_staff(current_user: User = Depends(get_current_user)) -> User:
    """Allow any active ADMIN or TUTOR."""
    if current_user.role not in STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff access required.",
        )
    return current_user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Allow only active ADMIN users."""
    if current_user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return current_user


def require_tutor(current_user: User = Depends(get_current_user)) -> User:
    """Allow only active TUTOR users."""
    if current_user.role != "TUTOR":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tutor access required.",
        )
    return current_user


def get_current_student_ctx(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> tuple[Student, str]:
    """Decode Bearer JWT and return (Student, sid) for an active student session."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    try:
        payload = decode_access_token(credentials.credentials, request.app.state.jwt_secret)
        if payload.get("role") != "STUDENT":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Student authentication required.",
            )
        student_id = int(payload["sub"])
        sid = str(payload["sid"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )

    manager = request.app.state.exam_manager
    if not manager.is_session_valid(student_id, sid):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or opened on another computer.",
        )

    student = db.get(Student, student_id)
    if student is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return student, sid


def require_student(
    ctx: tuple[Student, str] = Depends(get_current_student_ctx),
) -> tuple[Student, str]:
    """Allow only authenticated students with a live session."""
    return ctx
