"""SQLAlchemy database engine and session setup (SQLite WAL mode)."""

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from server.app.config import Settings, get_settings


class Base(DeclarativeBase):
    """Base class for ORM models (models added in Phase 1)."""


def create_db_engine(settings: Settings | None = None) -> Engine:
    """Create the SQLAlchemy engine and enable SQLite WAL mode when using SQLite."""
    cfg = settings or get_settings()
    is_sqlite = cfg.database_url.startswith("sqlite")

    if is_sqlite:
        cfg.data_dir.mkdir(parents=True, exist_ok=True)

    connect_args = {"check_same_thread": False} if is_sqlite else {}
    db_engine = create_engine(cfg.database_url, connect_args=connect_args, future=True)

    if is_sqlite:
        @event.listens_for(db_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return db_engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
