"""Admin-only local database backup & restore routes (Phase 8A)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.backups import (
    ActiveExamError,
    BackupError,
    BackupNotFoundError,
    MAX_BACKUPS_TO_KEEP,
    _images_archive_for_db_file,
    create_backup,
    delete_backup,
    has_active_exam_session,
    resolve_backup_file,
    restore_backup,
    serialize_backup,
)
from server.app.deps import get_client_ip, get_db, require_admin
from server.app.models import Backup, User


router = APIRouter(prefix="/api/admin/backups", tags=["admin-backups"])


@router.get("")
def list_backups(
    request: Request,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List local backups ordered newest first."""
    settings = request.app.state.settings
    rows = list(
        db.scalars(
            select(Backup).order_by(Backup.created_at.desc(), Backup.id.desc())
        ).all()
    )
    return {
        "backups": [serialize_backup(r, settings) for r in rows],
        "keep_count": MAX_BACKUPS_TO_KEEP,
        "backups_dir": str(settings.backups_dir),
        "active_exam_in_progress": has_active_exam_session(db),
        "cloud_configured": False,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def trigger_manual_backup(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a manual SQLite snapshot right now and prune older backups."""
    settings = request.app.state.settings
    try:
        record = create_backup(db, settings, kind="MANUAL", prune=True, keep=MAX_BACKUPS_TO_KEEP)
    except BackupError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    record_audit(
        db,
        user_id=admin.id,
        action="ADMIN_BACKUP_CREATE",
        target=f"backup:{record.id}",
        detail=f"Created manual backup {record.path}",
        ip=get_client_ip(request),
    )
    db.commit()
    return {
        "backup": serialize_backup(record, settings),
        "message": f"Backup created: {record.path}",
    }


@router.get("/{backup_id}/download")
def download_backup(
    backup_id: int,
    request: Request,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Download a backup SQLite snapshot file."""
    settings = request.app.state.settings
    record = db.get(Backup, backup_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Backup not found.",
        )
    try:
        file_path = resolve_backup_file(record, settings)
    except BackupNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Backup file is missing on disk.",
        )
    return FileResponse(
        path=str(file_path),
        media_type="application/octet-stream",
        filename=file_path.name,
    )


@router.get("/{backup_id}/images.zip")
def download_backup_images(
    backup_id: int,
    request: Request,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Download the companion question-images zip archive for a backup."""
    settings = request.app.state.settings
    record = db.get(Backup, backup_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Backup not found.",
        )
    try:
        db_file_path = resolve_backup_file(record, settings)
    except BackupNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    img_zip = _images_archive_for_db_file(db_file_path)
    if not img_zip.exists() or not img_zip.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No question images archive exists for this backup.",
        )
    return FileResponse(
        path=str(img_zip),
        media_type="application/zip",
        filename=img_zip.name,
    )


@router.post("/{backup_id}/restore")
def restore_from_backup(
    backup_id: int,
    request: Request,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Restore database from a backup after creating a safety backup first."""
    settings = request.app.state.settings
    db_engine = request.app.state.db_engine
    session_factory = request.app.state.session_factory
    try:
        result = restore_backup(db_engine, session_factory, settings, backup_id)
    except ActiveExamError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except BackupNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except BackupError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    # Record audit entry AFTER restore so it is preserved in the live database.
    with session_factory() as db:
        record_audit(
            db,
            user_id=admin.id,
            action="ADMIN_BACKUP_RESTORE",
            target=f"backup:{backup_id}",
            detail=(
                f"Restored from {result['restored_from']}; "
                f"safety backup: {result['safety_backup']}"
            ),
            ip=get_client_ip(request),
        )
        db.commit()

    return {
        "restored": True,
        "restored_from": result["restored_from"],
        "safety_backup": result["safety_backup"],
        "images_restored": result.get("images_restored", 0),
        "message": (
            f"Database restored from {result['restored_from']}. "
            f"Safety backup saved as {result['safety_backup']}."
        ),
    }


@router.delete("/{backup_id}")
def remove_backup(
    backup_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete a backup file and its metadata row."""
    settings = request.app.state.settings
    try:
        deleted_name = delete_backup(db, settings, backup_id)
    except BackupNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    record_audit(
        db,
        user_id=admin.id,
        action="ADMIN_BACKUP_DELETE",
        target=f"backup:{backup_id}",
        detail=f"Deleted backup {deleted_name}",
        ip=get_client_ip(request),
    )
    db.commit()
    return {
        "deleted": True,
        "name": deleted_name,
        "message": f"Deleted backup {deleted_name}.",
    }
