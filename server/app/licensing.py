"""Offline Ed25519 licensing verification, machine ID, and gentle enforcement."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
from typing import Any
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.app.licence_public_key import LICENCE_PUBLIC_KEY_B64
from server.app.models import Student, User

MAX_LICENCE_FILE_BYTES = 1024 * 1024  # 1 MB (allows base64-encoded 500 KB PNG/JPG logo)
MAX_BRANDING_LOGO_BYTES = 500 * 1024  # 500 KB
MAX_RESET_FILE_BYTES = 32 * 1024  # 32 KB
OWNER_RESET_PURPOSE = "owner_reset"
OWNER_RESET_MAX_DAYS = 7
EXPIRY_WARNING_DAYS = 30
ALLOWED_LICENCE_EXTENSIONS = {".lic", ".json"}
ALLOWED_RESET_EXTENSIONS = {".reset", ".json"}

_REQUIRED_PAYLOAD_FIELDS = (
    "customer_name",
    "edition",
    "machine_id",
    "issued_at",
    "expiry_date",
    "max_tutors",
    "max_students",
    "features",
)

_STATUS_MESSAGES = {
    "VALID": "Licence is active.",
    "EXPIRING_SOON": "Licence is active, but expiring soon. Please renew.",
    "EXPIRED": "Licence has expired. Creating new tutors, courses, exams, and students is paused. Active exams and results remain available.",
    "MISSING": "No licence file is installed. Creating new tutors, courses, exams, and students is paused. Active exams and results remain available.",
    "WRONG_MACHINE": "This licence is issued for a different server PC. Creating new tutors, courses, exams, and students is paused.",
    "INVALID": "The installed licence file is invalid or tampered with. Creating new tutors, courses, exams, and students is paused.",
}

_STATUS_LABELS = {
    "VALID": "Valid",
    "EXPIRING_SOON": "Expiring soon",
    "EXPIRED": "Expired",
    "MISSING": "Missing",
    "WRONG_MACHINE": "Wrong machine",
    "INVALID": "Invalid",
}

_cached_machine_id: str | None = None


def _windows_machine_guid() -> str:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(value).strip()
    except Exception:
        return ""


def _windows_cim_value(class_name: str, property_name: str) -> str:
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"(Get-CimInstance -ClassName {class_name}).{property_name}",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0:
            lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
            return lines[0] if lines else ""
    except Exception:
        return ""
    return ""


def compute_machine_id() -> str:
    """Compute a stable, hashed machine ID formatted as CBT-XXXX-XXXX-XXXX-XXXX."""
    parts: list[str] = []
    if sys.platform.startswith("win"):
        guid = _windows_machine_guid()
        if guid:
            parts.append(f"guid:{guid.lower()}")
        cs_uuid = _windows_cim_value("Win32_ComputerSystemProduct", "UUID")
        if cs_uuid and cs_uuid.lower() not in {"ffffffff-ffff-ffff-ffff-ffffffffffff", ""}:
            parts.append(f"uuid:{cs_uuid.lower()}")
        bios_serial = _windows_cim_value("Win32_BIOS", "SerialNumber")
        if bios_serial:
            parts.append(f"bios:{bios_serial.lower()}")

    if not parts:
        parts.append(f"node:{uuid.getnode()}")
        parts.append(f"host:{platform.node().lower()}")
        parts.append(f"arch:{platform.machine().lower()}")

    parts.sort()
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest().upper()[:16]
    return f"CBT-{digest[0:4]}-{digest[4:8]}-{digest[8:12]}-{digest[12:16]}"


def get_machine_id(request: Request | None = None) -> str:
    """Return the cached machine ID (or app.state override for tests)."""
    if request is not None:
        override = getattr(request.app.state, "machine_id_override", None)
        if override:
            return str(override).strip().upper()
    global _cached_machine_id
    if _cached_machine_id is None:
        _cached_machine_id = compute_machine_id()
    return _cached_machine_id


def canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    """Serialize licence payload deterministically for Ed25519 verification."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def _load_public_key(public_key_b64: str) -> Ed25519PublicKey:
    raw = base64.b64decode(public_key_b64.strip())
    if len(raw) != 32:
        raise ValueError("Invalid Ed25519 public key length.")
    return Ed25519PublicKey.from_public_bytes(raw)


def _detect_signed_logo_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


@dataclass(frozen=True)
class LicenceInfo:
    status: str  # VALID, EXPIRING_SOON, EXPIRED, MISSING, WRONG_MACHINE, INVALID
    label: str
    message: str
    machine_id: str
    is_dev_licence: bool = False
    customer_name: str | None = None
    edition: str | None = None
    licensed_machine_id: str | None = None
    issued_at: str | None = None
    expiry_date: str | None = None
    days_remaining: int | None = None
    max_tutors: int | None = None
    max_students: int | None = None
    features: tuple[str, ...] = ()
    school_name: str | None = None
    branded_logo_mime: str | None = None
    branded_logo_bytes: bytes | None = None

    @property
    def allows_writes(self) -> bool:
        return self.status in {"VALID", "EXPIRING_SOON"}

    @property
    def warn_expiring(self) -> bool:
        return self.status == "EXPIRING_SOON"

    @property
    def has_branding(self) -> bool:
        return bool(self.school_name or self.branded_logo_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "status_label": self.label,
            "message": self.message,
            "allows_writes": self.allows_writes,
            "warn_expiring": self.warn_expiring,
            "is_dev_licence": self.is_dev_licence,
            "machine_id": self.machine_id,
            "customer_name": self.customer_name,
            "edition": self.edition,
            "licensed_machine_id": self.licensed_machine_id,
            "issued_at": self.issued_at,
            "expiry_date": self.expiry_date,
            "days_remaining": self.days_remaining,
            "max_tutors": self.max_tutors,
            "max_students": self.max_students,
            "features": list(self.features),
            "has_branding": self.has_branding,
            "school_name": self.school_name,
            "has_branded_logo": self.branded_logo_bytes is not None,
            "branded_logo_mime": self.branded_logo_mime,
        }


def _dev_licence(machine_id: str) -> LicenceInfo:
    return LicenceInfo(
        status="VALID",
        label="Valid (Dev)",
        message="Development mode licence is active (CBT_DEV=1). Disabled in production.",
        machine_id=machine_id,
        is_dev_licence=True,
        customer_name="Development Environment",
        edition="DEV",
        licensed_machine_id=machine_id,
        issued_at=date.today().isoformat(),
        expiry_date=None,
        days_remaining=None,
        max_tutors=None,
        max_students=None,
        features=("exam_engine", "collector", "network_assist"),
    )


def verify_licence_bytes(
    raw_bytes: bytes,
    *,
    machine_id: str,
    public_key_b64: str = LICENCE_PUBLIC_KEY_B64,
    today: date | None = None,
) -> LicenceInfo:
    """Verify raw licence file bytes offline against the embedded Ed25519 public key."""
    if len(raw_bytes) > MAX_LICENCE_FILE_BYTES:
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence file exceeds the maximum allowed size (1 MB).",
            machine_id=machine_id,
        )

    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence file is not valid UTF-8 JSON.",
            machine_id=machine_id,
        )

    if not isinstance(envelope, dict):
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message=_STATUS_MESSAGES["INVALID"],
            machine_id=machine_id,
        )

    payload = envelope.get("payload")
    sig_b64 = envelope.get("signature")
    if not isinstance(payload, dict) or not isinstance(sig_b64, str) or not sig_b64.strip():
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence file is missing payload or signature.",
            machine_id=machine_id,
        )

    try:
        signature = base64.b64decode(sig_b64.strip(), validate=True)
        public_key = _load_public_key(public_key_b64)
        public_key.verify(signature, canonical_payload_bytes(payload))
    except (InvalidSignature, ValueError):
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence signature verification failed. The file may have been tampered with.",
            machine_id=machine_id,
        )

    for field in _REQUIRED_PAYLOAD_FIELDS:
        if field not in payload:
            return LicenceInfo(
                status="INVALID",
                label=_STATUS_LABELS["INVALID"],
                message=f"Licence file is missing required field: {field}.",
                machine_id=machine_id,
            )

    customer_name = str(payload["customer_name"]).strip()
    edition = str(payload["edition"]).strip()
    licensed_machine_id = str(payload["machine_id"]).strip().upper()
    issued_at = str(payload["issued_at"]).strip()
    expiry_raw = str(payload["expiry_date"]).strip()

    try:
        date.fromisoformat(issued_at)
        expiry_date = date.fromisoformat(expiry_raw)
        max_tutors = int(payload["max_tutors"])
        max_students = int(payload["max_students"])
    except (TypeError, ValueError):
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence file contains invalid dates or limits.",
            machine_id=machine_id,
        )

    if max_tutors < 1 or max_students < 1 or not isinstance(payload["features"], list):
        return LicenceInfo(
            status="INVALID",
            label=_STATUS_LABELS["INVALID"],
            message="Licence file contains invalid limits or features.",
            machine_id=machine_id,
        )

    features = tuple(str(item).strip() for item in payload["features"] if str(item).strip())
    school_name: str | None = None
    branded_logo_mime: str | None = None
    branded_logo_bytes: bytes | None = None

    raw_branding = payload.get("branding")
    if raw_branding is not None:
        if not isinstance(raw_branding, dict):
            return LicenceInfo(
                status="INVALID",
                label=_STATUS_LABELS["INVALID"],
                message="Licence branding section is invalid.",
                machine_id=machine_id,
            )
        if "school_name" in raw_branding and raw_branding["school_name"] is not None:
            cleaned_school = str(raw_branding["school_name"]).strip()
            if not cleaned_school:
                return LicenceInfo(
                    status="INVALID",
                    label=_STATUS_LABELS["INVALID"],
                    message="Licence branding school_name cannot be empty.",
                    machine_id=machine_id,
                )
            school_name = cleaned_school
        if raw_branding.get("logo_b64"):
            raw_logo_b64 = str(raw_branding["logo_b64"]).strip()
            try:
                decoded_logo = base64.b64decode(raw_logo_b64, validate=True)
            except ValueError:
                return LicenceInfo(
                    status="INVALID",
                    label=_STATUS_LABELS["INVALID"],
                    message="Licence branding logo data is not valid base64.",
                    machine_id=machine_id,
                )
            if len(decoded_logo) == 0 or len(decoded_logo) > MAX_BRANDING_LOGO_BYTES:
                return LicenceInfo(
                    status="INVALID",
                    label=_STATUS_LABELS["INVALID"],
                    message="Licence branding logo must be between 1 byte and 500 KB.",
                    machine_id=machine_id,
                )
            detected_mime = _detect_signed_logo_mime(decoded_logo)
            if detected_mime is None:
                return LicenceInfo(
                    status="INVALID",
                    label=_STATUS_LABELS["INVALID"],
                    message="Licence branding logo must be a PNG or JPG image.",
                    machine_id=machine_id,
                )
            declared_mime = str(raw_branding.get("logo_mime") or "").strip().lower()
            if declared_mime and declared_mime != detected_mime:
                return LicenceInfo(
                    status="INVALID",
                    label=_STATUS_LABELS["INVALID"],
                    message="Licence branding logo MIME type does not match image content.",
                    machine_id=machine_id,
                )
            branded_logo_mime = detected_mime
            branded_logo_bytes = decoded_logo

    ref_today = today or date.today()
    days_remaining = (expiry_date - ref_today).days

    if licensed_machine_id != machine_id.strip().upper():
        return LicenceInfo(
            status="WRONG_MACHINE",
            label=_STATUS_LABELS["WRONG_MACHINE"],
            message=_STATUS_MESSAGES["WRONG_MACHINE"],
            machine_id=machine_id,
            customer_name=customer_name,
            edition=edition,
            licensed_machine_id=licensed_machine_id,
            issued_at=issued_at,
            expiry_date=expiry_raw,
            days_remaining=days_remaining,
            max_tutors=max_tutors,
            max_students=max_students,
            features=features,
            school_name=school_name,
            branded_logo_mime=branded_logo_mime,
            branded_logo_bytes=branded_logo_bytes,
        )

    if days_remaining < 0:
        return LicenceInfo(
            status="EXPIRED",
            label=_STATUS_LABELS["EXPIRED"],
            message=_STATUS_MESSAGES["EXPIRED"],
            machine_id=machine_id,
            customer_name=customer_name,
            edition=edition,
            licensed_machine_id=licensed_machine_id,
            issued_at=issued_at,
            expiry_date=expiry_raw,
            days_remaining=days_remaining,
            max_tutors=max_tutors,
            max_students=max_students,
            features=features,
            school_name=school_name,
            branded_logo_mime=branded_logo_mime,
            branded_logo_bytes=branded_logo_bytes,
        )

    if days_remaining <= EXPIRY_WARNING_DAYS:
        day_word = "day" if days_remaining == 1 else "days"
        return LicenceInfo(
            status="EXPIRING_SOON",
            label=_STATUS_LABELS["EXPIRING_SOON"],
            message=f"Licence expires in {days_remaining} {day_word} ({expiry_raw}). Please renew offline soon.",
            machine_id=machine_id,
            customer_name=customer_name,
            edition=edition,
            licensed_machine_id=licensed_machine_id,
            issued_at=issued_at,
            expiry_date=expiry_raw,
            days_remaining=days_remaining,
            max_tutors=max_tutors,
            max_students=max_students,
            features=features,
            school_name=school_name,
            branded_logo_mime=branded_logo_mime,
            branded_logo_bytes=branded_logo_bytes,
        )

    return LicenceInfo(
        status="VALID",
        label=_STATUS_LABELS["VALID"],
        message=_STATUS_MESSAGES["VALID"],
        machine_id=machine_id,
        customer_name=customer_name,
        edition=edition,
        licensed_machine_id=licensed_machine_id,
        issued_at=issued_at,
        expiry_date=expiry_raw,
        days_remaining=days_remaining,
        max_tutors=max_tutors,
        max_students=max_students,
        features=features,
        school_name=school_name,
        branded_logo_mime=branded_logo_mime,
        branded_logo_bytes=branded_logo_bytes,
    )


def get_licence_status(request: Request) -> LicenceInfo:
    """Evaluate the currently installed licence file for this server request."""
    cfg = request.app.state.settings
    machine_id = get_machine_id(request)
    pub_key = getattr(request.app.state, "licence_public_key_b64", LICENCE_PUBLIC_KEY_B64)
    lic_path: Path = cfg.licence_path

    if lic_path.exists():
        try:
            raw = lic_path.read_bytes()
        except OSError:
            return LicenceInfo(
                status="INVALID",
                label=_STATUS_LABELS["INVALID"],
                message="Could not read the installed licence file.",
                machine_id=machine_id,
            )
        return verify_licence_bytes(raw, machine_id=machine_id, public_key_b64=pub_key)

    if cfg.dev:
        return _dev_licence(machine_id)

    return LicenceInfo(
        status="MISSING",
        label=_STATUS_LABELS["MISSING"],
        message=_STATUS_MESSAGES["MISSING"],
        machine_id=machine_id,
    )


def ensure_licence_allows_write(request: Request, action_label: str) -> LicenceInfo:
    """Block creating new resources when the licence is missing, expired, wrong-machine, or invalid."""
    info = get_licence_status(request)
    if not info.allows_writes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Licence {info.label.lower()}: cannot {action_label}. {info.message}",
        )
    return info


def ensure_tutor_limit(request: Request, db: Session, adding: int = 1) -> LicenceInfo:
    """Ensure the licence is active and adding tutors will not exceed max_tutors."""
    info = ensure_licence_allows_write(request, "create a new tutor")
    if info.max_tutors is None:
        return info
    current_count = db.execute(
        select(func.count(User.id)).where(
            User.role == "TUTOR",
            User.status != "ARCHIVED",
        )
    ).scalar_one()
    if current_count + adding > info.max_tutors:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Licence limit reached: maximum {info.max_tutors} tutors allowed "
                f"(currently {current_count})."
            ),
        )
    return info


def ensure_student_limit(request: Request, db: Session, adding: int = 1) -> LicenceInfo:
    """Ensure the licence is active and adding students will not exceed max_students."""
    info = ensure_licence_allows_write(request, "add new students")
    if info.max_students is None or adding <= 0:
        return info
    current_count = db.execute(select(func.count(Student.id))).scalar_one()
    if current_count + adding > info.max_students:
        remaining = max(0, info.max_students - current_count)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Licence limit reached: maximum {info.max_students} students allowed "
                f"(currently {current_count}, {remaining} remaining)."
            ),
        )
    return info


@dataclass(frozen=True)
class OwnerResetCheck:
    valid: bool
    error: str | None = None
    reset_id: str | None = None
    machine_id: str | None = None
    issued_at: str | None = None
    expires_at: str | None = None


def _parse_iso_datetime(raw: str) -> datetime:
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def verify_owner_reset_bytes(
    raw_bytes: bytes,
    *,
    machine_id: str,
    public_key_b64: str = LICENCE_PUBLIC_KEY_B64,
    now: datetime | None = None,
) -> OwnerResetCheck:
    """Verify a signed one-time owner password reset file offline."""
    if len(raw_bytes) == 0:
        return OwnerResetCheck(valid=False, error="Owner reset file is empty.")
    if len(raw_bytes) > MAX_RESET_FILE_BYTES:
        return OwnerResetCheck(valid=False, error="Owner reset file exceeds maximum size (32 KB).")

    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return OwnerResetCheck(valid=False, error="Owner reset file is not valid UTF-8 JSON.")

    if not isinstance(envelope, dict):
        return OwnerResetCheck(valid=False, error="Owner reset file format is invalid.")

    payload = envelope.get("payload")
    sig_b64 = envelope.get("signature")
    if not isinstance(payload, dict) or not isinstance(sig_b64, str) or not sig_b64.strip():
        return OwnerResetCheck(valid=False, error="Owner reset file is missing payload or signature.")

    try:
        signature = base64.b64decode(sig_b64.strip(), validate=True)
        public_key = _load_public_key(public_key_b64)
        public_key.verify(signature, canonical_payload_bytes(payload))
    except (InvalidSignature, ValueError):
        return OwnerResetCheck(
            valid=False,
            error="Owner reset signature verification failed. The file may have been altered.",
        )

    purpose = str(payload.get("purpose") or "").strip().lower()
    if purpose != OWNER_RESET_PURPOSE:
        return OwnerResetCheck(valid=False, error="This signed file is not an owner reset file.")

    reset_id = str(payload.get("reset_id") or "").strip()
    if not reset_id or len(reset_id) > 128:
        return OwnerResetCheck(valid=False, error="Owner reset file is missing a valid reset_id.")

    file_machine_id = str(payload.get("machine_id") or "").strip().upper()
    if not file_machine_id or file_machine_id != machine_id.strip().upper():
        return OwnerResetCheck(
            valid=False,
            error="This owner reset file is issued for a different server PC.",
            reset_id=reset_id,
            machine_id=file_machine_id or None,
        )

    issued_raw = str(payload.get("issued_at") or "").strip()
    expires_raw = str(payload.get("expires_at") or "").strip()
    try:
        issued_dt = _parse_iso_datetime(issued_raw)
        expires_dt = _parse_iso_datetime(expires_raw)
    except ValueError:
        return OwnerResetCheck(valid=False, error="Owner reset file contains invalid timestamps.")

    if expires_dt <= issued_dt:
        return OwnerResetCheck(valid=False, error="Owner reset file expiry is invalid.")
    if expires_dt - issued_dt > timedelta(days=OWNER_RESET_MAX_DAYS, minutes=5):
        return OwnerResetCheck(
            valid=False,
            error=f"Owner reset file validity exceeds {OWNER_RESET_MAX_DAYS} days.",
        )

    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if ref_now > expires_dt:
        return OwnerResetCheck(
            valid=False,
            error="This owner reset file has expired.",
            reset_id=reset_id,
            machine_id=file_machine_id,
            issued_at=issued_raw,
            expires_at=expires_raw,
        )

    return OwnerResetCheck(
        valid=True,
        reset_id=reset_id,
        machine_id=file_machine_id,
        issued_at=issued_raw,
        expires_at=expires_raw,
    )
