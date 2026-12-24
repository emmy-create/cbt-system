"""Licensing API routes: public recovery status, status, and owner/recovery licence upload."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.deps import get_client_ip, get_current_user, get_db, require_admin
from server.app.licence_public_key import LICENCE_PUBLIC_KEY_B64
from server.app.licensing import (
    ALLOWED_LICENCE_EXTENSIONS,
    MAX_LICENCE_FILE_BYTES,
    get_licence_status,
    get_machine_id,
    verify_licence_bytes,
)
from server.app.models import User
from server.app.routes_owner import is_valid_owner_session

router = APIRouter(prefix="/api/licence", tags=["licensing"])


@router.get("/public-status")
def read_public_licence_status(request: Request) -> dict:
    """Public minimal licence status so the unlicensed/expired screen can show the Machine ID."""
    info = get_licence_status(request)
    return {
        "status": info.status,
        "status_label": info.label,
        "message": info.message,
        "allows_writes": info.allows_writes,
        "machine_id": info.machine_id,
    }


@router.get("/status")
def read_licence_status(
    request: Request,
    _user: User = Depends(get_current_user),
) -> dict:
    """Return current licence status for Admin and Tutor portals."""
    return get_licence_status(request).to_dict()


@router.get("/machine-id")
def read_machine_id(
    request: Request,
    _admin: User = Depends(require_admin),
) -> dict[str, str]:
    """Return the server PC's machine ID for offline renewal."""
    return {"machine_id": get_machine_id(request)}


@router.post("/upload")
async def upload_licence(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
    """Upload a signed licence file.

    - When the current licence is missing, expired, wrong-machine, or invalid,
      the unlicensed/expired recovery screen may upload a valid signed licence.
    - When a valid licence is already installed, Owner Access is required.
    """
    current = get_licence_status(request)
    client_ip = get_client_ip(request)
    actor_id: int | None = None

    if current.allows_writes and not current.is_dev_licence:
        # Active production licence: enforce Admin + active Owner Access token on server.
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Owner Access is required to replace an active licence.",
            )
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth_header[7:].strip())
        user = get_current_user(request=request, credentials=creds, db=db)
        if user.role != "ADMIN" or not is_valid_owner_session(request, db, user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Owner Access is required to replace an active licence.",
            )
        actor_id = user.id
    elif current.is_dev_licence:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth_header[7:].strip())
            user = get_current_user(request=request, credentials=creds, db=db)
            if user.role != "ADMIN" or not is_valid_owner_session(request, db, user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Owner Access is required to upload a licence.",
                )
            actor_id = user.id
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Owner Access is required to upload a licence.",
            )

    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_LICENCE_EXTENSIONS:
        record_audit(
            db,
            user_id=actor_id,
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
            user_id=actor_id,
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
            user_id=actor_id,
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
        user_id=actor_id,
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
