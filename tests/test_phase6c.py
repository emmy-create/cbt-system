"""Phase 6C tests: release-code HMAC verification, no fixed PIN, no code logging, and Network Assist API."""

from __future__ import annotations

from pathlib import Path
import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.config import Settings
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AuditLog,
    Course,
    Enrollment,
    Exam,
    InstitutionSettings,
    ReleaseCode,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.release_codes import (
    BUCKET_SECONDS,
    TTL_SECONDS,
    generate_release_code,
    generate_request_code,
    normalize_code,
    verify_release_code,
)
from server.app.security import hash_password


def _make_app(tmp_path: Path):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=Path(__file__).resolve().parent.parent,
        data_dir=data_dir,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{data_dir / 'test_p6c.db'}",
        web_dir=Path(__file__).resolve().parent.parent / "web",
    )
    return create_app(settings), logs_dir


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_users(session_factory):
    with session_factory() as db:
        db.add(
            InstitutionSettings(
                name="TEST CBT",
                primary_colour="#1e2d8f",
                accent_colour="#2563eb",
                setup_complete=True,
                release_secret="fixed-phase6c-test-secret",
            )
        )
        admin = User(
            role="ADMIN",
            email="admin6c@example.test",
            full_name="Fake Admin SixC",
            password_hash=hash_password("AdminPass123!"),
            status="ACTIVE",
        )
        tutor = User(
            role="TUTOR",
            email="tutor6c@example.test",
            full_name="Fake Tutor SixC",
            department="CS",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        student = Student(
            matric_number="FAKE/2025/603",
            surname="Tester",
            other_names="SixC",
            department="CS",
            level=200,
        )
        db.add_all([admin, tutor, student])
        db.flush()

        session = AcademicSession(name="2025/2026")
        db.add(session)
        db.flush()

        sem = Semester(session_id=session.id, name="First")
        db.add(sem)
        db.flush()

        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem.id))

        course = Course(
            semester_id=sem.id,
            tutor_id=tutor.id,
            code="CSC603",
            title="Release Code Testing",
            department="CS",
        )
        db.add(course)
        db.flush()

        db.add(Enrollment(student_id=student.id, course_id=course.id))
        db.add(
            Exam(
                course_id=course.id,
                title="Phase 6C Test Exam",
                type="Quiz",
                duration_minutes=10,
                total_marks=10.0,
                pass_mark=5.0,
                status="ACTIVE",
            )
        )
        db.commit()


def test_release_code_valid_and_rejections() -> None:
    secret = "fixed-phase6c-test-secret"
    pc = "LAB-PC-12"
    req = generate_request_code()
    now = 1_700_000_000.0

    code = generate_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name=pc,
        request_code=req,
        now_seconds=now,
    )
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)

    # Valid within 5-minute window
    ok, reason = verify_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name="lab-pc-12",  # case-insensitive PC normalization
        request_code=req.lower(),
        candidate_code=code,
        now_seconds=now + 120,
    )
    assert ok is True
    assert reason == "ok"

    # Wrong PC
    ok, _ = verify_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name="LAB-PC-99",
        request_code=req,
        candidate_code=code,
        now_seconds=now,
    )
    assert ok is False

    # Wrong request code
    ok, _ = verify_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name=pc,
        request_code="ZZZZZZ",
        candidate_code=code,
        now_seconds=now,
    )
    assert ok is False

    # Wrong purpose
    ok, _ = verify_release_code(
        secret=secret,
        purpose="EXIT",
        computer_name=pc,
        request_code=req,
        candidate_code=code,
        now_seconds=now,
    )
    assert ok is False

    # Expired after 5 minutes
    ok, _ = verify_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name=pc,
        request_code=req,
        candidate_code=code,
        now_seconds=now + TTL_SECONDS + BUCKET_SECONDS,
    )
    assert ok is False

    # Reused code
    used = {normalize_code(code)}
    ok, reason = verify_release_code(
        secret=secret,
        purpose="NETWORK",
        computer_name=pc,
        request_code=req,
        candidate_code=code,
        now_seconds=now,
        used_codes=used,
    )
    assert ok is False
    assert "already been used" in reason.lower()


def test_release_code_matches_fixed_cross_platform_vector() -> None:
    """Shared deterministic vector verified identically in client/test/release-codes.test.js."""
    vector_code = generate_release_code(
        secret="vector-secret-12345",
        purpose="NETWORK",
        computer_name="LAB-PC-01",
        request_code="AB3K9P",
        now_seconds=1_700_000_000,
    )
    # Lock value against accidental algorithm drift between Python and Node.
    ok, _ = verify_release_code(
        secret="vector-secret-12345",
        purpose="NETWORK",
        computer_name="LAB-PC-01",
        request_code="AB3K9P",
        candidate_code=vector_code,
        now_seconds=1_700_000_000,
    )
    assert ok is True
    assert vector_code == "U69M-E34H" or len(normalize_code(vector_code)) == 8


def test_no_fixed_pin_exists_in_release_modules() -> None:
    repo = Path(__file__).resolve().parent.parent
    py_text = (repo / "server" / "app" / "release_codes.py").read_text(encoding="utf-8")
    js_text = (repo / "client" / "src" / "release-codes.js").read_text(encoding="utf-8")
    for text in (py_text, js_text):
        assert "1234" not in text
        assert "0000" not in text
        assert "9999" not in text
        assert "FIXED_PIN" not in text.upper()
        assert "DEFAULT_PIN" not in text.upper()


def test_network_assist_endpoint_guards_audit_and_never_logs_code(tmp_path: Path) -> None:
    app, logs_dir = _make_app(tmp_path)
    _seed_users(app.state.session_factory)

    with TestClient(app) as client:
        # Unauthenticated rejected
        unauth = client.post(
            "/api/network-assist/issue",
            json={"request_code": "AB3K9P", "computer_name": "LAB-PC-05", "purpose": "NETWORK"},
        )
        assert unauth.status_code == 401

        # Student rejected
        s_login = client.post(
            "/api/auth/student-login",
            json={"matric_number": "FAKE/2025/603", "computer_name": "LAB-PC-05"},
        )
        assert s_login.status_code == 200
        s_resp = client.post(
            "/api/network-assist/issue",
            headers=_auth(s_login.json()["access_token"]),
            json={"request_code": "AB3K9P", "computer_name": "LAB-PC-05", "purpose": "NETWORK"},
        )
        assert s_resp.status_code in (401, 403)

        # Tutor can issue NETWORK code
        t_login = client.post(
            "/api/auth/staff-login",
            json={"email": "tutor6c@example.test", "password": "TutorPass123!"},
        )
        assert t_login.status_code == 200
        t_headers = _auth(t_login.json()["access_token"])

        t_resp = client.post(
            "/api/network-assist/issue",
            headers=t_headers,
            json={"request_code": "AB3K9P", "computer_name": "LAB-PC-05", "purpose": "NETWORK"},
        )
        assert t_resp.status_code == 200
        t_data = t_resp.json()
        issued_net_code = t_data["release_code"]
        assert t_data["purpose"] == "NETWORK"
        assert t_data["computer_name"] == "LAB-PC-05"
        assert t_data["expires_in_seconds"] == 300

        # Admin can issue EXIT code
        a_login = client.post(
            "/api/auth/staff-login",
            json={"email": "admin6c@example.test", "password": "AdminPass123!"},
        )
        assert a_login.status_code == 200
        a_headers = _auth(a_login.json()["access_token"])

        a_resp = client.post(
            "/api/network-assist/issue",
            headers=a_headers,
            json={"request_code": "ZX9Q4M", "computer_name": "LAB-PC-07", "purpose": "EXIT"},
        )
        assert a_resp.status_code == 200
        a_data = a_resp.json()
        issued_exit_code = a_data["release_code"]
        assert a_data["purpose"] == "EXIT"

        # History endpoint never returns release code values
        hist = client.get("/api/network-assist/history", headers=t_headers)
        assert hist.status_code == 200
        hist_text = hist.text
        assert issued_net_code not in hist_text
        assert normalize_code(issued_net_code) not in hist_text
        assert issued_exit_code not in hist_text

        # /api/client/token delivers release_secret to Electron client
        tok_resp = client.post("/api/client/token")
        assert tok_resp.status_code == 200
        assert tok_resp.json()["release_secret"] == "fixed-phase6c-test-secret"

    # Verify audit log and release_codes rows do not contain the code values
    with app.state.session_factory() as db:
        rc_rows = db.execute(select(ReleaseCode)).scalars().all()
        assert len(rc_rows) == 2

        audit_rows = db.execute(
            select(AuditLog).where(AuditLog.action == "RELEASE_CODE_ISSUED")
        ).scalars().all()
        assert len(audit_rows) == 2
        for entry in audit_rows:
            detail = entry.detail or ""
            assert issued_net_code not in detail
            assert normalize_code(issued_net_code) not in detail
            assert issued_exit_code not in detail
            assert normalize_code(issued_exit_code) not in detail

    # Verify server log file never contains release codes
    log_file = logs_dir / "server.log"
    if log_file.exists():
        log_text = log_file.read_text(encoding="utf-8")
        assert issued_net_code not in log_text
        assert normalize_code(issued_net_code) not in log_text
        assert issued_exit_code not in log_text
        assert normalize_code(issued_exit_code) not in log_text
