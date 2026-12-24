"""Targeted pytest suite for Fix 1 (v1.3 UI and flow fixes)."""

from __future__ import annotations

from pathlib import Path
import secrets
import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.db import create_db_engine, init_db
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AuditLog,
    Course,
    Enrollment,
    Exam,
    InstitutionSettings,
    Question,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.security import hash_password
from server.app.seed import DEV_TUTOR2_EMAIL, DEV_TUTOR2_PASSWORD, seed_database


def _make_settings(tmp_path: Path, *, dev: bool = True) -> Settings:
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    web_dir = Path(__file__).resolve().parent.parent / "web"
    return Settings(
        base_dir=Path(__file__).resolve().parent.parent,
        web_dir=web_dir,
        data_dir=data_dir,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{(data_dir / 'cbt_test.db').as_posix()}",
        host="127.0.0.1",
        port=8000,
        dev=dev,
        discovery_enabled=False,
    )


def _login_staff(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_basic(app) -> dict:
    sf = app.state.session_factory
    with sf() as db:
        db.add(
            InstitutionSettings(
                name="TEST COLLEGE",
                primary_colour="#1d4ed8",
                accent_colour="#ffffff",
                setup_complete=True,
                release_secret=secrets.token_hex(32),
                registration_enabled=True,
            )
        )
        admin = User(
            role="ADMIN",
            email="admin@cbt.com",
            full_name="Admin User",
            department="Admin",
            phone="000-0001",
            password_hash=hash_password("123456789"),
            status="ACTIVE",
        )
        tutor = User(
            role="TUTOR",
            email="tutor@cbt.com",
            full_name="Tutor One",
            department="Computer Science",
            phone="000-0002",
            password_hash=hash_password("123456789"),
            status="ACTIVE",
        )
        empty_tutor = User(
            role="TUTOR",
            email="empty@cbt.com",
            full_name="Empty Tutor",
            department="Physics",
            phone="000-0003",
            password_hash=hash_password("123456789"),
            status="ACTIVE",
        )
        db.add_all([admin, tutor, empty_tutor])
        sess = AcademicSession(name="2025/2026")
        db.add(sess)
        db.flush()
        sem1 = Semester(session_id=sess.id, name="First")
        db.add(sem1)
        db.flush()
        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem1.id))
        db.add(TutorSemester(tutor_id=empty_tutor.id, semester_id=sem1.id))

        course = Course(
            semester_id=sem1.id,
            tutor_id=tutor.id,
            code="CSC101",
            title="Intro to CS",
            department="Computer Science",
            registration_open=True,
        )
        db.add(course)
        db.flush()

        s1 = Student(matric_number="00/ABC00/001", surname="Fake", other_names="One", department="CS", level=100)
        s2 = Student(matric_number="00/ABC00/002", surname="Fake", other_names="Two", department="CS", level=100)
        db.add_all([s1, s2])
        db.flush()
        db.add_all([
            Enrollment(student_id=s1.id, course_id=course.id),
            Enrollment(student_id=s2.id, course_id=course.id),
        ])
        db.commit()
        return {
            "session_id": sess.id,
            "semester_id": sem1.id,
            "course_id": course.id,
            "tutor_id": tutor.id,
        }


def test_root_redirects_to_login_and_preview_is_dev_only(tmp_path: Path):
    prod_app = create_app(_make_settings(tmp_path / "prod", dev=False))
    with TestClient(prod_app) as client:
        r_root = client.get("/", follow_redirects=False)
        assert r_root.status_code in (302, 307)
        assert r_root.headers["location"] == "/auth/login.html"
        assert client.get("/__dev/preview").status_code == 404

    dev_app = create_app(_make_settings(tmp_path / "dev", dev=True))
    with TestClient(dev_app) as client:
        r_root = client.get("/", follow_redirects=False)
        assert r_root.status_code in (302, 307)
        assert r_root.headers["location"] == "/auth/login.html"
        r_prev = client.get("/__dev/preview")
        assert r_prev.status_code == 200
        assert "Accent Stat Card Preview" in r_prev.text


def test_tutor_cannot_change_email_department_or_role(tmp_path: Path):
    app = create_app(_make_settings(tmp_path, dev=True))
    _seed_basic(app)
    with TestClient(app) as client:
        headers = _login_staff(client, "tutor@cbt.com", "123456789")
        resp = client.put(
            "/api/tutor/profile",
            headers=headers,
            json={
                "full_name": "Updated Tutor Name",
                "phone": "555-9999",
                "email": "hacked@evil.com",
                "department": "Hacked Dept",
                "role": "ADMIN",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["full_name"] == "Updated Tutor Name"
        assert data["phone"] == "555-9999"
        assert data["email"] == "tutor@cbt.com"
        assert data["department"] == "Computer Science"
        assert data["role"] == "TUTOR"


def test_exam_types_and_legacy_migration(tmp_path: Path):
    cfg = _make_settings(tmp_path, dev=True)
    app = create_app(cfg)
    ids = _seed_basic(app)

    with TestClient(app) as client:
        headers = _login_staff(client, "tutor@cbt.com", "123456789")
        for forbidden in ("Midterm", "Mid-term", "Final"):
            bad = client.post(
                "/api/tutor/exams",
                headers=headers,
                json={
                    "course_id": ids["course_id"],
                    "title": f"Bad {forbidden}",
                    "type": forbidden,
                    "duration_minutes": 30,
                    "total_marks": 20,
                    "pass_mark": 10,
                },
            )
            assert bad.status_code == 400, f"{forbidden} should be rejected"

        for allowed in ("CA", "Quiz", "Assignment", "Exam"):
            ok = client.post(
                "/api/tutor/exams",
                headers=headers,
                json={
                    "course_id": ids["course_id"],
                    "title": f"Good {allowed}",
                    "type": allowed,
                    "duration_minutes": 30,
                    "total_marks": 20,
                    "pass_mark": 10,
                },
            )
            assert ok.status_code in (200, 201), ok.text
            assert ok.json()["type"] == allowed

    # Verify legacy migration on a file-based SQLite DB creates backup and updates rows to 'Exam'.
    db_file = cfg.data_dir / "cbt_test.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("UPDATE exams SET type = 'Mid-term' WHERE title = 'Good CA'")
    conn.execute("UPDATE exams SET type = 'Final' WHERE title = 'Good Quiz'")
    conn.commit()
    conn.close()

    eng = create_db_engine(cfg)
    init_db(eng)
    with Session(eng) as s:
        types = {e.title: e.type for e in s.scalars(select(Exam)).all()}
    eng.dispose()
    assert types["Good CA"] == "Exam"
    assert types["Good Quiz"] == "Exam"
    backups = list((tmp_path / "backups").glob("pre_v13_migration_*.db"))
    assert len(backups) >= 1


def test_student_login_accepts_lowercase_and_normalises(tmp_path: Path):
    app = create_app(_make_settings(tmp_path, dev=True))
    ids = _seed_basic(app)
    with app.state.session_factory() as db:
        db.add(
            Exam(
                course_id=ids["course_id"],
                title="Login Test Exam",
                type="Exam",
                duration_minutes=30,
                total_marks=10,
                pass_mark=5,
                status="ACTIVE",
            )
        )
        db.commit()
    with TestClient(app) as client:
        resp = client.post("/api/auth/student-login", json={"matric_number": "  00/abc00/001  "})
        assert resp.status_code == 200, resp.text
        assert resp.json()["matric_number"] == "00/ABC00/001"


def test_registration_master_switch_off_refuses_collector(tmp_path: Path):
    app = create_app(_make_settings(tmp_path, dev=True))
    ids = _seed_basic(app)
    with TestClient(app) as client:
        admin_headers = _login_staff(client, "admin@cbt.com", "123456789")

        # Turn master switch OFF
        r_off = client.post(
            "/api/admin/registration-setting",
            headers=admin_headers,
            json={"registration_enabled": False},
        )
        assert r_off.status_code == 200
        assert r_off.json()["registration_enabled"] is False
        assert client.get("/api/branding").json()["registration_enabled"] is False

        # All collector endpoints refuse with "Registration is closed"
        r_courses = client.get("/api/collector/courses")
        assert r_courses.status_code == 403
        assert "Registration is closed" in r_courses.json()["detail"]

        r_check = client.get(
            f"/api/collector/check-matric?course_id={ids['course_id']}&matric_number=00/abc00/999"
        )
        assert r_check.status_code == 403
        assert "Registration is closed" in r_check.json()["detail"]

        r_reg = client.post(
            "/api/collector/register",
            json={
                "course_id": ids["course_id"],
                "matric_number": "00/abc00/999",
                "surname": "New",
                "other_names": "Student",
                "department": "CS",
                "level": 100,
            },
        )
        assert r_reg.status_code == 403
        assert "Registration is closed" in r_reg.json()["detail"]

        # Turn master switch back ON
        r_on = client.post(
            "/api/admin/registration-setting",
            headers=admin_headers,
            json={"registration_enabled": True},
        )
        assert r_on.status_code == 200
        assert r_on.json()["registration_enabled"] is True

        with app.state.session_factory() as db:
            logs = db.scalars(
                select(AuditLog).where(AuditLog.action == "REGISTRATION_SETTING_UPDATED")
            ).all()
            assert len(logs) == 2


def test_empty_tutor_sees_zero_counts_and_seed_includes_tutor2(tmp_path: Path):
    cfg = _make_settings(tmp_path, dev=True)
    eng = create_db_engine(cfg)
    seed_database(reset=True, settings=cfg, target_engine=eng)
    eng.dispose()

    app = create_app(cfg)
    with TestClient(app) as client:
        headers = _login_staff(client, DEV_TUTOR2_EMAIL, DEV_TUTOR2_PASSWORD)
        dash = client.get("/api/tutor/dashboard", headers=headers)
        assert dash.status_code == 200, dash.text
        data = dash.json()
        assert len(data["assigned_semesters"]) >= 1
        assert data["courses"] == []
        counts = data["counts"]
        assert counts["total_courses"] == 0
        assert counts["students_enrolled"] == 0
        assert counts["students_took_exams"] == 0
        assert counts["not_taken"] == 0
        assert counts["total_exams"] == 0
        assert counts["active_exams"] == 0


def test_pool_200_questions_60_shown_gives_different_orders(tmp_path: Path):
    app = create_app(_make_settings(tmp_path, dev=True))
    ids = _seed_basic(app)

    with app.state.session_factory() as db:
        exam = Exam(
            course_id=ids["course_id"],
            title="Pool 200 Exam",
            type="Exam",
            duration_minutes=60,
            total_marks=60,
            pass_mark=30,
            show_count=60,
            shuffle_questions=True,
            shuffle_options=True,
            allow_review=False,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()
        for i in range(200):
            db.add(
                Question(
                    exam_id=exam.id,
                    type="MULTIPLE_CHOICE",
                    text=f"Pool question {i + 1}?",
                    option_a="Opt A",
                    option_b="Opt B",
                    option_c="Opt C",
                    option_d="Opt D",
                    correct_option="A",
                    marks=1.0,
                )
            )
        db.commit()
        exam_id = exam.id

    with TestClient(app) as client:
        s1_tok = client.post("/api/auth/student-login", json={"matric_number": "00/ABC00/001"}).json()["access_token"]
        s2_tok = client.post("/api/auth/student-login", json={"matric_number": "00/ABC00/002"}).json()["access_token"]

        a1 = client.post(f"/api/student/exams/{exam_id}/start", headers={"Authorization": f"Bearer {s1_tok}"}, json={}).json()
        a2 = client.post(f"/api/student/exams/{exam_id}/start", headers={"Authorization": f"Bearer {s2_tok}"}, json={}).json()

        q1 = client.get(f"/api/student/attempts/{a1['attempt_id']}", headers={"Authorization": f"Bearer {s1_tok}"}).json()["questions"]
        q2 = client.get(f"/api/student/attempts/{a2['attempt_id']}", headers={"Authorization": f"Bearer {s2_tok}"}).json()["questions"]

        assert len(q1) == 60
        assert len(q2) == 60
        ids1 = [q["id"] for q in q1]
        ids2 = [q["id"] for q in q2]
        assert ids1 != ids2


def test_ui_notices_and_readonly_profile_markup():
    root = Path(__file__).resolve().parent.parent
    collector_html = (root / "web" / "collector" / "index.html").read_text(encoding="utf-8")
    assert (
        "Please check your details carefully. Students or instructor cannot edit wrong Matric number after submitting"
        in collector_html
    )
    assert '<select class="input" id="collector-course"' in collector_html
    assert "text-transform: uppercase" in collector_html

    login_html = (root / "web" / "auth" / "login.html").read_text(encoding="utf-8")
    assert "text-transform: uppercase" in login_html

    shell_js = (root / "web" / "assets" / "js" / "shell.js").read_text(encoding="utf-8")
    assert "/collector/index.html" not in shell_js

    profile_html = (root / "web" / "tutor" / "profile.html").read_text(encoding="utf-8")
    assert 'id="prof-email" type="email" placeholder="example@nh.com" disabled' in profile_html
    assert 'id="prof-department" type="text" placeholder="e.g. Computer Science" disabled' in profile_html
    assert 'id="prof-role" type="text" disabled' in profile_html
