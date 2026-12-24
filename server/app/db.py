"""SQLAlchemy database engine, session helper, and schema initialisation."""

from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from server.app.config import Settings, get_settings


CURRENT_SCHEMA_VERSION = 2


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def create_db_engine(settings: Settings | None = None) -> Engine:
    """Create the SQLAlchemy engine and configure SQLite pragmas when using SQLite."""
    cfg = settings or get_settings()
    is_sqlite = cfg.database_url.startswith("sqlite")

    if is_sqlite:
        cfg.data_dir.mkdir(parents=True, exist_ok=True)

    is_memory = ":memory:" in cfg.database_url
    connect_args = {"check_same_thread": False, "timeout": 30.0} if is_sqlite else {}
    engine_kwargs: dict = {"connect_args": connect_args, "future": True}
    if not (is_sqlite and is_memory):
        engine_kwargs.update(
            {
                "pool_size": 20,
                "max_overflow": 40,
                "pool_timeout": 30.0,
                "pool_pre_ping": True,
            }
        )
    db_engine = create_engine(cfg.database_url, **engine_kwargs)

    if is_sqlite:
        @event.listens_for(db_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.close()

    return db_engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def _backup_sqlite_before_migration(active_engine: Engine) -> None:
    """Create a safety SQLite backup before migrating legacy exam types."""
    db_file = active_engine.url.database
    if not db_file or db_file == ":memory:":
        return
    src_path = Path(db_file)
    if not src_path.is_file():
        return
    backups_dir = src_path.resolve().parent.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dst_path = backups_dir / f"pre_v13_migration_{stamp}.db"
    src_conn = sqlite3.connect(str(src_path))
    try:
        dst_conn = sqlite3.connect(str(dst_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def _apply_migrations(active_engine: Engine) -> None:
    """Apply lightweight idempotent schema & data migrations for v1.3."""
    inspector = inspect(active_engine)
    if "institution_settings" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("institution_settings")}
        if "registration_enabled" not in cols:
            with active_engine.begin() as conn:
                conn.execute(
                    text(
                        "ALTER TABLE institution_settings "
                        "ADD COLUMN registration_enabled BOOLEAN NOT NULL DEFAULT 1"
                    )
                )

    if "exams" in inspector.get_table_names():
        legacy_types = ("Mid-term", "Midterm", "MIDTERM", "MID-TERM", "Final", "FINAL")
        with active_engine.begin() as conn:
            count = conn.execute(
                text(
                    "SELECT COUNT(*) FROM exams WHERE type IN "
                    "('Mid-term', 'Midterm', 'MIDTERM', 'MID-TERM', 'Final', 'FINAL')"
                )
            ).scalar()
            if count and count > 0:
                if active_engine.url.get_backend_name() == "sqlite":
                    _backup_sqlite_before_migration(active_engine)
                conn.execute(
                    text(
                        "UPDATE exams SET type = 'Exam' WHERE type IN "
                        "('Mid-term', 'Midterm', 'MIDTERM', 'MID-TERM', 'Final', 'FINAL')"
                    )
                )


def init_db(target_engine: Engine | None = None) -> int:
    """Create all database tables, run migrations, and record the current schema version."""
    import server.app.models  # noqa: F401  # Register all ORM models on Base.metadata
    from server.app.models import SchemaVersion

    active_engine = target_engine or engine
    Base.metadata.create_all(bind=active_engine)
    _apply_migrations(active_engine)

    with Session(active_engine) as session:
        existing = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        if existing is None:
            session.add(
                SchemaVersion(
                    version=CURRENT_SCHEMA_VERSION,
                    description="Version 1.3: registration_enabled switch and Exam type migration",
                )
            )
            session.commit()

    return CURRENT_SCHEMA_VERSION


def get_db() -> Generator[Session, None, None]:
    """Yield a short-lived database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if __name__ == "__main__":
    from server.app.db import init_db as _cli_init_db

    version = _cli_init_db()
    print(f"Database initialised (schema_version={version}).")
