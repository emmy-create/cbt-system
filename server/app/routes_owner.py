"""Owner Access API: hidden settings unlock, signed one-time reset, password change, licence & branding."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
import jwt
from jwt import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.config import Settings
from server.app.deps import get_client_ip, get_db, get_settings_dep, require_admin
from server.app.licence_public_key import LICENCE_PUBLIC_KEY_B64
from server.app.licensing import (
    ALLOWED_LICENCE_EXTENSIONS,
    ALLOWED_RESET_EXTENSIONS,
    MAX_LICENCE_FILE_BYTES,
    MAX_RESET_FILE_BYTES,
    get_licence_status,
    get_machine_id,
    verify_licence_bytes,
    verify_owner_reset_bytes,
)
from server.app.models import InstitutionSettings, UsedOwnerReset, User
from server.app.routes_branding import _serialize_branding
from server.app.security import (
    JWT_ALGORITHM,
    hash_password,
    validate_password_policy,
    verify_password,
)

router = APIRouter(prefix="/api/owner", tags=["owner"])

OWNER_TOKEN_HEADER = "X-CBT-Owner-Token"
OWNER_TOKEN_TYPE = "owner_access"
OWNER_MAX_FAILED_ATTEMPTS = 6
OWNER_LOCKOUT_MINUTES = 15
OWNER_IDLE_MINUTES = 10


def _ensure_aware_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_or_create_settings(db: Session) -> InstitutionSettings:
    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None:
        inst = InstitutionSettings(
            setup_complete=False,
            release_secret=secrets.token_hex(32),
        )
        db.add(inst)
        db.flush()
    return inst


def _create_owner_token(admin_id: int, jti: str, secret: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "typ": OWNER_TOKEN_TYPE,
        "sub": str(admin_id),
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=8)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def is_valid_owner_session(request: Request, db: Session, admin: User) -> bool:
    """Return True if the request carries an active, non-idle owner session token."""
    raw_token = request.headers.get(OWNER_TOKEN_HEADER, "").strip()
    if not raw_token:
        return False
    secret = request.app.state.jwt_secret
    try:
        payload = jwt.decode(raw_token, secret, algorithms=[JWT_ALGORITHM])
    except InvalidTokenError:
        return False

    if payload.get("typ") != OWNER_TOKEN_TYPE:
        return False
    if str(payload.get("sub")) != str(admin.id):
        return False
    jti = str(payload.get("jti") or "")
    if not jti:
        return False

    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is None or not inst.owner_session_token_id or inst.owner_session_token_id != jti:
        return False

    last_active = _ensure_aware_utc(inst.owner_last_active_at)
    now = datetime.now(timezone.utc)
    if last_active is None or (now - last_active) > timedelta(minutes=OWNER_IDLE_MINUTES):
        inst.owner_session_token_id = None
        inst.owner_last_active_at = None
        db.commit()
        return False

    inst.owner_last_active_at = now
    db.commit()
    return True


def require_owner_session(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency enforcing an active, non-idle owner access session."""
    if not is_valid_owner_session(request, db, admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner access is locked. Please unlock Owner Access in Settings.",
        )
    return admin


def clear_owner_session(db: Session) -> None:
    """Invalidate any active owner access session (used on Close or Admin logout)."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is not None and (inst.owner_session_token_id or inst.owner_last_active_at):
        inst.owner_session_token_id = None
        inst.owner_last_active_at = None
        db.commit()


class OwnerLoginPayload(BaseModel):
    password: str


class OwnerChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str


@router.get("/status")
def owner_status(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Return owner setup/lockout state without exposing secrets."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    now = datetime.now(timezone.utc)
    configured = bool(inst and inst.owner_password_hash)
    locked_until = _ensure_aware_utc(inst.owner_locked_until) if inst else None
    locked = bool(locked_until and locked_until > now)
    failed = int(inst.owner_failed_attempts or 0) if inst else 0
    if locked_until and locked_until <= now:
        failed = 0
        locked_until = None
    active_session = is_valid_owner_session(request, db, admin)
    return {
        "configured": configured,
        "locked": locked,
        "locked_until": locked_until.isoformat() if locked_until else None,
        "remaining_attempts": max(0, OWNER_MAX_FAILED_ATTEMPTS - failed),
        "idle_minutes": OWNER_IDLE_MINUTES,
        "session_active": active_session,
        "machine_id": get_machine_id(request),
    }


@router.post("/login")
def owner_login(
    payload: OwnerLoginPayload,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Verify the owner password with Argon2 and lockout (6 failed tries -> 15 min lock)."""
    inst = _get_or_create_settings(db)
    client_ip = get_client_ip(request)
    now = datetime.now(timezone.utc)

    if not inst.owner_password_hash:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner password is not set up yet. Upload a signed owner-reset file to set it.",
        )

    locked_until = _ensure_aware_utc(inst.owner_locked_until)
    if locked_until and locked_until > now:
        remaining_secs = int((locked_until - now).total_seconds())
        remaining_mins = max(1, (remaining_secs + 59) // 60)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"Owner Access is locked due to too many failed attempts. Try again in {remaining_mins} minute(s).",
        )
    if locked_until and locked_until <= now:
        inst.owner_failed_attempts = 0
        inst.owner_locked_until = None

    if not verify_password(payload.password or "", inst.owner_password_hash):
        inst.owner_failed_attempts = int(inst.owner_failed_attempts or 0) + 1
        if inst.owner_failed_attempts >= OWNER_MAX_FAILED_ATTEMPTS:
            inst.owner_locked_until = now + timedelta(minutes=OWNER_LOCKOUT_MINUTES)
            record_audit(
                db,
                user_id=admin.id,
                action="OWNER_LOCKED",
                target="owner_access",
                detail=f"Locked for {OWNER_LOCKOUT_MINUTES} minutes after {inst.owner_failed_attempts} failed attempts.",
                ip=client_ip,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"Too many failed attempts. Owner Access is locked for {OWNER_LOCKOUT_MINUTES} minutes.",
            )
        remaining = OWNER_MAX_FAILED_ATTEMPTS - inst.owner_failed_attempts
        record_audit(
            db,
            user_id=admin.id,
            action="OWNER_LOGIN_FAILED",
            target="owner_access",
            detail=f"Failed owner login attempt ({inst.owner_failed_attempts}/{OWNER_MAX_FAILED_ATTEMPTS}).",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Incorrect owner password. {remaining} attempt(s) remaining before lockout.",
        )

    jti = secrets.token_urlsafe(24)
    inst.owner_failed_attempts = 0
    inst.owner_locked_until = None
    inst.owner_session_token_id = jti
    inst.owner_last_active_at = now
    record_audit(
        db,
        user_id=admin.id,
        action="OWNER_LOGIN_OK",
        target="owner_access",
        detail="Owner Access unlocked.",
        ip=client_ip,
    )
    db.commit()

    token = _create_owner_token(admin.id, jti, request.app.state.jwt_secret)
    return {
        "owner_token": token,
        "idle_minutes": OWNER_IDLE_MINUTES,
    }


@router.post("/reset")
async def owner_reset_password(
    request: Request,
    reset_file: UploadFile = File(...),
    new_password: str = Form(...),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """First-time setup or reset of owner password using a signed one-time reset file."""
    client_ip = get_client_ip(request)
    filename = Path(reset_file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_RESET_EXTENSIONS:
        record_audit(
            db,
            user_id=admin.id,
            action="OWNER_RESET_REJECTED",
            target="owner_access",
            detail="Rejected: unsupported reset file type.",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .reset or .json owner-reset files are allowed.",
        )

    raw = await reset_file.read(MAX_RESET_FILE_BYTES + 1)
    if len(raw) > MAX_RESET_FILE_BYTES:
        record_audit(
            db,
            user_id=admin.id,
            action="OWNER_RESET_REJECTED",
            target="owner_access",
            detail="Rejected: reset file too large.",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Owner reset file is too large (maximum 32 KB).",
        )

    pw_err = validate_password_policy(new_password)
    if pw_err is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=pw_err)

    machine_id = get_machine_id(request)
    pub_key = getattr(request.app.state, "licence_public_key_b64", LICENCE_PUBLIC_KEY_B64)
    checked = verify_owner_reset_bytes(raw, machine_id=machine_id, public_key_b64=pub_key)
    if not checked.valid or not checked.reset_id:
        record_audit(
            db,
            user_id=admin.id,
            action="OWNER_RESET_REJECTED",
            target="owner_access",
            detail=f"Rejected: {checked.error or 'invalid reset file'}",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=checked.error or "Invalid owner reset file.",
        )

    already_used = db.get(UsedOwnerReset, checked.reset_id)
    if already_used is not None:
        record_audit(
            db,
            user_id=admin.id,
            action="OWNER_RESET_REJECTED",
            target="owner_access",
            detail="Rejected: reset file has already been used.",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This owner reset file has already been used.",
        )

    inst = _get_or_create_settings(db)
    was_configured = bool(inst.owner_password_hash)
    inst.owner_password_hash = hash_password(new_password)
    inst.owner_failed_attempts = 0
    inst.owner_locked_until = None
    inst.owner_session_token_id = None
    inst.owner_last_active_at = None

    db.add(
        UsedOwnerReset(
            reset_id=checked.reset_id,
            machine_id=machine_id,
            used_by_ip=client_ip,
        )
    )
    record_audit(
        db,
        user_id=admin.id,
        action="OWNER_PASSWORD_RESET" if was_configured else "OWNER_PASSWORD_INITIALIZED",
        target="owner_access",
        detail=f"Owner password set using signed reset_id={checked.reset_id}.",
        ip=client_ip,
    )
    db.commit()
    return {
        "ok": True,
        "message": "Owner password has been set. You can now unlock Owner Access with your new password.",
    }


@router.post("/change-password")
def owner_change_password(
    payload: OwnerChangePasswordPayload,
    request: Request,
    admin: User = Depends(require_owner_session),
    db: Session = Depends(get_db),
) -> dict:
    """Change the owner password while Owner Access is unlocked."""
    inst = _get_or_create_settings(db)
    if not inst.owner_password_hash or not verify_password(
        payload.current_password or "", inst.owner_password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current owner password is incorrect.",
        )

    pw_err = validate_password_policy(payload.new_password)
    if pw_err is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=pw_err)

    inst.owner_password_hash = hash_password(payload.new_password)
    record_audit(
        db,
        user_id=admin.id,
        action="OWNER_PASSWORD_CHANGED",
        target="owner_access",
        detail="Owner password changed.",
        ip=get_client_ip(request),
    )
    db.commit()
    return {"ok": True, "message": "Owner password updated."}


@router.post("/close")
def owner_close(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Close and lock the active Owner Access session."""
    clear_owner_session(db)
    record_audit(
        db,
        user_id=admin.id,
        action="OWNER_CLOSED",
        target="owner_access",
        detail="Owner Access closed and locked.",
        ip=get_client_ip(request),
    )
    db.commit()
    return {"ok": True}


@router.get("/details")
def owner_details(
    request: Request,
    _admin: User = Depends(require_owner_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """Return full licence and read-only institution branding details (Owner Access only)."""
    inst = db.scalar(select(InstitutionSettings).limit(1))
    return {
        "licence": get_licence_status(request).to_dict(),
        "branding": _serialize_branding(inst, settings, request=request),
    }


@router.post("/licence/upload")
async def owner_upload_licence(
    request: Request,
    file: UploadFile = File(...),
    admin: User = Depends(require_owner_session),
    db: Session = Depends(get_db),
) -> dict:
    """Install or re-upload a signed licence file while Owner Access is unlocked."""
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    client_ip = get_client_ip(request)
    if ext not in ALLOWED_LICENCE_EXTENSIONS:
        record_audit(
            db,
            user_id=admin.id,
            action="LICENCE_UPLOAD_REJECTED",
            target="licence",
            detail="Rejected: unsupported file type.",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .lic or .json licence files are allowed.",
        )

    raw = await file.read(MAX_LICENCE_FILE_BYTES + 1)
    if len(raw) > MAX_LICENCE_FILE_BYTES:
        record_audit(
            db,
            user_id=admin.id,
            action="LICENCE_UPLOAD_REJECTED",
            target="licence",
            detail="Rejected: file too large (max 1 MB).",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Licence file is too large (maximum 1 MB).",
        )

    machine_id = get_machine_id(request)
    pub_key = getattr(request.app.state, "licence_public_key_b64", LICENCE_PUBLIC_KEY_B64)
    checked = verify_licence_bytes(raw, machine_id=machine_id, public_key_b64=pub_key)

    if checked.status in {"INVALID", "WRONG_MACHINE", "EXPIRED"}:
        record_audit(
            db,
            user_id=admin.id,
            action="LICENCE_UPLOAD_REJECTED",
            target="licence",
            detail=f"Rejected: status={checked.status}.",
            ip=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Licence rejected ({checked.label}): {checked.message}",
        )

    lic_path: Path = request.app.state.settings.licence_path
    lic_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = lic_path.with_suffix(".lic.tmp")
    tmp_path.write_bytes(raw)
    tmp_path.replace(lic_path)

    record_audit(
        db,
        user_id=admin.id,
        action="LICENCE_UPLOADED",
        target="licence",
        detail=(
            f"status={checked.status}; edition={checked.edition}; "
            f"expiry={checked.expiry_date}; max_tutors={checked.max_tutors}; "
            f"max_students={checked.max_students}; has_branding={checked.has_branding}"
        ),
        ip=client_ip,
    )
    db.commit()
    return checked.to_dict()
