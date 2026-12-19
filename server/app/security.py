"""Password hashing, email validation, and JWT token helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt import InvalidTokenError


MIN_PASSWORD_LENGTH = 9
JWT_ALGORITHM = "HS256"
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_password_hasher = PasswordHasher()


def normalize_email(email: str) -> str:
    """Normalize an email address by stripping whitespace and lowercasing."""
    return email.strip().lower()


def validate_email(email: str) -> str | None:
    """Validate an email address with a simple regex; return error or None."""
    if not isinstance(email, str):
        return "Invalid email address."
    cleaned = email.strip()
    if not cleaned or len(cleaned) > 255 or not EMAIL_REGEX.match(cleaned):
        return "Invalid email address."
    return None


def validate_password_policy(password: str) -> str | None:
    """Validate password rules and return an error message, or None if valid."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
    if not password.strip():
        return "Password cannot be blank or whitespace only."
    return None


def hash_password(password: str) -> str:
    """Validate password policy and return an Argon2 hash."""
    error = validate_password_policy(password)
    if error is not None:
        raise ValueError(error)
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    *,
    user_id: int,
    role: str,
    secret: str,
    expire_hours: int = 8,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Create a signed HS256 JWT access token for staff or student authentication."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=expire_hours)).timestamp()),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, secret: str) -> dict[str, Any]:
    """Decode and validate an HS256 JWT access token. Raises InvalidTokenError on failure."""
    return jwt.decode(token, secret, algorithms=[JWT_ALGORITHM])


CLIENT_TOKEN_TYPE = "client_app"


def create_client_token(
    *,
    server_id: str,
    secret: str,
    expire_hours: int = 24,
) -> str:
    """Create a signed HS256 client token proving requests come from the exam app."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "typ": CLIENT_TOKEN_TYPE,
        "sid": server_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=expire_hours)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def verify_client_token(token: str | None, *, secret: str, server_id: str) -> bool:
    """Return True only if token is a valid, unexpired client_app token for this server."""
    if not token or not isinstance(token, str):
        return False
    cleaned = token.strip()
    if not cleaned:
        return False
    try:
        payload = jwt.decode(cleaned, secret, algorithms=[JWT_ALGORITHM])
    except InvalidTokenError:
        return False
    return payload.get("typ") == CLIENT_TOKEN_TYPE and payload.get("sid") == server_id
