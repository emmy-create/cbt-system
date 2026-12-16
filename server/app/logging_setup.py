"""Rotating file logging configuration with secret redaction."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re


LOG_FILENAME = "server.log"
MAX_LOG_BYTES = 10 * 1024 * 1024  # 10 MB
BACKUP_COUNT = 10

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\b")
_SECRET_KV_RE = re.compile(
    r"((?:password|current_password|new_password|token|access_token|release_code|jwt_secret)\s*[=:]\s*)([^\s,;]+)",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Redact tokens, passwords, and release codes from log text."""
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", text)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _SECRET_KV_RE.sub(r"\1[REDACTED]", redacted)
    return redacted


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips potential secrets from rendered messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact_secrets(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True


def configure_logging(logs_dir: Path) -> logging.Logger:
    """Configure rotating server logging to logs/server.log (10 x 10 MB)."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = (logs_dir / LOG_FILENAME).resolve()

    logger = logging.getLogger("cbt")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Close and replace existing handlers so re-configuring in tests targets the active logs_dir.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=MAX_LOG_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    formatter = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    file_handler.setFormatter(formatter)
    file_handler.addFilter(SecretRedactingFilter())
    logger.addHandler(file_handler)

    return logger
