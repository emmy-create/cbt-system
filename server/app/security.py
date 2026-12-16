"""Password hashing and policy validation helpers using Argon2."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


MIN_PASSWORD_LENGTH = 9
_password_hasher = PasswordHasher()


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
