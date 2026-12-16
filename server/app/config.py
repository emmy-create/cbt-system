"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    return int(value)


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the CBT server."""

    host: str
    port: int
    dev: bool
    base_dir: Path
    data_dir: Path
    logs_dir: Path
    web_dir: Path
    database_url: str


def get_settings() -> Settings:
    """Build settings from environment variables."""
    data_dir = Path(os.getenv("CBT_DATA_DIR", str(BASE_DIR / "data")))
    logs_dir = Path(os.getenv("CBT_LOGS_DIR", str(BASE_DIR / "logs")))
    web_dir = Path(os.getenv("CBT_WEB_DIR", str(BASE_DIR / "web")))
    db_path = data_dir / "cbt.sqlite3"
    default_db_url = f"sqlite:///{db_path.as_posix()}"

    host = os.getenv("CBT_HOST") or os.getenv("HOST") or "0.0.0.0"
    port = _parse_int(os.getenv("CBT_PORT") or os.getenv("PORT"), 8000)
    dev = _parse_bool(os.getenv("CBT_DEV"), default=False)
    database_url = os.getenv("CBT_DATABASE_URL") or os.getenv("DATABASE_URL") or default_db_url

    return Settings(
        host=host,
        port=port,
        dev=dev,
        base_dir=BASE_DIR,
        data_dir=data_dir,
        logs_dir=logs_dir,
        web_dir=web_dir,
        database_url=database_url,
    )
