"""Phase 6A tests: signed client token enforcement, discovery metadata, and client shell rules."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.config import Settings
from server.app.discovery import build_announcement_packet
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    Course,
    Enrollment,
    Exam,
    InstitutionSettings,
    Question,
    Semester,
    Student,
    User,
)
from server.app.routes_student import CLIENT_TOKEN_HEADER
from server.app.security import create_access_token, create_client_token, hash_password


def _make_app(tmp_path: Path, *, dev: bool):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "test.db"
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=Path(__file__).resolve().parents[1],
        data_dir=data_dir,
        logs_dir=logs_dir,
        web_dir=Path(__file__).resolve().parents[1] / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret="test-jwt-secret-phase6a-at-least-32-bytes-long",
        discovery_enabled=False,
    )
    return create_app(settings)


def _seed_fixture(session_factory):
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
        db.add_all([admin, tutor])
        db.flush()

        acad = AcademicSession(name="2025/2026")
        db.add(acad)
        db.flush()
        sem = Semester(session_id=acad.id, name="First")
        db.add(sem)
        db.flush()
        course = Course(
            semester_id=sem.id,
            tutor_id=tutor.id,
            code="CSC102",
            title="Client Shell Testing",
            department="Computing",
            registration_open=True,
        )
        db.add(course)
        db.flush()
        exam = Exam(
            course_id=course.id,
            title="Phase 6A Test Exam",
            type="Quiz",
            duration_minutes=15,
            total_marks=2.0,
            pass_mark=1.0,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()
        db.add(
            Question(
                exam_id=exam.id,
                type="TRUE_FALSE",
                text="The client app sends a signed token.",
                option_a="True",
                option_b="False",
                correct_option="A",
                marks=2.0,
            )
        )
        student = Student(
            matric_number="FAKE-6A-001",
            surname="Tester",
            other_names="Alpha",
            department="Computing",
            level=200,
        )
        db.add(student)
        db.flush()
        db.add(Enrollment(student_id=student.id, course_id=course.id))
        db.commit()
        return {
            "matric": student.matric_number,
            "exam_id": exam.id,
            "admin_email": admin.email,
            "admin_password": "AdminPass123!",
        }


def test_client_info_and_token_endpoints(tmp_path: Path):
    app = _make_app(tmp_path, dev=False)
    with TestClient(app) as client:
        info_resp = client.get("/api/client/info")
        assert info_resp.status_code == 200
        info = info_resp.json()
        assert info["app"] == "cbt"
        assert info["server_id"] == app.state.server_id
        assert len(info["server_code"]) == 6
        assert info["port"] == 8000
        assert info["mdns_name"] == "cbt-server.local"

        token_resp = client.post("/api/client/token")
        assert token_resp.status_code == 200
        body = token_resp.json()
        assert body["client_token"]
        assert body["server_id"] == app.state.server_id
        assert body["server_code"] == info["server_code"]
        assert body["expires_in"] > 0


def test_production_mode_enforces_signed_client_token(tmp_path: Path):
    app = _make_app(tmp_path, dev=False)
    fixture = _seed_fixture(app.state.session_factory)

    with TestClient(app) as client:
        # 1. Missing token -> refused
        r_missing = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
        )
        assert r_missing.status_code == 403
        assert r_missing.json()["detail"] == "Please use the exam app."

        # 2. Tampered token -> refused
        valid_token = client.post("/api/client/token").json()["client_token"]
        tampered = valid_token[:-4] + ("AAAA" if not valid_token.endswith("AAAA") else "BBBB")
        r_tampered = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
            headers={CLIENT_TOKEN_HEADER: tampered},
        )
        assert r_tampered.status_code == 403
        assert r_tampered.json()["detail"] == "Please use the exam app."

        # 3. Token signed with wrong secret -> refused
        wrong_secret = create_client_token(
            server_id=app.state.server_id,
            secret="someone-elses-secret-at-least-32-bytes-long",
        )
        r_wrong_secret = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
            headers={CLIENT_TOKEN_HEADER: wrong_secret},
        )
        assert r_wrong_secret.status_code == 403
        assert r_wrong_secret.json()["detail"] == "Please use the exam app."

        # 4. Token for a different server_id -> refused
        wrong_server = create_client_token(
            server_id="other-server-id",
            secret=app.state.jwt_secret,
        )
        r_wrong_server = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
            headers={CLIENT_TOKEN_HEADER: wrong_server},
        )
        assert r_wrong_server.status_code == 403
        assert r_wrong_server.json()["detail"] == "Please use the exam app."

        # 5. User JWT passed instead of client token -> refused
        staff_jwt = create_access_token(
            user_id=1,
            role="ADMIN",
            secret=app.state.jwt_secret,
        )
        r_user_jwt = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
            headers={CLIENT_TOKEN_HEADER: staff_jwt},
        )
        assert r_user_jwt.status_code == 403
        assert r_user_jwt.json()["detail"] == "Please use the exam app."

        # 6. Staff/Admin login works WITHOUT a client token in production mode
        r_admin = client.post(
            "/api/auth/staff-login",
            json={"email": fixture["admin_email"], "password": fixture["admin_password"]},
        )
        assert r_admin.status_code == 200
        assert r_admin.json()["role"] == "ADMIN"

        # 7. Valid client token -> accepted and student can start exam
        r_ok = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"], "computer_name": "LAB-PC-6A"},
            headers={CLIENT_TOKEN_HEADER: valid_token},
        )
        assert r_ok.status_code == 200
        access_token = r_ok.json()["access_token"]

        r_start = client.post(
            f"/api/student/exams/{fixture['exam_id']}/start",
            headers={
                "Authorization": f"Bearer {access_token}",
                CLIENT_TOKEN_HEADER: valid_token,
            },
        )
        assert r_start.status_code == 200
        assert r_start.json()["total_questions"] == 1


def test_dev_mode_allows_browser_student_login(tmp_path: Path):
    app = _make_app(tmp_path, dev=True)
    fixture = _seed_fixture(app.state.session_factory)

    with TestClient(app) as client:
        resp = client.post(
            "/api/auth/student-login",
            json={"matric_number": fixture["matric"]},
        )
        assert resp.status_code == 200
        assert resp.json()["role"] == "STUDENT"


def test_discovery_packet_format():
    packet = build_announcement_packet(
        server_id="abc123def456",
        server_code="AB12CD",
        port=8000,
        mdns_name="cbt-server.local",
    )
    assert packet == {
        "app": "cbt",
        "server_id": "abc123def456",
        "server_code": "AB12CD",
        "port": 8000,
        "mdns_name": "cbt-server.local",
    }


def test_network_button_slot_remains_empty():
    exam_html = (Path(__file__).resolve().parents[1] / "web" / "student" / "exam.html").read_text(
        encoding="utf-8"
    )
    match = re.search(r'<div[^>]*id="network-button-slot"[^>]*>(.*?)</div>', exam_html, re.DOTALL)
    assert match is not None
    assert match.group(1).strip() == ""
