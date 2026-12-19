"""Staff authentication routes under /api/auth."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import logging
from threading import Lock
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.config import Settings
from server.app.deps import get_client_ip, get_db, get_settings_dep, require_staff
from server.app.models import User, utc_now
from server.app.security import (
    create_access_token,
    hash_password,
    normalize_email,
    validate_email,
    validate_password_policy,
    verify_password,
)


router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger("cbt.auth")

MAX_FAILED_ATTEMPTS = 6
INVALID_CREDENTIALS_MSG = "Invalid email or password."
DEFAULT_RATE_LIMIT_MAX_ATTEMPTS = 20
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by client IP."""

    def __init__(
        self,
        max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds: int = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._attempts[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_attempts:
                return False
            bucket.append(now)
            return True

    def is_limited(self, key: str) -> bool:
        """Return True if key has already reached max_attempts within the window."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._attempts[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            return len(bucket) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        """Record a failed attempt for key."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._attempts[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            bucket.append(now)

    def reset(self, key: str) -> None:
        """Clear recorded failures for key (e.g. after successful login)."""
        with self._lock:
            self._attempts.pop(key, None)


class StaffLoginRequest(BaseModel):
    email: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


def _is_account_locked(user: User) -> bool:
    if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
        return True
    if user.locked_until is None:
        return False
    locked_until = user.locked_until
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    return locked_until > datetime.now(timezone.utc)


@router.post("/staff-login")
def staff_login(
    payload: StaffLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """Authenticate an active ADMIN or TUTOR with email and password."""
    client_ip = get_client_ip(request)
    rate_limiter: LoginRateLimiter = request.app.state.login_rate_limiter
    if not rate_limiter.allow(client_ip):
        logger.warning("Login rate limit exceeded for ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
        )

    if validate_email(payload.email) is not None or not payload.password:
        record_audit(
            db,
            user_id=None,
            action="LOGIN_FAILURE",
            target=normalize_email(payload.email or ""),
            detail="Invalid login input",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_CREDENTIALS_MSG,
        )

    email = normalize_email(payload.email)
    user = db.scalar(select(User).where(User.email == email))

    if user is None or user.role not in {"ADMIN", "TUTOR"}:
        record_audit(
            db,
            user_id=None,
            action="LOGIN_FAILURE",
            target=email,
            detail="Unknown email",
            ip=client_ip,
        )
        db.commit()
        logger.info("Failed login for unknown email ip=%s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_CREDENTIALS_MSG,
        )

    if user.status != "ACTIVE":
        record_audit(
            db,
            user_id=user.id,
            action="LOGIN_FAILURE",
            target=email,
            detail=f"Blocked login for status={user.status}",
            ip=client_ip,
        )
        db.commit()
        logger.info("Blocked login for inactive user_id=%s status=%s", user.id, user.status)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not active.",
        )

    if _is_account_locked(user):
        record_audit(
            db,
            user_id=user.id,
            action="LOGIN_FAILURE",
            target=email,
            detail="Account locked",
            ip=client_ip,
        )
        db.commit()
        logger.warning("Blocked login for locked user_id=%s ip=%s", user.id, client_ip)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account is locked. Contact an administrator.",
        )

    if not verify_password(payload.password, user.password_hash):
        user.failed_attempts += 1
        record_audit(
            db,
            user_id=user.id,
            action="LOGIN_FAILURE",
            target=email,
            detail=f"Wrong password (attempt {user.failed_attempts})",
            ip=client_ip,
        )
        if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
            user.locked_until = utc_now() + timedelta(days=36500)
            record_audit(
                db,
                user_id=user.id,
                action="ACCOUNT_LOCKED",
                target=email,
                detail=f"Locked after {user.failed_attempts} failed attempts",
                ip=client_ip,
            )
            logger.warning("Account locked user_id=%s after %s failed attempts", user.id, user.failed_attempts)
        else:
            logger.info("Failed password for user_id=%s attempt=%s", user.id, user.failed_attempts)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_CREDENTIALS_MSG,
        )

    user.failed_attempts = 0
    user.locked_until = None
    record_audit(
        db,
        user_id=user.id,
        action="LOGIN_SUCCESS",
        target=email,
        detail=f"Staff login ({user.role})",
        ip=client_ip,
    )
    db.commit()

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        secret=request.app.state.jwt_secret,
        expire_hours=settings.jwt_expire_hours,
    )
    logger.info("Staff login success user_id=%s role=%s ip=%s", user.id, user.role, client_ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": user.role,
        "full_name": user.full_name,
        "email": user.email,
        "password_prompt_pending": bool(user.password_prompt_pending),
    }


@router.get("/me")
def get_me(current_user: User = Depends(require_staff)) -> dict:
    """Return the authenticated staff user's profile."""
    return {
        "id": current_user.id,
        "role": current_user.role,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "department": current_user.department,
        "phone": current_user.phone,
        "status": current_user.status,
        "password_prompt_pending": bool(current_user.password_prompt_pending),
    }


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> dict:
    """Change the authenticated staff user's password and clear password_prompt_pending."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )

    pw_err = validate_password_policy(payload.new_password)
    if pw_err is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=pw_err,
        )

    current_user.password_hash = hash_password(payload.new_password)
    current_user.password_prompt_pending = False
    record_audit(
        db,
        user_id=current_user.id,
        action="PASSWORD_CHANGED",
        target=current_user.email,
        detail="Staff user changed password",
        ip=get_client_ip(request),
    )
    db.commit()

    logger.info("Password changed for user_id=%s", current_user.id)
    return {
        "message": "Password changed.",
        "password_prompt_pending": False,
    }


@router.post("/skip-password-prompt")
def skip_password_prompt(
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> dict:
    """Allow the staff user to keep their current password and clear the optional prompt."""
    current_user.password_prompt_pending = False
    db.commit()
    return {
        "message": "Password prompt dismissed.",
        "password_prompt_pending": False,
    }
