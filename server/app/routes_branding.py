"""Branding and first-run setup wizard API routes."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import secrets
import xml.etree.ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.catalog_helpers import (
    PERIOD_SEMESTER,
    PERIOD_TERM,
    VALID_PERIOD_TYPES,
    period_label,
)
from server.app.config import Settings
from server.app.deps import get_client_ip, get_db, get_settings_dep, require_admin
from server.app.licensing import get_licence_status
from server.app.models import Department, InstitutionSettings, User
from server.app.security import (
    hash_password,
    normalize_email,
    validate_email,
    validate_password_policy,
)


router = APIRouter(tags=["branding"])
logger = logging.getLogger("cbt.branding")

DEFAULT_INSTITUTION_NAME = "NEW HORIZONS"
DEFAULT_PRIMARY_COLOUR = "#1d4ed8"
DEFAULT_ACCENT_COLOUR = "#ffffff"
MAX_LOGO_BYTES = 1 * 1024 * 1024  # 1 MB
HEX_COLOUR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
}


def _validate_colour(value: str | None, default: str, field_name: str) -> str:
    if value is None or not value.strip():
        return default
    cleaned = value.strip().lower()
    if not HEX_COLOUR_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} must be a valid hex colour (e.g. #1d4ed8).",
        )
    return cleaned


def _detect_logo_format(data: bytes) -> tuple[str, str]:
    """Verify real image file type from file content and return (ext, media_type)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"

    # SVG validation: must be valid UTF-8 XML with an <svg> root element and no <script>.
    try:
        text = data.decode("utf-8").lstrip("\ufeff \t\r\n")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported logo file type. Allowed: png, jpg, svg.",
        ) from exc

    lowered = text.lower()
    if "<svg" in lowered and "<script" not in lowered:
        try:
            root = ET.fromstring(text)
            tag_name = root.tag.split("}")[-1].lower()
            if tag_name == "svg":
                return ".svg", "image/svg+xml"
        except ET.ParseError:
            pass

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unsupported logo file type. Allowed: png, jpg, svg.",
    )


async def _read_and_save_logo(logo: UploadFile, settings: Settings) -> str:
    """Validate uploaded logo size/type and store it inside data/branding/."""
    data = await logo.read(MAX_LOGO_BYTES + 1)
    if len(data) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded logo file is empty.",
        )
    if len(data) > MAX_LOGO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Logo file exceeds the 1 MB maximum size.",
        )

    ext, _media_type = _detect_logo_format(data)
    settings.branding_dir.mkdir(parents=True, exist_ok=True)
    for existing in settings.branding_dir.glob("logo.*"):
        try:
            existing.unlink()
        except OSError:
            pass

    filename = f"logo{ext}"
    target_path = settings.branding_dir / filename
    target_path.write_bytes(data)
    return filename


def _serialize_branding(
    inst: InstitutionSettings | None,
    settings: Settings,
    request: Request | None = None,
) -> dict:
    lic = get_licence_status(request) if request is not None else None
    lic_has_name = bool(lic is not None and lic.allows_writes and lic.school_name)
    lic_has_logo = bool(lic is not None and lic.allows_writes and lic.branded_logo_bytes is not None)
    # Include EXPIRED / WRONG_MACHINE? Only trust verified (non-INVALID) signed licence branding.
    if lic is not None and lic.status in {"VALID", "EXPIRING_SOON", "EXPIRED"}:
        lic_has_name = bool(lic.school_name)
        lic_has_logo = lic.branded_logo_bytes is not None

    if inst is None:
        return {
            "institution_name": (lic.school_name if lic_has_name and lic else None) or DEFAULT_INSTITUTION_NAME,
            "logo_url": "/branding/logo" if lic_has_logo else None,
            "primary_colour": DEFAULT_PRIMARY_COLOUR,
            "accent_colour": DEFAULT_ACCENT_COLOUR,
            "setup_complete": False,
            "registration_enabled": True,
            "period_type": PERIOD_SEMESTER,
            "period_label": period_label(PERIOD_SEMESTER),
            "branding_locked": True,
            "branding_source": "licence" if (lic_has_name or lic_has_logo) else "locked",
        }

    has_db_logo = False
    if inst.logo_path:
        candidate = (settings.branding_dir / Path(inst.logo_path).name).resolve()
        has_db_logo = candidate.is_file()

    has_logo = lic_has_logo or has_db_logo
    active_period_type = (
        PERIOD_TERM if (getattr(inst, "period_type", None) or "").upper() == PERIOD_TERM else PERIOD_SEMESTER
    )
    effective_name = (lic.school_name if lic_has_name and lic else None) or inst.name or DEFAULT_INSTITUTION_NAME
    return {
        "institution_name": effective_name,
        "logo_url": "/branding/logo" if has_logo else None,
        "primary_colour": inst.primary_colour or DEFAULT_PRIMARY_COLOUR,
        "accent_colour": inst.accent_colour or DEFAULT_ACCENT_COLOUR,
        "setup_complete": bool(inst.setup_complete),
        "registration_enabled": bool(inst.registration_enabled),
        "period_type": active_period_type,
        "period_label": period_label(active_period_type),
        "branding_locked": True,
        "branding_source": "licence" if (lic_has_name or lic_has_logo) else "locked",
    }


async def _extract_fields(request: Request) -> tuple[dict[str, str], UploadFile | None]:
    """Parse either JSON body or multipart/form-data fields plus optional logo file."""
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            raw = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid JSON payload.",
            ) from exc
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JSON payload must be an object.",
            )
        fields = {str(k): ("" if v is None else str(v)) for k, v in raw.items()}
        return fields, None

    form = await request.form()
    fields: dict[str, str] = {}
    logo_file: UploadFile | None = None
    for key, value in form.multi_items():
        if hasattr(value, "read") and key == "logo":
            if getattr(value, "filename", None):
                logo_file = value  # type: ignore[assignment]
        elif isinstance(value, str):
            fields[key] = value
    return fields, logo_file


@router.get("/api/branding")
def get_branding(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """Public endpoint returning institution branding and setup state."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    return _serialize_branding(inst, settings, request=request)


@router.get("/api/setup/status")
def get_setup_status(db: Session = Depends(get_db)) -> dict[str, bool]:
    """Public endpoint returning whether initial setup has completed."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    return {"setup_complete": bool(inst and inst.setup_complete)}


@router.get("/branding/logo")
def get_branding_logo(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    """Serve the institution logo from the signed licence, or locked fallback file."""
    lic = get_licence_status(request)
    if lic.status in {"VALID", "EXPIRING_SOON", "EXPIRED"} and lic.branded_logo_bytes is not None:
        return Response(
            content=lic.branded_logo_bytes,
            media_type=lic.branded_logo_mime or "image/png",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None or not inst.logo_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Logo not configured.")

    logo_name = Path(inst.logo_path).name
    logo_file = (settings.branding_dir / logo_name).resolve()
    branding_root = settings.branding_dir.resolve()
    if not logo_file.is_file() or logo_file.parent != branding_root:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Logo file not found.")

    media_type = _MEDIA_TYPES.get(logo_file.suffix.lower(), "application/octet-stream")
    return FileResponse(
        path=logo_file,
        media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.post("/api/setup", status_code=status.HTTP_201_CREATED)
async def run_setup_wizard(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """First-run setup wizard: creates first ADMIN, saves branding, sets setup_complete=True."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is not None and inst.setup_complete:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Initial setup has already been completed.",
        )

    fields, logo_file = await _extract_fields(request)

    if logo_file is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Institution logo is locked to the signed licence and cannot be set in the setup wizard.",
        )

    lic = get_licence_status(request)
    locked_name = (
        (lic.school_name if lic.status in {"VALID", "EXPIRING_SOON", "EXPIRED"} and lic.school_name else None)
        or (inst.name if inst is not None and inst.name else None)
        or DEFAULT_INSTITUTION_NAME
    )

    supplied_name = (fields.get("institution_name") or fields.get("name") or "").strip()
    if supplied_name and supplied_name != locked_name:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="School name is locked to the signed licence and cannot be overridden in the setup wizard.",
        )
    institution_name = locked_name

    primary_colour = _validate_colour(
        fields.get("primary_colour"), DEFAULT_PRIMARY_COLOUR, "primary_colour"
    )
    accent_colour = _validate_colour(
        fields.get("accent_colour"), DEFAULT_ACCENT_COLOUR, "accent_colour"
    )

    admin_full_name = (fields.get("admin_full_name") or fields.get("full_name") or "").strip()
    if not admin_full_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin full name is required.",
        )

    raw_email = fields.get("admin_email") or fields.get("email") or ""
    email_err = validate_email(raw_email)
    if email_err is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=email_err)
    admin_email = normalize_email(raw_email)

    admin_password = fields.get("admin_password") or fields.get("password") or ""
    pw_err = validate_password_policy(admin_password)
    if pw_err is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=pw_err)

    existing_user = db.scalar(select(User).where(User.email == admin_email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with that email already exists.",
        )

    admin = User(
        role="ADMIN",
        email=admin_email,
        full_name=admin_full_name,
        password_hash=hash_password(admin_password),
        password_prompt_pending=False,
        status="ACTIVE",
    )
    db.add(admin)
    db.flush()

    if inst is None:
        inst = InstitutionSettings(
            name=institution_name,
            logo_path=None,
            primary_colour=primary_colour,
            accent_colour=accent_colour,
            setup_complete=True,
            release_secret=secrets.token_hex(32),
        )
        db.add(inst)
    else:
        inst.primary_colour = primary_colour
        inst.accent_colour = accent_colour
        inst.setup_complete = True

    client_ip = get_client_ip(request)
    record_audit(
        db,
        user_id=admin.id,
        action="SETUP_COMPLETED",
        target="institution_settings",
        detail=f"Setup completed for {institution_name}",
        ip=client_ip,
    )
    db.commit()
    db.refresh(inst)

    logger.info("Initial setup completed for institution=%s admin_id=%s", institution_name, admin.id)
    return {
        "branding": _serialize_branding(inst, settings, request=request),
        "admin": {
            "id": admin.id,
            "role": admin.role,
            "email": admin.email,
            "full_name": admin.full_name,
        },
    }


@router.post("/api/admin/branding")
async def update_branding(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """Admin-only endpoint to update theme colours. School name and logo are locked to the signed licence."""
    fields, logo_file = await _extract_fields(request)
    if logo_file is not None or "institution_name" in fields or "name" in fields:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="School name and logo are locked to the signed licence and cannot be changed by Admin.",
        )

    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None:
        inst = InstitutionSettings(
            name=DEFAULT_INSTITUTION_NAME,
            primary_colour=DEFAULT_PRIMARY_COLOUR,
            accent_colour=DEFAULT_ACCENT_COLOUR,
            setup_complete=True,
            release_secret=secrets.token_hex(32),
        )
        db.add(inst)
        db.flush()

    changed_fields: list[str] = []
    if "primary_colour" in fields:
        inst.primary_colour = _validate_colour(
            fields["primary_colour"], DEFAULT_PRIMARY_COLOUR, "primary_colour"
        )
        changed_fields.append("primary_colour")

    if "accent_colour" in fields:
        inst.accent_colour = _validate_colour(
            fields["accent_colour"], DEFAULT_ACCENT_COLOUR, "accent_colour"
        )
        changed_fields.append("accent_colour")

    client_ip = get_client_ip(request)
    record_audit(
        db,
        user_id=admin.id,
        action="BRANDING_UPDATED",
        target="institution_settings",
        detail=f"Updated fields: {', '.join(changed_fields) if changed_fields else 'none'}",
        ip=client_ip,
    )
    db.commit()
    db.refresh(inst)

    logger.info("Branding updated by admin_id=%s fields=%s", admin.id, ",".join(changed_fields))
    return _serialize_branding(inst, settings, request=request)


class RegistrationSettingPayload(BaseModel):
    registration_enabled: bool


@router.get("/api/admin/registration-setting")
def get_registration_setting(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Admin-only endpoint returning the student registration master switch."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    enabled = True if inst is None else bool(inst.registration_enabled)
    return {"registration_enabled": enabled}


@router.post("/api/admin/registration-setting")
def update_registration_setting(
    payload: RegistrationSettingPayload,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Admin-only endpoint toggling the student registration master switch with audit log."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None:
        inst = InstitutionSettings(
            name=DEFAULT_INSTITUTION_NAME,
            primary_colour=DEFAULT_PRIMARY_COLOUR,
            accent_colour=DEFAULT_ACCENT_COLOUR,
            setup_complete=True,
            release_secret=secrets.token_hex(32),
            registration_enabled=payload.registration_enabled,
        )
        old_val = True
        db.add(inst)
    else:
        old_val = bool(inst.registration_enabled)
        inst.registration_enabled = payload.registration_enabled

    new_val = bool(inst.registration_enabled)
    record_audit(
        db,
        user_id=admin.id,
        action="REGISTRATION_SETTING_UPDATED",
        target="institution_settings",
        detail=f"registration_enabled changed from {old_val} to {new_val}",
        ip=get_client_ip(request),
    )
    db.commit()
    return {"registration_enabled": new_val}


class PeriodSettingPayload(BaseModel):
    period_type: str


@router.get("/api/admin/period-setting")
def get_period_setting(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Admin-only endpoint returning the active Semester/Term period mode."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    mode = PERIOD_TERM if inst is not None and (inst.period_type or "").upper() == PERIOD_TERM else PERIOD_SEMESTER
    return {"period_type": mode, "period_label": period_label(mode)}


@router.post("/api/admin/period-setting")
def update_period_setting(
    payload: PeriodSettingPayload,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Admin-only endpoint switching institution period mode (applies to new sessions only)."""
    mode = (payload.period_type or "").strip().upper()
    if mode not in VALID_PERIOD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Period type must be SEMESTER or TERM.",
        )

    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None:
        old_mode = PERIOD_SEMESTER
        inst = InstitutionSettings(
            name=DEFAULT_INSTITUTION_NAME,
            primary_colour=DEFAULT_PRIMARY_COLOUR,
            accent_colour=DEFAULT_ACCENT_COLOUR,
            setup_complete=True,
            release_secret=secrets.token_hex(32),
            period_type=mode,
        )
        db.add(inst)
    else:
        old_mode = (inst.period_type or PERIOD_SEMESTER).upper()
        inst.period_type = mode

    record_audit(
        db,
        user_id=admin.id,
        action="PERIOD_TYPE_UPDATED",
        target="institution_settings",
        detail=f"period_type changed from {old_mode} to {mode}",
        ip=get_client_ip(request),
    )
    db.commit()
    return {"period_type": mode, "period_label": period_label(mode)}


@router.get("/api/departments")
def list_public_departments(db: Session = Depends(get_db)) -> dict[str, list[dict]]:
    """Shared list of departments for dropdowns (New Tutor, Edit Tutor, New Course, Registration)."""
    rows = db.scalars(select(Department).order_by(Department.name_norm.asc())).all()
    return {"items": [{"id": d.id, "name": d.name} for d in rows]}
