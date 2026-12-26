"""SQLAlchemy database engine, session helper, and schema initialisation."""

from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from server.app.config import Settings, get_settings


CURRENT_SCHEMA_VERSION = 6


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


def _backup_sqlite_before_migration(active_engine: Engine, prefix: str = "pre_v13_migration") -> Path | None:
    """Create a safety SQLite backup before running schema/data migrations."""
    db_file = active_engine.url.database
    if not db_file or db_file == ":memory:":
        return None
    src_path = Path(db_file)
    if not src_path.is_file():
        return None
    backups_dir = src_path.resolve().parent.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dst_path = backups_dir / f"{prefix}_{stamp}.db"
    src_conn = sqlite3.connect(str(src_path))
    try:
        dst_conn = sqlite3.connect(str(dst_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return dst_path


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


def _apply_v3_migration(active_engine: Engine) -> None:
    """Apply Fix 2 (v1.3) migration: period_type, departments backfill, nullable courses.tutor_id & code_norm."""
    from server.app.catalog_helpers import normalize_course_code, normalize_department_name

    inspector = inspect(active_engine)
    tables = set(inspector.get_table_names())

    needs_backup = False
    needs_period_type = False
    needs_courses_rebuild = False

    if "institution_settings" in tables:
        cols = {c["name"] for c in inspector.get_columns("institution_settings")}
        if "period_type" not in cols:
            needs_period_type = True
            needs_backup = True

    if "courses" in tables:
        course_cols = {c["name"]: c for c in inspector.get_columns("courses")}
        if "code_norm" not in course_cols:
            needs_courses_rebuild = True
            needs_backup = True
        elif course_cols.get("tutor_id", {}).get("nullable") is False:
            needs_courses_rebuild = True
            needs_backup = True

    if "departments" not in tables:
        needs_backup = True

    if needs_backup and active_engine.url.get_backend_name() == "sqlite":
        _backup_sqlite_before_migration(active_engine, prefix="pre_v13_fix2_migration")

    if needs_period_type:
        with active_engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE institution_settings "
                    "ADD COLUMN period_type VARCHAR(16) NOT NULL DEFAULT 'SEMESTER'"
                )
            )

    if needs_courses_rebuild and active_engine.url.get_backend_name() == "sqlite":
        with active_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF;"))
            try:
                old_cols = {c["name"] for c in inspect(conn).get_columns("courses")}
                has_code_norm = "code_norm" in old_cols
                rows = conn.execute(
                    text(
                        "SELECT id, semester_id, tutor_id, code, title, department, "
                        "registration_open, created_at"
                        + (", code_norm" if has_code_norm else "")
                        + " FROM courses ORDER BY id ASC"
                    )
                ).fetchall()

                conn.execute(text("BEGIN"))
                try:
                    conn.execute(text("DROP TABLE IF EXISTS courses_new"))
                    conn.execute(
                        text(
                            """
                            CREATE TABLE courses_new (
                                id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                                semester_id INTEGER NOT NULL,
                                tutor_id INTEGER,
                                code VARCHAR(32) NOT NULL,
                                code_norm VARCHAR(64) NOT NULL,
                                title VARCHAR(255) NOT NULL,
                                department VARCHAR(255),
                                registration_open BOOLEAN NOT NULL,
                                created_at DATETIME NOT NULL,
                                CONSTRAINT uq_courses_semester_code_norm UNIQUE (semester_id, code_norm),
                                FOREIGN KEY(semester_id) REFERENCES semesters (id) ON DELETE CASCADE,
                                FOREIGN KEY(tutor_id) REFERENCES users (id) ON DELETE RESTRICT
                            )
                            """
                        )
                    )

                    seen_keys: dict[tuple[int, str], int] = {}
                    for row in rows:
                        cid = row[0]
                        sem_id = row[1]
                        tutor_id = row[2]
                        code = row[3]
                        title = row[4]
                        department = row[5]
                        reg_open = row[6]
                        created_at = row[7]
                        _disp, base_norm = normalize_course_code(code)
                        if not base_norm:
                            base_norm = f"COURSE-{cid}"
                        code_norm = base_norm
                        key = (sem_id, code_norm)
                        if key in seen_keys:
                            suffix = 2
                            while (sem_id, f"{base_norm}#{suffix}") in seen_keys:
                                suffix += 1
                            code_norm = f"{base_norm}#{suffix}"
                        seen_keys[(sem_id, code_norm)] = cid
                        conn.execute(
                            text(
                                """
                                INSERT INTO courses_new
                                (id, semester_id, tutor_id, code, code_norm, title, department, registration_open, created_at)
                                VALUES (:id, :semester_id, :tutor_id, :code, :code_norm, :title, :department, :registration_open, :created_at)
                                """
                            ),
                            {
                                "id": cid,
                                "semester_id": sem_id,
                                "tutor_id": tutor_id,
                                "code": code,
                                "code_norm": code_norm,
                                "title": title,
                                "department": department,
                                "registration_open": reg_open,
                                "created_at": created_at,
                            },
                        )

                    conn.execute(text("DROP TABLE courses"))
                    conn.execute(text("ALTER TABLE courses_new RENAME TO courses"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_courses_semester_id ON courses (semester_id)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_courses_tutor_id ON courses (tutor_id)"))
                    conn.execute(
                        text("CREATE INDEX IF NOT EXISTS ix_courses_semester_tutor ON courses (semester_id, tutor_id)")
                    )
                    conn.execute(text("COMMIT"))
                except Exception:
                    conn.execute(text("ROLLBACK"))
                    raise
            finally:
                conn.execute(text("PRAGMA foreign_keys=ON;"))

    # Backfill departments table from existing users, courses, and students.
    inspector = inspect(active_engine)
    if "departments" in inspector.get_table_names():
        with active_engine.begin() as conn:
            existing_norms = {
                row[0] for row in conn.execute(text("SELECT name_norm FROM departments")).fetchall()
            }
            sources = []
            for tbl in ("users", "courses", "students"):
                if tbl in set(inspector.get_table_names()):
                    rows = conn.execute(
                        text(f"SELECT DISTINCT department FROM {tbl} WHERE department IS NOT NULL")
                    ).fetchall()
                    sources.extend(r[0] for r in rows if r[0])

            now_iso = datetime.now(timezone.utc).isoformat()
            for raw_dept in sources:
                display, norm = normalize_department_name(raw_dept)
                if not display or norm in existing_norms:
                    continue
                existing_norms.add(norm)
                conn.execute(
                    text(
                        "INSERT INTO departments (name, name_norm, created_at) "
                        "VALUES (:name, :name_norm, :created_at)"
                    ),
                    {"name": display, "name_norm": norm, "created_at": now_iso},
                )

    # Ensure code_norm is populated even on freshly created tables or partial rows.
    inspector = inspect(active_engine)
    if "courses" in inspector.get_table_names():
        course_cols = {c["name"] for c in inspector.get_columns("courses")}
        if "code_norm" in course_cols:
            with active_engine.begin() as conn:
                blank_rows = conn.execute(
                    text("SELECT id, code FROM courses WHERE code_norm IS NULL OR code_norm = ''")
                ).fetchall()
                for cid, code in blank_rows:
                    _disp, norm = normalize_course_code(code)
                    conn.execute(
                        text("UPDATE courses SET code_norm = :norm WHERE id = :id"),
                        {"norm": norm or f"COURSE-{cid}", "id": cid},
                    )


def _apply_v4_migration(active_engine: Engine) -> None:
    """Apply Fix 4 (v1.3) migration: owner access columns on institution_settings."""
    inspector = inspect(active_engine)
    if "institution_settings" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("institution_settings")}
    needed = {
        "owner_password_hash": "VARCHAR(255)",
        "owner_failed_attempts": "INTEGER NOT NULL DEFAULT 0",
        "owner_locked_until": "DATETIME",
        "owner_session_token_id": "VARCHAR(128)",
        "owner_last_active_at": "DATETIME",
    }
    missing = [name for name in needed if name not in cols]
    if not missing:
        return
    if active_engine.url.get_backend_name() == "sqlite":
        _backup_sqlite_before_migration(active_engine, prefix="pre_v13_fix4_migration")
    with active_engine.begin() as conn:
        for col_name in missing:
            conn.execute(
                text(f"ALTER TABLE institution_settings ADD COLUMN {col_name} {needed[col_name]}")
            )


def _apply_v5_migration(active_engine: Engine) -> None:
    """Apply v1.4 migration: image filename columns on questions."""
    inspector = inspect(active_engine)
    if "questions" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("questions")}
    needed = {
        "image_path": "VARCHAR(255)",
        "option_a_image": "VARCHAR(255)",
        "option_b_image": "VARCHAR(255)",
        "option_c_image": "VARCHAR(255)",
        "option_d_image": "VARCHAR(255)",
    }
    missing = [name for name in needed if name not in cols]
    if not missing:
        return
    if active_engine.url.get_backend_name() == "sqlite":
        _backup_sqlite_before_migration(active_engine, prefix="pre_v14_images_migration")
    with active_engine.begin() as conn:
        for col_name in missing:
            conn.execute(
                text(f"ALTER TABLE questions ADD COLUMN {col_name} {needed[col_name]}")
            )


def _apply_v6_migration(active_engine: Engine) -> None:
    """Apply v1.4 (part 2) migration: click-to-place config_json and answer_json columns."""
    inspector = inspect(active_engine)
    table_names = set(inspector.get_table_names())
    missing_q = (
        "questions" in table_names
        and "config_json" not in {c["name"] for c in inspector.get_columns("questions")}
    )
    missing_a = (
        "answers" in table_names
        and "answer_json" not in {c["name"] for c in inspector.get_columns("answers")}
    )
    if not missing_q and not missing_a:
        return
    if active_engine.url.get_backend_name() == "sqlite":
        _backup_sqlite_before_migration(active_engine, prefix="pre_v14_ctp_migration")
    with active_engine.begin() as conn:
        if missing_q:
            conn.execute(text("ALTER TABLE questions ADD COLUMN config_json TEXT"))
        if missing_a:
            conn.execute(text("ALTER TABLE answers ADD COLUMN answer_json TEXT"))


def init_db(target_engine: Engine | None = None) -> int:
    """Create all database tables, run migrations, and record the current schema version."""
    import server.app.models  # noqa: F401  # Register all ORM models on Base.metadata
    from server.app.models import SchemaVersion

    active_engine = target_engine or engine
    # Run v3 migration check before create_all? No, run legacy alters first,
    # create missing tables (like departments), then finish v3 migration backfill.
    inspector = inspect(active_engine)
    if "courses" in inspector.get_table_names():
        _apply_v3_migration(active_engine)
    Base.metadata.create_all(bind=active_engine)
    _apply_migrations(active_engine)
    _apply_v3_migration(active_engine)
    _apply_v4_migration(active_engine)
    _apply_v5_migration(active_engine)
    _apply_v6_migration(active_engine)

    with Session(active_engine) as session:
        existing = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        if existing is None:
            session.add(
                SchemaVersion(
                    version=CURRENT_SCHEMA_VERSION,
                    description="Version 1.4: click-to-place questions (config_json and answer_json)",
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
