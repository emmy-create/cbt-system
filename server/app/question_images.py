"""Validation, storage, lookup, and cleanup helpers for question/option images (v1.4)."""

from __future__ import annotations

import logging
from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile, status

from server.app.config import Settings
from server.app.models import Question


logger = logging.getLogger("cbt.question_images")

MAX_QUESTION_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

SLOT_TO_COLUMN: dict[str, str] = {
    "question": "image_path",
    "a": "option_a_image",
    "b": "option_b_image",
    "c": "option_c_image",
    "d": "option_d_image",
}

MEDIA_TYPES_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def normalize_slot(slot: str) -> str:
    """Validate and normalize an image slot name ('question', 'a', 'b', 'c', 'd')."""
    cleaned = (slot or "").strip().lower()
    if cleaned not in SLOT_TO_COLUMN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image slot. Allowed: question, a, b, c, d.",
        )
    return cleaned


def detect_image_format(data: bytes) -> tuple[str, str]:
    """Detect real image type from file magic bytes. Only PNG and JPG are allowed."""
    if data.startswith(PNG_MAGIC):
        return ".png", "image/png"
    if data.startswith(JPEG_MAGIC):
        return ".jpg", "image/jpeg"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unsupported image file type. Only real PNG or JPG images are allowed.",
    )


def media_type_for_filename(filename: str) -> str:
    """Return the HTTP Content-Type for a stored image filename."""
    ext = Path(filename).suffix.lower()
    return MEDIA_TYPES_BY_EXT.get(ext, "application/octet-stream")


def resolve_question_image_path(settings: Settings, filename: str | None) -> Path | None:
    """Resolve a stored image filename safely inside question_images_dir."""
    if not filename:
        return None
    base_name = Path(filename).name
    if not base_name or base_name != filename:
        return None
    images_dir = settings.question_images_dir.resolve()
    candidate = (images_dir / base_name).resolve()
    try:
        candidate.relative_to(images_dir)
    except ValueError:
        return None
    return candidate


async def read_and_save_question_image(upload: UploadFile, settings: Settings) -> str:
    """Validate an uploaded PNG/JPG (<= 2 MB, real magic bytes) and save with a UUID name."""
    data = await upload.read(MAX_QUESTION_IMAGE_BYTES + 1)
    if len(data) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )
    if len(data) > MAX_QUESTION_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image file exceeds the 2 MB maximum size.",
        )

    ext, _media_type = detect_image_format(data)
    images_dir = settings.question_images_dir
    images_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    (images_dir / filename).write_bytes(data)
    return filename


def delete_question_image_file(settings: Settings, filename: str | None) -> None:
    """Safely delete a stored question image file if it exists."""
    target = resolve_question_image_path(settings, filename)
    if target is None or not target.exists():
        return
    try:
        target.unlink()
    except OSError:
        logger.warning("Could not delete question image file: %s", filename)


def collect_question_image_names(question: Question) -> list[str]:
    """Return all non-empty image filenames referenced by a Question row."""
    names: list[str] = []
    for col in SLOT_TO_COLUMN.values():
        val = getattr(question, col, None)
        if val:
            names.append(str(val))
    return names


def image_url_for(question_id: int, slot: str, filename: str | None) -> str | None:
    """Build the authorised API URL for a question/option image if present."""
    if not filename:
        return None
    return f"/api/questions/{question_id}/images/{slot}?v={Path(filename).stem}"
