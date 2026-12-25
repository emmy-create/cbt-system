"""Local SQLite backup, retention, restore, and daily snapshot helpers (Phase 8A)."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import sqlite3
import zipfile
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from server.app.config import Settings
from server.app.db import init_db
from server.app.models import Backup, ExamAttempt, utc_now


logger = logging.getLogger("cbt.backups")

MAX_BACKUPS_TO_KEEP = 14
ACTIVE_EXAM_STATUSES = ("IN_PROGRESS", "PAUSED")
VALID_BACKUP_KINDS = {"AUTO", "MANUAL", "SAFETY"}


class BackupError(RuntimeError):
    """Base error for backup/restore failures."""


class ActiveExamError(BackupError):
    """Raised when a restore is attempted while a student exam session is active."""


class BackupNotFoundError(BackupError):
    """Raised when a requested backup record or file does not exist."""


def _ensure_backups_dir(settings: Settings) -> Path:
    backups_dir = settings.backups_dir
    backups_dir.mkdir(parents=True, exist_ok=True)
    return backups_dir


def _build_backup_filename(backups_dir: Path, kind: str, at: datetime) -> Path:
    safe_kind = kind.lower() if kind.upper() in VALID_BACKUP_KINDS else "manual"
    stamp = at.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    candidate = backups_dir / f"cbt-backup-{stamp}-{safe_kind}.sqlite3"
    counter = 1
    while candidate.exists():
        candidate = backups_dir / f"cbt-backup-{stamp}-{safe_kind}-{counter}.sqlite3"
        counter += 1
    return candidate


def _sqlite_online_backup(src_path: Path, dst_path: Path) -> None:
    """Copy a SQLite database safely using SQLite's online backup API."""
    if not src_path.exists():
        raise BackupError("Source database file does not exist.")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_path), timeout=30.0)
    dst_conn = sqlite3.connect(str(dst_path), timeout=30.0)
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _verify_sqlite_file(path: Path) -> None:
    """Verify the snapshot is a readable SQLite database."""
    if not path.exists() or path.stat().st_size == 0:
        raise BackupError("Backup file is missing or empty.")
    conn = sqlite3.connect(str(path), timeout=10.0)
    try:
        row = conn.execute("PRAGMA quick_check(1)").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise BackupError("Backup file failed SQLite integrity check.")
    except sqlite3.DatabaseError as exc:
        raise BackupError("Backup file is not a valid SQLite database.") from exc
    finally:
        conn.close()


def resolve_backup_file(backup: Backup, settings: Settings) -> Path:
    """Resolve a backup record's path safely inside backups_dir."""
    backups_dir = settings.backups_dir.resolve()
    raw = Path(backup.path)
    candidate = raw if raw.is_absolute() else (backups_dir / raw)
    resolved = candidate.resolve()
    try:
        resolved.relative_to(backups_dir)
    except ValueError as exc:
        raise BackupNotFoundError("Backup path is outside the backups folder.") from exc
    return resolved


def has_active_exam_session(db: Session) -> bool:
    """Return True if any student currently has an IN_PROGRESS or PAUSED exam attempt."""
    count = int(
        db.scalar(
            select(func.count(ExamAttempt.id)).where(
                ExamAttempt.status.in_(ACTIVE_EXAM_STATUSES)
            )
        )
        or 0
    )
    return count > 0


def _images_archive_for_db_file(db_backup_path: Path) -> Path:
    """Return companion images zip path for a given .sqlite3 backup file."""
    return db_backup_path.with_name(f"{db_backup_path.stem}.images.zip")


def _backup_question_images(settings: Settings, archive_path: Path) -> int:
    """Zip all files from question_images_dir into archive_path. Returns count."""
    images_dir = settings.question_images_dir
    files = (
        sorted(p for p in images_dir.iterdir() if p.is_file())
        if images_dir.exists() and images_dir.is_dir()
        else []
    )
    if not files:
        if archive_path.exists():
            try:
                archive_path.unlink()
            except OSError:
                pass
        return 0

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fp in files:
            zf.write(fp, arcname=fp.name)
    return len(files)


def _restore_question_images(settings: Settings, archive_path: Path) -> int:
    """Replace question_images_dir contents from a backup zip archive safely."""
    images_dir = settings.question_images_dir
    images_dir.mkdir(parents=True, exist_ok=True)

    if not archive_path.exists() or not archive_path.is_file():
        return 0

    resolved_dir = images_dir.resolve()
    # Clear existing image files before extracting backup snapshot.
    for existing in list(images_dir.iterdir()):
        if existing.is_file():
            try:
                existing.unlink()
            except OSError:
                pass
        elif existing.is_dir():
            shutil.rmtree(existing, ignore_errors=True)

    restored = 0
    with zipfile.ZipFile(archive_path, mode="r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member_name = Path(info.filename).name
            if not member_name or member_name != info.filename:
                logger.warning("Skipping unsafe image entry in backup archive: %s", info.filename)
                continue
            dest = (resolved_dir / member_name).resolve()
            try:
                dest.relative_to(resolved_dir)
            except ValueError:
                logger.warning("Skipping out-of-dir image entry in backup archive: %s", info.filename)
                continue
            with zf.open(info, "r") as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
            restored += 1
    return restored


def prune_old_backups(
    db: Session,
    backups_dir: Path,
    *,
    keep: int = MAX_BACKUPS_TO_KEEP,
) -> int:
    """Keep only the newest `keep` backups, deleting older files and metadata rows."""
    keep = max(1, int(keep))
    rows = list(
        db.scalars(
            select(Backup).order_by(Backup.created_at.desc(), Backup.id.desc())
        ).all()
    )
    if len(rows) <= keep:
        return 0

    resolved_dir = backups_dir.resolve()
    to_delete = rows[keep:]
    removed = 0
    for item in to_delete:
        raw = Path(item.path)
        candidate = raw if raw.is_absolute() else (resolved_dir / raw)
        try:
            resolved = candidate.resolve()
            resolved.relative_to(resolved_dir)
            if resolved.exists() and resolved.is_file():
                resolved.unlink()
            img_zip = _images_archive_for_db_file(resolved)
            if img_zip.exists() and img_zip.is_file():
                img_zip.unlink()
        except (OSError, ValueError):
            logger.warning("Could not remove old backup file for backup id=%s", item.id)
        db.delete(item)
        removed += 1
    db.flush()
    return removed


def create_backup(
    db: Session,
    settings: Settings,
    *,
    kind: str = "MANUAL",
    prune: bool = True,
    keep: int = MAX_BACKUPS_TO_KEEP,
) -> Backup:
    """Create a consistent SQLite snapshot using SQLite's online backup API."""
    db_path = settings.database_path
    if db_path is None:
        raise BackupError("Local SQLite backups require a file-based SQLite database.")

    normalized_kind = kind.strip().upper()
    if normalized_kind not in VALID_BACKUP_KINDS:
        normalized_kind = "MANUAL"

    backups_dir = _ensure_backups_dir(settings)
    now = utc_now()
    dst_path = _build_backup_filename(backups_dir, normalized_kind, now)

    _sqlite_online_backup(db_path, dst_path)
    _verify_sqlite_file(dst_path)
    _backup_question_images(settings, _images_archive_for_db_file(dst_path))

    record = Backup(
        path=dst_path.name,
        created_at=now,
        kind=normalized_kind,
        status="COMPLETED",
    )
    db.add(record)
    db.flush()

    if prune:
        prune_old_backups(db, backups_dir, keep=keep)

    db.commit()
    db.refresh(record)
    logger.info("Created %s backup: %s", normalized_kind, record.path)
    return record


def delete_backup(db: Session, settings: Settings, backup_id: int) -> str:
    """Delete a backup file and its metadata record; return the deleted filename."""
    record = db.get(Backup, backup_id)
    if record is None:
        raise BackupNotFoundError("Backup not found.")

    filename = Path(record.path).name
    try:
        file_path = resolve_backup_file(record, settings)
        if file_path.exists() and file_path.is_file():
            file_path.unlink()
        img_zip = _images_archive_for_db_file(file_path)
        if img_zip.exists() and img_zip.is_file():
            img_zip.unlink()
    except BackupNotFoundError:
        pass

    db.delete(record)
    db.flush()
    logger.info("Deleted backup: %s", filename)
    return filename


def restore_backup(
    db_engine: Engine,
    session_factory: sessionmaker[Session],
    settings: Settings,
    backup_id: int,
) -> dict[str, Any]:
    """Create a safety backup of the live DB, then restore the selected snapshot."""
    db_path = settings.database_path
    if db_path is None:
        raise BackupError("Restore requires a file-based SQLite database.")

    with session_factory() as db:
        if has_active_exam_session(db):
            raise ActiveExamError(
                "Restore is blocked while a student is in an active exam session. "
                "Wait until all active exams finish or are submitted, then try again."
            )
        target = db.get(Backup, backup_id)
        if target is None:
            raise BackupNotFoundError("Backup not found.")
        target_name = Path(target.path).name
        target_path = resolve_backup_file(target, settings)
        if not target_path.exists():
            raise BackupNotFoundError("Backup file is missing on disk.")
        _verify_sqlite_file(target_path)

        # Always create a safety backup before replacing the live database.
        safety = create_backup(db, settings, kind="SAFETY", prune=False)
        safety_name = safety.path
        safety_created_at = safety.created_at

    # Release all pooled SQLite connections before overwriting the live DB file.
    db_engine.dispose()

    # Copy target snapshot over the live database using SQLite backup API.
    # Remove WAL/SHM sidecars after disposal so the restored snapshot starts cleanly.
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError:
                pass

    _sqlite_online_backup(target_path, db_path)
    init_db(db_engine)
    restored_images = _restore_question_images(settings, _images_archive_for_db_file(target_path))

    # Re-register the safety backup metadata in the restored database so it stays visible.
    with session_factory() as db:
        existing_safety = db.execute(
            select(Backup).where(Backup.path == safety_name)
        ).scalar_one_or_none()
        if existing_safety is None:
            db.add(
                Backup(
                    path=safety_name,
                    created_at=safety_created_at,
                    kind="SAFETY",
                    status="COMPLETED",
                )
            )
            db.flush()
        prune_old_backups(db, settings.backups_dir, keep=MAX_BACKUPS_TO_KEEP)
        db.commit()

    logger.info(
        "Restored database from backup: %s (safety backup: %s, images restored: %s)",
        target_name,
        safety_name,
        restored_images,
    )
    return {
        "restored_from": target_name,
        "safety_backup": safety_name,
        "images_restored": restored_images,
    }


def serialize_backup(record: Backup, settings: Settings) -> dict[str, Any]:
    """Serialize a Backup DB record with file size and existence check."""
    size_bytes = 0
    exists = False
    has_images = False
    try:
        file_path = resolve_backup_file(record, settings)
        if file_path.exists() and file_path.is_file():
            size_bytes = file_path.stat().st_size
            exists = True
            img_zip = _images_archive_for_db_file(file_path)
            if img_zip.exists() and img_zip.is_file():
                has_images = True
                size_bytes += img_zip.stat().st_size
    except BackupNotFoundError:
        pass

    return {
        "id": record.id,
        "name": Path(record.path).name,
        "kind": record.kind,
        "status": record.status,
        "created_at": record.created_at.isoformat() if record.created_at else None,
        "size_bytes": size_bytes,
        "exists": exists,
        "has_images": has_images,
    }


def run_daily_backup_if_due(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> Backup | None:
    """Create one automatic snapshot per UTC calendar day if not yet created."""
    if settings.database_path is None:
        return None
    today = utc_now().date()
    with session_factory() as db:
        latest_auto = db.execute(
            select(Backup)
            .where(Backup.kind == "AUTO")
            .order_by(Backup.created_at.desc(), Backup.id.desc())
        ).scalars().first()
        if latest_auto is not None and latest_auto.created_at is not None:
            if latest_auto.created_at.astimezone(timezone.utc).date() == today:
                return None
        return create_backup(db, settings, kind="AUTO", prune=True, keep=MAX_BACKUPS_TO_KEEP)
