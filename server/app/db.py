"""SQLAlchemy database engine, session helper, and schema initialisation."""

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from server.app.config import Settings, get_settings


CURRENT_SCHEMA_VERSION = 1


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


def init_db(target_engine: Engine | None = None) -> int:
    """Create all database tables and record the current schema version."""
    import server.app.models  # noqa: F401  # Register all ORM models on Base.metadata
    from server.app.models import SchemaVersion

    active_engine = target_engine or engine
    Base.metadata.create_all(bind=active_engine)

    with Session(active_engine) as session:
        existing = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        if existing is None:
            session.add(
                SchemaVersion(
                    version=CURRENT_SCHEMA_VERSION,
                    description="Initial CBT System schema (Phase 1A)",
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
