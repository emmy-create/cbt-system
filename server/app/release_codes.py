"""Shared one-time release-code generation and verification (Section 9).

Uses HMAC-SHA256 keyed with the institution's release secret over:
    CBT-REL-V1|<PURPOSE>|<PC_NAME>|<REQUEST_CODE>|<BUCKET>

There is no fixed PIN anywhere in this module. Never log release code values.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.models import InstitutionSettings


ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 unambiguous chars (no 0/O/1/I)
REQUEST_CODE_LENGTH = 6
RELEASE_CODE_LENGTH = 8
BUCKET_SECONDS = 30
TTL_SECONDS = 300  # 5 minutes
WINDOW_BUCKETS = TTL_SECONDS // BUCKET_SECONDS  # 10 buckets
VALID_PURPOSES = ("NETWORK", "EXIT")
MESSAGE_PREFIX = "CBT-REL-V1"


def normalize_purpose(purpose: str) -> str:
    """Normalize and validate release purpose (NETWORK or EXIT)."""
    cleaned = str(purpose or "").strip().upper()
    if cleaned not in VALID_PURPOSES:
        raise ValueError(f"Purpose must be one of {', '.join(VALID_PURPOSES)}.")
    return cleaned


def normalize_pc_name(computer_name: str) -> str:
    """Normalize a PC hostname for deterministic HMAC binding."""
    cleaned = str(computer_name or "").strip().upper()
    if not cleaned:
        raise ValueError("PC name is required.")
    return cleaned


def normalize_code(value: str) -> str:
    """Strip spaces/hyphens and uppercase a request or release code."""
    return str(value or "").strip().upper().replace("-", "").replace(" ", "")


def format_release_code(raw: str) -> str:
    """Format an 8-character release code as XXXX-XXXX for easy reading."""
    cleaned = normalize_code(raw)
    if len(cleaned) == RELEASE_CODE_LENGTH:
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return cleaned


def generate_request_code(length: int = REQUEST_CODE_LENGTH) -> str:
    """Generate a short random request code using a CSPRNG."""
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def time_bucket(now_seconds: float | None = None) -> int:
    """Return the 30-second time bucket for the given Unix timestamp."""
    ts = time.time() if now_seconds is None else float(now_seconds)
    return int(ts // BUCKET_SECONDS)


def _derive_code_for_bucket(
    *,
    secret: str,
    purpose: str,
    computer_name: str,
    request_code: str,
    bucket: int,
) -> str:
    if not secret:
        raise ValueError("Release secret is not configured.")
    message = f"{MESSAGE_PREFIX}|{purpose}|{computer_name}|{request_code}|{bucket}".encode(
        "utf-8"
    )
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return "".join(ALPHABET[digest[i] & 0x1F] for i in range(RELEASE_CODE_LENGTH))


def generate_release_code(
    *,
    secret: str,
    purpose: str,
    computer_name: str,
    request_code: str,
    now_seconds: float | None = None,
) -> str:
    """Generate a formatted one-time release code bound to PC, request, purpose, and time."""
    norm_purpose = normalize_purpose(purpose)
    norm_pc = normalize_pc_name(computer_name)
    norm_req = normalize_code(request_code)
    if not norm_req:
        raise ValueError("Request code is required.")
    bucket = time_bucket(now_seconds)
    raw = _derive_code_for_bucket(
        secret=secret,
        purpose=norm_purpose,
        computer_name=norm_pc,
        request_code=norm_req,
        bucket=bucket,
    )
    return format_release_code(raw)


def verify_release_code(
    *,
    secret: str,
    purpose: str,
    computer_name: str,
    request_code: str,
    candidate_code: str,
    now_seconds: float | None = None,
    used_codes: Collection[str] | None = None,
) -> tuple[bool, str]:
    """Verify a release code offline within the 5-minute window.

    Returns (is_valid, reason). Never include the candidate code in reason.
    """
    if not secret:
        return False, "Client is not ready to verify release codes yet."
    try:
        norm_purpose = normalize_purpose(purpose)
        norm_pc = normalize_pc_name(computer_name)
    except ValueError as exc:
        return False, str(exc)

    norm_req = normalize_code(request_code)
    norm_candidate = normalize_code(candidate_code)
    if not norm_req or len(norm_candidate) != RELEASE_CODE_LENGTH:
        return False, "Invalid release code format."

    if used_codes is not None and norm_candidate in used_codes:
        return False, "This release code has already been used."

    current = time_bucket(now_seconds)
    matched = False
    for offset in range(WINDOW_BUCKETS):
        expected = _derive_code_for_bucket(
            secret=secret,
            purpose=norm_purpose,
            computer_name=norm_pc,
            request_code=norm_req,
            bucket=current - offset,
        )
        if hmac.compare_digest(expected, norm_candidate):
            matched = True

    if not matched:
        return False, "Invalid or expired release code."

    return True, "ok"


def get_or_create_release_secret(db: Session) -> str:
    """Return institution_settings.release_secret, creating a row/secret if missing."""
    inst = db.execute(select(InstitutionSettings).limit(1)).scalar_one_or_none()
    if inst is None:
        inst = InstitutionSettings(
            name="NEW HORIZONS",
            primary_colour="#1d4ed8",
            accent_colour="#ffffff",
            setup_complete=False,
            release_secret=secrets.token_hex(32),
        )
        db.add(inst)
        db.commit()
        db.refresh(inst)
        return inst.release_secret

    if not inst.release_secret:
        inst.release_secret = secrets.token_hex(32)
        db.commit()
        db.refresh(inst)
    return inst.release_secret
