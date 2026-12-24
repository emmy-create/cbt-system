"""Fix 2 (v1.3) tests: departments, course catalogue & claiming, Semester/Term mode, and v2->v3 migration."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, inspect, select

from server.app.config import Settings
from server.app.db import CURRENT_SCHEMA_VERSION, init_db
from server.app.main import create_app
from server.app.models import AcademicSession, Course, Department, SchemaVersion, Semester, User


ROOT_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, *, dev: bool = True) -> Settings:
    db_file = tmp_path / "data" / "cbt.sqlite3"
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=ROOT_DIR,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
    )


def _setup_admin(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/setup",
        data={
            "admin_full_name": "Admin One",
            "admin_email": "admin@test.edu",
            "admin_password": "AdminPassword123",
        },
    )
    assert r.status_code == 201, r.text
    login = client.post(
        "/api/auth/staff-login",
        json={"email": "admin@test.edu", "password": "AdminPassword123"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _login_staff(client: TestClient, email: str, password: str) -> dict[str, str]:
    login = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_tutor(client: TestClient, admin_headers: dict[str, str], email: str, name: str, dept: str | None = None) -> int:
    r = client.post(
        "/api/admin/tutors",
        headers=admin_headers,
        json={
            "full_name": name,
            "email": email,
            "password": "TutorPassword123",
            "department": dept,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_departments_duplicates_case_and_spaces_and_delete_block(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_h = _setup_admin(client)

        # Create department
        r1 = client.post("/api/admin/departments", headers=admin_h, json={"name": "Computer Science"})
        assert r1.status_code == 201, r1.text
        dept_id = r1.json()["id"]

        # Duplicate ignoring case and extra spaces -> 409
        r_dup = client.post(
            "/api/admin/departments",
            headers=admin_h,
            json={"name": "  computer   SCIENCE  "},
        )
        assert r_dup.status_code == 409

        # Tutor quick-add duplicate also blocked
        _create_tutor(client, admin_h, "t1@test.edu", "Tutor One", dept="Computer Science")
        t1_h = _login_staff(client, "t1@test.edu", "TutorPassword123")
        r_tdup = client.post(
            "/api/tutor/departments",
            headers=t1_h,
            json={"name": "COMPUTER   science"},
        )
        assert r_tdup.status_code == 409

        # Tutor can add a genuinely new department
        r_tnew = client.post(
            "/api/tutor/departments",
            headers=t1_h,
            json={"name": "  Software   Engineering "},
        )
        assert r_tnew.status_code == 201, r_tnew.text
        assert r_tnew.json()["name"] == "Software Engineering"
        unused_id = r_tnew.json()["id"]

        # Delete blocked while Computer Science is used by Tutor One
        r_del_used = client.delete(f"/api/admin/departments/{dept_id}", headers=admin_h)
        assert r_del_used.status_code == 409
        assert "still used" in r_del_used.json()["detail"].lower()

        # Delete allowed for unused department
        r_del_unused = client.delete(f"/api/admin/departments/{unused_id}", headers=admin_h)
        assert r_del_unused.status_code == 200


def test_student_excel_upload_adds_unknown_departments(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_h = _setup_admin(client)
        sess = client.post("/api/admin/sessions", headers=admin_h, json={"name": "2025/2026"}).json()
        sem_id = sess["semesters"][0]["id"]
        t1_id = _create_tutor(client, admin_h, "t1@test.edu", "Tutor One", dept="Physics")
        client.post(f"/api/admin/semesters/{sem_id}/tutors", headers=admin_h, json={"tutor_id": t1_id})
        t1_h = _login_staff(client, "t1@test.edu", "TutorPassword123")

        course = client.post(
            "/api/tutor/courses",
            headers=t1_h,
            json={"code": "PHY 101", "title": "General Physics", "department": "Physics", "semester_id": sem_id},
        ).json()

        wb = Workbook()
        ws = wb.active
        ws.title = "Students"
        ws.append(["Matric Number", "Full Name", "Department", "Level"])
        ws.append(["25/PHY/001", "Fake Student", "Astrophysics", 100])
        ws.append(["25/PHY/002", "Fake Two", "physics", 200])
        buf = BytesIO()
        wb.save(buf)

        up = client.post(
            f"/api/tutor/courses/{course['id']}/students/upload-excel",
            headers=t1_h,
            files={"file": ("students.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"skip_duplicates": "true"},
        )
        assert up.status_code == 200, up.text
        data = up.json()
        assert data["added"] == 2
        assert "Astrophysics" in data["departments_added"]
        assert len(data["departments_added"]) == 1

        depts = [d["name"] for d in client.get("/api/departments").json()["items"]]
        assert "Astrophysics" in depts


def test_course_claiming_duplicate_code_and_admin_release(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_h = _setup_admin(client)
        sess = client.post("/api/admin/sessions", headers=admin_h, json={"name": "2025/2026"}).json()
        sem_id = sess["semesters"][0]["id"]

        t1_id = _create_tutor(client, admin_h, "t1@test.edu", "Tutor One", dept="Computer Science")
        t2_id = _create_tutor(client, admin_h, "t2@test.edu", "Tutor Two", dept="Computer Science")
        client.post(f"/api/admin/semesters/{sem_id}/tutors", headers=admin_h, json={"tutor_id": t1_id})
        client.post(f"/api/admin/semesters/{sem_id}/tutors", headers=admin_h, json={"tutor_id": t2_id})
        t1_h = _login_staff(client, "t1@test.edu", "TutorPassword123")
        t2_h = _login_staff(client, "t2@test.edu", "TutorPassword123")

        # Admin creates an unclaimed catalogue course
        cat = client.post(
            "/api/admin/courses",
            headers=admin_h,
            json={
                "code": "CSC 101",
                "title": "Intro to CS",
                "department": "Computer Science",
                "semester_id": sem_id,
            },
        )
        assert cat.status_code == 201, cat.text
        course_id = cat.json()["id"]
        assert cat.json()["claimed"] is False

        # Both tutors see it before claiming
        assert [c["id"] for c in client.get(f"/api/tutor/catalogue?semester_id={sem_id}", headers=t1_h).json()["items"]] == [course_id]
        assert [c["id"] for c in client.get(f"/api/tutor/catalogue?semester_id={sem_id}", headers=t2_h).json()["items"]] == [course_id]

        # Tutor 1 claims it
        claim1 = client.post("/api/tutor/courses/claim", headers=t1_h, json={"course_id": course_id})
        assert claim1.status_code == 200, claim1.text

        # Disappears from Tutor 2's pick list and direct claim is refused
        assert client.get(f"/api/tutor/catalogue?semester_id={sem_id}", headers=t2_h).json()["items"] == []
        claim2 = client.post("/api/tutor/courses/claim", headers=t2_h, json={"course_id": course_id})
        assert claim2.status_code == 409

        # Duplicate course code (ignoring case and spaces) refused for Tutor 2 in same session/period
        dup = client.post(
            "/api/tutor/courses",
            headers=t2_h,
            json={
                "code": "csc101",
                "title": "Duplicate Attempt",
                "department": "Computer Science",
                "semester_id": sem_id,
            },
        )
        assert dup.status_code == 409
        assert "already exists" in dup.json()["detail"].lower()

        # Admin releases the course -> reappears for Tutor 2
        rel = client.post(f"/api/admin/courses/{course_id}/release", headers=admin_h)
        assert rel.status_code == 200
        assert rel.json()["claimed"] is False
        assert [c["id"] for c in client.get(f"/api/tutor/catalogue?semester_id={sem_id}", headers=t2_h).json()["items"]] == [course_id]

        # Admin reassigns to Tutor 2
        rea = client.post(f"/api/admin/courses/{course_id}/reassign", headers=admin_h, json={"tutor_id": t2_id})
        assert rea.status_code == 200
        assert rea.json()["tutor_id"] == t2_id


def test_semester_and_term_modes(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_h = _setup_admin(client)

        # Default is Semester mode -> creates 2 semesters
        s1 = client.post("/api/admin/sessions", headers=admin_h, json={"name": "2025/2026"})
        assert s1.status_code == 201
        assert [p["name"] for p in s1.json()["semesters"]] == ["First Semester", "Second Semester"]

        # Switch to Term mode
        sw = client.post("/api/admin/period-setting", headers=admin_h, json={"period_type": "TERM"})
        assert sw.status_code == 200
        assert sw.json()["period_type"] == "TERM"
        assert sw.json()["period_label"] == "Term"

        # New session creates 3 terms
        s2 = client.post("/api/admin/sessions", headers=admin_h, json={"name": "2026/2027"})
        assert s2.status_code == 201
        assert [p["name"] for p in s2.json()["semesters"]] == ["First Term", "Second Term", "Third Term"]

        # Existing session keeps its original 2 semesters
        sessions = {s["name"]: [p["name"] for p in s["semesters"]] for s in client.get("/api/admin/sessions", headers=admin_h).json()["items"]}
        assert sessions["2025/2026"] == ["First Semester", "Second Semester"]
        assert sessions["2026/2027"] == ["First Term", "Second Term", "Third Term"]


def test_v2_to_v3_migration_preserves_data_and_creates_backup(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "legacy_v2.sqlite3"

    # Create a minimal v2-style SQLite database without departments, period_type, or code_norm.
    conn = sqlite3.connect(str(db_file))
    try:
        conn.executescript(
            """
            CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at DATETIME NOT NULL, description VARCHAR(255));
            INSERT INTO schema_version (version, applied_at, description) VALUES (2, '2026-01-01T00:00:00', 'v2');

            CREATE TABLE institution_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name VARCHAR(255) NOT NULL,
                logo_path VARCHAR(512),
                primary_colour VARCHAR(32) NOT NULL,
                accent_colour VARCHAR(32) NOT NULL,
                setup_complete BOOLEAN NOT NULL,
                grade_scale_json TEXT NOT NULL,
                release_secret VARCHAR(128) NOT NULL,
                cloud_url VARCHAR(512),
                registration_enabled BOOLEAN NOT NULL DEFAULT 1
            );
            INSERT INTO institution_settings (name, primary_colour, accent_colour, setup_complete, grade_scale_json, release_secret, registration_enabled)
            VALUES ('Legacy School', '#1d4ed8', '#ffffff', 1, '[]', 'secret', 1);

            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role VARCHAR(20) NOT NULL,
                email VARCHAR(255) NOT NULL UNIQUE,
                full_name VARCHAR(255) NOT NULL,
                department VARCHAR(255),
                phone VARCHAR(64),
                password_hash VARCHAR(255) NOT NULL,
                password_prompt_pending BOOLEAN NOT NULL DEFAULT 0,
                status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until DATETIME,
                created_at DATETIME NOT NULL
            );
            INSERT INTO users (role, email, full_name, department, password_hash, created_at)
            VALUES ('TUTOR', 'old@school.test', 'Old Tutor', 'Mathematics', 'hash', '2026-01-01T00:00:00');

            CREATE TABLE academic_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(64) NOT NULL UNIQUE, created_at DATETIME NOT NULL);
            INSERT INTO academic_sessions (name, created_at) VALUES ('2024/2025', '2026-01-01T00:00:00');

            CREATE TABLE semesters (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, name VARCHAR(64) NOT NULL);
            INSERT INTO semesters (session_id, name) VALUES (1, 'First');

            CREATE TABLE courses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                semester_id INTEGER NOT NULL,
                tutor_id INTEGER NOT NULL,
                code VARCHAR(32) NOT NULL,
                title VARCHAR(255) NOT NULL,
                department VARCHAR(255),
                registration_open BOOLEAN NOT NULL,
                created_at DATETIME NOT NULL
            );
            INSERT INTO courses (semester_id, tutor_id, code, title, department, registration_open, created_at)
            VALUES (1, 1, 'MTH 101', 'Algebra', 'Mathematics', 1, '2026-01-01T00:00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()

    eng = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    version = init_db(eng)
    assert version == CURRENT_SCHEMA_VERSION == 4

    # Pre-migration backup was created
    backups = list((tmp_path / "backups").glob("pre_v13_fix2_migration_*.db"))
    assert len(backups) == 1

    # Verify schema and preserved data
    insp = inspect(eng)
    assert "departments" in insp.get_table_names()
    assert "used_owner_resets" in insp.get_table_names()
    course_cols = {c["name"]: c for c in insp.get_columns("courses")}
    assert course_cols["tutor_id"]["nullable"] is True
    assert "code_norm" in course_cols
    inst_cols = {c["name"] for c in insp.get_columns("institution_settings")}
    assert "owner_password_hash" in inst_cols
    assert "period_type" in inst_cols

    with eng.connect() as c:
        row = c.execute(select(Course.code, Course.code_norm, Course.tutor_id, Course.title)).one()
        assert row == ("MTH 101", "MTH101", 1, "Algebra")
        depts = [r[0] for r in c.execute(select(Department.name)).all()]
        assert "Mathematics" in depts
        tutor_email = c.execute(select(User.email)).scalar()
        assert tutor_email == "old@school.test"
        sess_name = c.execute(select(AcademicSession.name)).scalar()
        assert sess_name == "2024/2025"
        sem_name = c.execute(select(Semester.name)).scalar()
        assert sem_name == "First"
        sv = c.execute(select(SchemaVersion.version).where(SchemaVersion.version == 4)).scalar()
        assert sv == 4

    eng.dispose()
