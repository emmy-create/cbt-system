"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import secrets
import uuid


BASE_DIR = Path(__file__).resolve().parents[2]
JWT_EXPIRE_HOURS = 8
DEFAULT_DISCOVERY_PORT = 45454
DEFAULT_MDNS_NAME = "cbt-server.local"
CLIENT_TOKEN_EXPIRE_HOURS = 24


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
    discovery_enabled: bool = False
    discovery_port: int = DEFAULT_DISCOVERY_PORT
    mdns_name: str = DEFAULT_MDNS_NAME
    backups_dir_override: Path | None = None
    licence_path_override: Path | None = None

    @property
    def licence_path(self) -> Path:
        return self.licence_path_override or (self.data_dir / "licence.lic")

    @property
    def backups_dir(self) -> Path:
        return self.backups_dir_override or (self.base_dir / "backups")

    @property
    def database_path(self) -> Path | None:
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix):
            raw = self.database_url[len(prefix):]
            if raw and raw != ":memory:":
                return Path(raw)
        return None

    @property
    def jwt_secret_path(self) -> Path:
        return self.data_dir / "jwt.secret"

    @property
    def server_id_path(self) -> Path:
        return self.data_dir / "server_id.txt"

    @property
    def branding_dir(self) -> Path:
        return self.data_dir / "branding"

    @property
    def question_images_dir(self) -> Path:
        return self.data_dir / "question_images"


def get_or_create_server_id(settings: Settings) -> str:
    """Return a persistent unique server ID from env or data/server_id.txt."""
    env_id = os.getenv("CBT_SERVER_ID", "").strip()
    if env_id:
        return env_id

    id_path = settings.server_id_path
    id_path.parent.mkdir(parents=True, exist_ok=True)
    if id_path.exists():
        stored = id_path.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = uuid.uuid4().hex
    id_path.write_text(generated, encoding="utf-8")
    return generated


def derive_server_code(server_id: str) -> str:
    """Derive a short human-friendly 6-character server code from the server ID."""
    digest = hashlib.sha256(server_id.encode("utf-8")).hexdigest().upper()
    return digest[:6]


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
    discovery_disabled = os.getenv("CBT_DISABLE_DISCOVERY", "").strip() == "1"
    discovery_port = _parse_int(os.getenv("CBT_DISCOVERY_PORT"), DEFAULT_DISCOVERY_PORT)
    mdns_name = os.getenv("CBT_MDNS_NAME", DEFAULT_MDNS_NAME).strip() or DEFAULT_MDNS_NAME
    env_backups_dir = os.getenv("CBT_BACKUPS_DIR", "").strip()
    backups_dir_override = Path(env_backups_dir) if env_backups_dir else None
    env_licence_path = os.getenv("CBT_LICENCE_PATH", "").strip()
    licence_path_override = Path(env_licence_path) if env_licence_path else None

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
        discovery_enabled=not discovery_disabled,
        discovery_port=discovery_port,
        mdns_name=mdns_name,
        backups_dir_override=backups_dir_override,
        licence_path_override=licence_path_override,
    )
