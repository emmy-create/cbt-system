"""Phase 7 tests: Student information collector API and web UI."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.config import Settings
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AuditLog,
    Course,
    InstitutionSettings,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.routes_auth import LoginRateLimiter
from server.app.security import create_access_token, hash_password


def _make_app(tmp_path: Path, *, dev: bool = True):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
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
        jwt_secret="test-jwt-secret-phase7-at-least-32-bytes-long",
        discovery_enabled=False,
    )
    return create_app(settings)


def _seed_courses(session_factory):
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
        tutor = User(
            role="TUTOR",
            email="tutor@example.test",
            full_name="Fake Tutor",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        db.add(tutor)
        db.flush()

        acad = AcademicSession(name="2025/2026")
        db.add(acad)
        db.flush()
        sem1 = Semester(session_id=acad.id, name="First")
        sem2 = Semester(session_id=acad.id, name="Second")
        db.add_all([sem1, sem2])
        db.flush()

        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem1.id))
        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem2.id))

        open_course = Course(
            semester_id=sem1.id,
            tutor_id=tutor.id,
            code="CSC101",
            title="Intro to Computing",
            department="Computer Science",
            registration_open=True,
        )
        closed_course = Course(
            semester_id=sem1.id,
            tutor_id=tutor.id,
            code="MTH102",
            title="Linear Algebra",
            department="Mathematics",
            registration_open=False,
        )
        db.add_all([open_course, closed_course])
        db.commit()
        return {
            "tutor_id": tutor.id,
            "tutor_email": tutor.email,
            "sem1_id": sem1.id,
            "sem2_id": sem2.id,
            "open_course_id": open_course.id,
            "closed_course_id": closed_course.id,
        }


def test_open_and_closed_course_listing(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_courses(app.state.session_factory)
    client = TestClient(app)

    res = client.get("/api/collector/courses")
    assert res.status_code == 200
    courses = res.json()["courses"]
    ids = [c["id"] for c in courses]
    assert seeded["open_course_id"] in ids
    assert seeded["closed_course_id"] not in ids
    assert courses[0]["semester_name"] == "First"
    assert courses[0]["session_name"] == "2025/2026"


def test_closed_course_refused_on_direct_requests(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_courses(app.state.session_factory)
    client = TestClient(app)

    check = client.get(
        "/api/collector/check-matric",
        params={"course_id": seeded["closed_course_id"], "matric_number": "25/ENG08/001"},
    )
    assert check.status_code == 403

    reg = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["closed_course_id"],
            "matric_number": "25/ENG08/001",
            "surname": "Fake",
            "other_names": "Student One",
            "department": "Computer Science",
            "level": 100,
        },
    )
    assert reg.status_code == 403
    assert "closed" in reg.json()["detail"].lower()


def test_matric_normalization_any_format_and_duplicate_rejection(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_courses(app.state.session_factory)
    client = TestClient(app)

    # First format: slash-based with spaces and lowercase
    r1 = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["open_course_id"],
            "matric_number": "  25/eng08/001  ",
            "surname": "Alpha",
            "other_names": "Sample One",
            "department": "Computer Science",
            "level": 200,
        },
    )
    assert r1.status_code == 201
    body1 = r1.json()
    assert body1["matric_number"] == "25/ENG08/001"
    assert body1["full_name"] == "Alpha Sample One"

    # Second format: long alphanumeric ID
    r2 = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["open_course_id"],
            "matric_number": " 656358263557536bjc ",
            "surname": "Beta",
            "other_names": "Sample Two",
            "department": "Software Engineering",
            "level": 300,
        },
    )
    assert r2.status_code == 201
    assert r2.json()["matric_number"] == "656358263557536BJC"

    # Duplicate check endpoint
    dup_check = client.get(
        "/api/collector/check-matric",
        params={"course_id": seeded["open_course_id"], "matric_number": "25/eng08/001"},
    )
    assert dup_check.status_code == 200
    assert dup_check.json()["already_registered"] is True
    assert dup_check.json()["message"] == "Already registered"

    # Duplicate registration rejected
    dup_reg = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["open_course_id"],
            "matric_number": " 25/eng08/001",
            "surname": "Changed",
            "other_names": "Name",
            "department": "Other Dept",
            "level": 400,
        },
    )
    assert dup_reg.status_code == 409
    assert "Already registered" in dup_reg.json()["detail"]

    # Existing record was NOT overwritten
    with app.state.session_factory() as db:
        student = db.execute(
            select(Student).where(Student.matric_number == "25/ENG08/001")
        ).scalar_one()
        assert student.surname == "Alpha"
        assert student.other_names == "Sample One"
        assert student.department == "Computer Science"
        assert student.level == 200


def test_record_appears_in_tutor_student_list_and_audit_log(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed_courses(app.state.session_factory)
    client = TestClient(app)

    reg = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["open_course_id"],
            "matric_number": "  00/abc00/007 ",
            "surname": "Gamma",
            "other_names": "Sample Three",
            "department": "Cyber Security",
            "level": 100,
        },
    )
    assert reg.status_code == 201

    tutor_token = create_access_token(
        user_id=seeded["tutor_id"],
        role="TUTOR",
        secret=app.state.jwt_secret,
    )
    headers = {"Authorization": f"Bearer {tutor_token}"}

    # Tutor sees the student immediately in the right course
    students_res = client.get(
        f"/api/tutor/courses/{seeded['open_course_id']}/students",
        headers=headers,
    )
    assert students_res.status_code == 200
    rows = students_res.json()["items"]
    assert len(rows) == 1
    assert rows[0]["matric_number"] == "00/ABC00/007"
    assert rows[0]["full_name"] == "Gamma Sample Three"
    assert rows[0]["department"] == "Cyber Security"
    assert rows[0]["level"] == 100

    # System audit log entry: course, matric, and time only (no surname/other names/dept/level)
    with app.state.session_factory() as db:
        entry = db.execute(
            select(AuditLog).where(AuditLog.action == "COLLECTOR_REGISTER")
        ).scalar_one()
        assert entry.user_id is None
        assert entry.target == f"course:{seeded['open_course_id']}"
        assert "CSC101" in (entry.detail or "")
        assert "00/ABC00/007" in (entry.detail or "")
        assert "Gamma" not in (entry.detail or "")
        assert "Sample Three" not in (entry.detail or "")
        assert "Cyber Security" not in (entry.detail or "")


def test_collector_rate_limit(tmp_path: Path):
    app = _make_app(tmp_path)
    app.state.collector_rate_limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    seeded = _seed_courses(app.state.session_factory)
    client = TestClient(app)

    for idx in range(3):
        res = client.post(
            "/api/collector/register",
            json={
                "course_id": seeded["open_course_id"],
                "matric_number": f"RL/00/{idx}",
                "surname": "Rate",
                "other_names": f"User {idx}",
                "department": "Computer Science",
                "level": 100,
            },
        )
        assert res.status_code == 201

    blocked = client.post(
        "/api/collector/register",
        json={
            "course_id": seeded["open_course_id"],
            "matric_number": "RL/00/99",
            "surname": "Rate",
            "other_names": "Blocked User",
            "department": "Computer Science",
            "level": 100,
        },
    )
    assert blocked.status_code == 429


def test_collector_ui_pages_and_no_browser_popups(tmp_path: Path):
    app = _make_app(tmp_path)
    client = TestClient(app)

    page = client.get("/collector/index.html")
    assert page.status_code == 200
    assert 'placeholder="00/ABC00/000"' in page.text
    assert 'placeholder="e.g. Surname"' in page.text
    assert 'placeholder="e.g. Other Names"' in page.text
    assert 'placeholder="e.g. Computer Science"' in page.text

    login_page = client.get("/auth/login.html")
    assert login_page.status_code == 200
    assert "New here? Register for a course" in login_page.text
    assert "/collector/index.html" in login_page.text

    js = client.get("/assets/js/collector.js")
    assert js.status_code == 200
    assert "alert(" not in js.text
    assert "confirm(" not in js.text
    assert "prompt(" not in js.text

    shell_js = client.get("/assets/js/shell.js")
    assert shell_js.status_code == 200
    assert "/collector/index.html" not in shell_js.text
