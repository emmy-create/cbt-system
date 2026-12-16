"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path
import secrets


BASE_DIR = Path(__file__).resolve().parents[2]
JWT_EXPIRE_HOURS = 8


def _parse_dev_flag(value: str | None) -> bool:
    """Return True only when CBT_DEV is explicitly set to '1'."""
    if value is None:
        return False
    return value.strip() == "1"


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
    jwt_secret: str | None = None
    jwt_expire_hours: int = JWT_EXPIRE_HOURS

    @property
    def jwt_secret_path(self) -> Path:
        return self.data_dir / "jwt.secret"

    @property
    def branding_dir(self) -> Path:
        return self.data_dir / "branding"


def get_jwt_secret(settings: Settings) -> str:
    """Return the JWT signing secret from config/env, or generate and persist data/jwt.secret."""
    if settings.jwt_secret:
        return settings.jwt_secret
    env_secret = os.getenv("CBT_JWT_SECRET", "").strip()
    if env_secret:
        return env_secret

    secret_path = settings.jwt_secret_path
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    if secret_path.exists():
        stored = secret_path.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = secrets.token_hex(32)
    secret_path.write_text(generated, encoding="utf-8")
    return generated


def get_settings() -> Settings:
    """Build settings from environment variables."""
    data_dir = Path(os.getenv("CBT_DATA_DIR", str(BASE_DIR / "data")))
    logs_dir = Path(os.getenv("CBT_LOGS_DIR", str(BASE_DIR / "logs")))
    web_dir = Path(os.getenv("CBT_WEB_DIR", str(BASE_DIR / "web")))
    db_path = data_dir / "cbt.sqlite3"
    default_db_url = f"sqlite:///{db_path.as_posix()}"

    host = os.getenv("CBT_HOST") or os.getenv("HOST") or "0.0.0.0"
    port = _parse_int(os.getenv("CBT_PORT") or os.getenv("PORT"), 8000)
    dev = _parse_dev_flag(os.getenv("CBT_DEV"))
    database_url = os.getenv("CBT_DATABASE_URL") or os.getenv("DATABASE_URL") or default_db_url
    jwt_secret = os.getenv("CBT_JWT_SECRET", "").strip() or None

    return Settings(
        host=host,
        port=port,
        dev=dev,
        base_dir=BASE_DIR,
        data_dir=data_dir,
        logs_dir=logs_dir,
        web_dir=web_dir,
        database_url=database_url,
        jwt_secret=jwt_secret,
    )
