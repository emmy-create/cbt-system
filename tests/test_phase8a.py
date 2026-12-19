"""Phase 8A tests: local SQLite backups, retention, restore safety, role guards, and control window."""

from __future__ import annotations

from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.backups import MAX_BACKUPS_TO_KEEP, run_daily_backup_if_due
from server.app.config import Settings
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AuditLog,
    Backup,
    Course,
    Exam,
    ExamAttempt,
    InstitutionSettings,
    Semester,
    Student,
    User,
)
from server.app.security import create_access_token, hash_password


def _make_app(tmp_path: Path, *, dev: bool = False):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    backups_dir = tmp_path / "backups"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "test.db"
    repo_root = Path(__file__).resolve().parents[1]
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=repo_root,
        data_dir=data_dir,
        logs_dir=logs_dir,
        web_dir=repo_root / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret="test-jwt-secret-phase8a-at-least-32-bytes-long",
        discovery_enabled=False,
        backups_dir_override=backups_dir,
    )
    return create_app(settings)


def _seed_users(session_factory):
    with session_factory() as db:
        db.add(
            InstitutionSettings(
                name="FAKE CBT",
                primary_colour="#1e2d8f",
                accent_colour="#ffffff",
                setup_complete=True,
                release_secret="fake-release-secret",
            )
        )
        admin = User(
            role="ADMIN",
            email="admin@example.test",
            full_name="Fake Admin",
            password_hash=hash_password("AdminPass123!"),
            status="ACTIVE",
        )
        tutor = User(
            role="TUTOR",
            email="tutor@example.test",
            full_name="Fake Tutor",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        student = Student(
            matric_number="25/TEST/001",
            surname="Original",
            other_names="Student One",
            department="Computer Science",
            level=100,
        )
        db.add_all([admin, tutor, student])
        db.flush()
        db.commit()
        return {
            "admin_id": admin.id,
            "tutor_id": tutor.id,
            "student_id": student.id,
        }


def _auth_header(user_id: int, role: str, secret: str) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role, secret=secret)
    return {"Authorization": f"Bearer {token}"}


def test_backup_create_download_delete_and_audit(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_users(app.state.session_factory)
    client = TestClient(app)
    headers = _auth_header(seeded["admin_id"], "ADMIN", app.state.jwt_secret)

    # Create manual backup
    res = client.post("/api/admin/backups", headers=headers)
    assert res.status_code == 201
    backup = res.json()["backup"]
    assert backup["kind"] == "MANUAL"
    assert backup["size_bytes"] > 0
    assert backup["exists"] is True

    backup_file = app.state.settings.backups_dir / backup["name"]
    assert backup_file.exists()

    # Verify the file is a valid readable SQLite database
    conn = sqlite3.connect(str(backup_file))
    try:
        count = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        assert count == 1
    finally:
        conn.close()

    # List returns it
    list_res = client.get("/api/admin/backups", headers=headers)
    assert list_res.status_code == 200
    assert len(list_res.json()["backups"]) == 1
    assert list_res.json()["keep_count"] == MAX_BACKUPS_TO_KEEP

    # Download works
    dl = client.get(f"/api/admin/backups/{backup['id']}/download", headers=headers)
    assert dl.status_code == 200
    assert len(dl.content) > 0

    # Delete removes file and row
    del_res = client.delete(f"/api/admin/backups/{backup['id']}", headers=headers)
    assert del_res.status_code == 200
    assert not backup_file.exists()

    # Audit entries recorded for create and delete
    with app.state.session_factory() as db:
        actions = list(db.scalars(select(AuditLog.action)).all())
        assert "ADMIN_BACKUP_CREATE" in actions
        assert "ADMIN_BACKUP_DELETE" in actions


def test_backup_retention_keeps_last_14(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_users(app.state.session_factory)
    client = TestClient(app)
    headers = _auth_header(seeded["admin_id"], "ADMIN", app.state.jwt_secret)

    for _ in range(16):
        res = client.post("/api/admin/backups", headers=headers)
        assert res.status_code == 201

    list_res = client.get("/api/admin/backups", headers=headers)
    assert list_res.status_code == 200
    items = list_res.json()["backups"]
    assert len(items) == 14

    files = list(app.state.settings.backups_dir.glob("*.sqlite3"))
    assert len(files) == 14


def test_restore_returns_saved_state_and_creates_safety_backup(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_users(app.state.session_factory)
    client = TestClient(app)
    headers = _auth_header(seeded["admin_id"], "ADMIN", app.state.jwt_secret)

    # Take backup with 1 student
    snap_res = client.post("/api/admin/backups", headers=headers)
    assert snap_res.status_code == 201
    snap_id = snap_res.json()["backup"]["id"]

    # Mutate database: add a second student
    with app.state.session_factory() as db:
        db.add(
            Student(
                matric_number="25/TEST/002",
                surname="Temporary",
                other_names="Student Two",
                department="Mathematics",
                level=200,
            )
        )
        db.commit()

    # Restore from the first backup
    restore_res = client.post(f"/api/admin/backups/{snap_id}/restore", headers=headers)
    assert restore_res.status_code == 200
    body = restore_res.json()
    assert body["restored"] is True
    assert "safety" in body["safety_backup"].lower()

    # Database should be back to 1 student
    with app.state.session_factory() as db:
        students = list(db.scalars(select(Student)).all())
        assert len(students) == 1
        assert students[0].matric_number == "25/TEST/001"

        # Audit entry for restore preserved in restored DB
        actions = list(db.scalars(select(AuditLog.action)).all())
        assert "ADMIN_BACKUP_RESTORE" in actions

        # Safety backup file exists and is registered
        safety_row = db.execute(
            select(Backup).where(Backup.kind == "SAFETY")
        ).scalars().first()
        assert safety_row is not None
        assert (app.state.settings.backups_dir / safety_row.path).exists()


def test_restore_refused_during_active_exam(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_users(app.state.session_factory)
    client = TestClient(app)
    headers = _auth_header(seeded["admin_id"], "ADMIN", app.state.jwt_secret)

    snap_res = client.post("/api/admin/backups", headers=headers)
    assert snap_res.status_code == 201
    snap_id = snap_res.json()["backup"]["id"]

    # Insert an active IN_PROGRESS exam attempt
    with app.state.session_factory() as db:
        acad = AcademicSession(name="2025/2026")
        db.add(acad)
        db.flush()
        sem = Semester(session_id=acad.id, name="First")
        db.add(sem)
        db.flush()
        course = Course(
            semester_id=sem.id,
            tutor_id=seeded["tutor_id"],
            code="CSC101",
            title="Testing",
            department="Computer Science",
            registration_open=False,
        )
        db.add(course)
        db.flush()
        exam = Exam(
            course_id=course.id,
            title="Mid-term",
            type="Mid-term",
            duration_minutes=30,
            total_marks=30,
            pass_mark=15,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()
        db.add(
            ExamAttempt(
                exam_id=exam.id,
                student_id=seeded["student_id"],
                status="IN_PROGRESS",
                remaining_seconds=1200,
                question_order_json="[]",
                option_order_json="{}",
            )
        )
        db.commit()

    restore_res = client.post(f"/api/admin/backups/{snap_id}/restore", headers=headers)
    assert restore_res.status_code == 409
    assert "active exam" in restore_res.json()["detail"].lower()


def test_backup_role_guards_and_daily_auto(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_users(app.state.session_factory)
    client = TestClient(app)

    tutor_headers = _auth_header(seeded["tutor_id"], "TUTOR", app.state.jwt_secret)
    student_headers = _auth_header(seeded["student_id"], "STUDENT", app.state.jwt_secret)

    assert client.get("/api/admin/backups", headers=tutor_headers).status_code == 403
    assert client.post("/api/admin/backups", headers=tutor_headers).status_code == 403
    assert client.post("/api/admin/backups/1/restore", headers=tutor_headers).status_code == 403
    assert client.delete("/api/admin/backups/1", headers=tutor_headers).status_code == 403

    assert client.get("/api/admin/backups", headers=student_headers).status_code in (401, 403)
    assert client.post("/api/admin/backups", headers=student_headers).status_code in (401, 403)
    assert client.post("/api/admin/backups/1/restore", headers=student_headers).status_code in (401, 403)
    assert client.delete("/api/admin/backups/1", headers=student_headers).status_code in (401, 403)

    # Daily backup helper creates exactly one AUTO backup per day
    first = run_daily_backup_if_due(app.state.session_factory, app.state.settings)
    second = run_daily_backup_if_due(app.state.session_factory, app.state.settings)
    assert first is not None and first.kind == "AUTO"
    assert second is None


def test_backups_ui_and_control_window_artifacts(tmp_path: Path):
    app = _make_app(tmp_path)
    client = TestClient(app)

    page = client.get("/admin/backups.html")
    assert page.status_code == 200
    assert "Backup now" in page.text
    assert "Cloud backup: not set up yet" in page.text

    js = client.get("/assets/js/admin-backups.js")
    assert js.status_code == 200
    assert "alert(" not in js.text
    assert "confirm(" not in js.text
    assert "prompt(" not in js.text

    status_res = client.get("/api/server/status")
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "ok"
    assert "connected_clients" in status_res.json()

    repo_root = Path(__file__).resolve().parents[1]
    assert (repo_root / "server" / "control_window.py").exists()
    assert (repo_root / "start-control-window.bat").exists()
    import server.control_window  # noqa: F401
