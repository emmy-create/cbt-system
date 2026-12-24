"""Phase 8B tests: offline Ed25519 licensing, gentle enforcement, limits, and audit safety."""

from __future__ import annotations

import base64
from datetime import date, timedelta
from io import BytesIO
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from openpyxl import Workbook
import pytest

from server.app.config import Settings
from server.app.licensing import canonical_payload_bytes, verify_licence_bytes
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


def _make_test_keypair() -> tuple[Ed25519PrivateKey, str]:
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return priv, base64.b64encode(pub_raw).decode("ascii")


def _sign_licence(
    priv: Ed25519PrivateKey,
    *,
    machine_id: str,
    expiry_date: date,
    customer_name: str = "Fake Test College",
    edition: str = "Standard",
    max_tutors: int = 5,
    max_students: int = 10,
    features: list[str] | None = None,
) -> bytes:
    payload = {
        "customer_name": customer_name,
        "edition": edition,
        "machine_id": machine_id,
        "issued_at": date.today().isoformat(),
        "expiry_date": expiry_date.isoformat(),
        "max_tutors": max_tutors,
        "max_students": max_students,
        "features": features if features is not None else ["exam_engine", "collector"],
    }
    sig = priv.sign(canonical_payload_bytes(payload))
    envelope = {
        "payload": payload,
        "signature": base64.b64encode(sig).decode("ascii"),
    }
    return json.dumps(envelope, indent=2).encode("utf-8")


def _build_env(
    tmp_path: Path,
    *,
    dev: bool = False,
    machine_id: str = "CBT-1111-2222-3333-4444",
    public_key_b64: str,
    licence_bytes: bytes | None = None,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    lic_path = data_dir / "licence.lic"
    if licence_bytes is not None:
        lic_path.write_bytes(licence_bytes)

    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=tmp_path,
        data_dir=data_dir,
        logs_dir=tmp_path / "logs",
        web_dir=Path(__file__).resolve().parents[1] / "web",
        database_url=f"sqlite:///{(data_dir / 'test.sqlite3').as_posix()}",
        discovery_enabled=False,
        licence_path_override=lic_path,
    )
    app = create_app(settings=settings)
    app.state.machine_id_override = machine_id
    app.state.licence_public_key_b64 = public_key_b64

    with app.state.session_factory() as db:
        db.add(InstitutionSettings(name="Test School", setup_complete=True, release_secret="test-secret"))
        admin = User(
            role="ADMIN",
            email="admin@test.com",
            full_name="Test Admin",
            department="IT",
            password_hash=hash_password("AdminPass123!"),
            password_prompt_pending=False,
            status="ACTIVE",
        )
        tutor = User(
            role="TUTOR",
            email="tutor@test.com",
            full_name="Test Tutor",
            department="CS",
            password_hash=hash_password("TutorPass123!"),
            password_prompt_pending=False,
            status="ACTIVE",
        )
        db.add_all([admin, tutor])
        db.flush()

        session = AcademicSession(name="2025/2026")
        db.add(session)
        db.flush()
        semester = Semester(session_id=session.id, name="First")
        db.add(semester)
        db.flush()
        db.add(TutorSemester(tutor_id=tutor.id, semester_id=semester.id))

        course = Course(
            semester_id=semester.id,
            tutor_id=tutor.id,
            code="CSC101",
            title="Intro CS",
            department="CS",
            registration_open=True,
        )
        db.add(course)
        db.flush()

        student = Student(
            matric_number="CSC/001",
            surname="Fake",
            other_names="Student",
            department="CS",
            level=100,
        )
        db.add(student)
        db.flush()
        db.add(Enrollment(student_id=student.id, course_id=course.id))

        exam = Exam(
            course_id=course.id,
            title="Mid-Term",
            type="Mid-term",
            duration_minutes=30,
            total_marks=2,
            pass_mark=1,
            instructions="Answer all.",
            shuffle_questions=False,
            shuffle_options=False,
            allow_review=True,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()
        q1 = Question(
            exam_id=exam.id,
            type="MULTIPLE_CHOICE",
            text="What is 1 + 1?",
            option_a="1",
            option_b="2",
            option_c="3",
            option_d="4",
            correct_option="B",
            marks=2,
        )
        db.add(q1)
        db.commit()

        ids = {
            "admin_id": admin.id,
            "tutor_id": tutor.id,
            "semester_id": semester.id,
            "course_id": course.id,
            "student_id": student.id,
            "exam_id": exam.id,
            "question_id": q1.id,
        }

    return app, lic_path, ids


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_students_xlsx(rows: list[tuple[str, str, str, int]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(["Matric Number", "Full Name", "Department", "Level"])
    for r in rows:
        ws.append(list(r))
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_dev_licence_only_works_in_dev_mode(tmp_path: Path):
    _priv, pub_b64 = _make_test_keypair()

    # Production with no licence -> MISSING
    prod_app, _, _ = _build_env(tmp_path / "prod", dev=False, public_key_b64=pub_b64)
    with TestClient(prod_app) as client:
        headers = _login(client, "admin@test.com", "AdminPass123!")
        st = client.get("/api/licence/status", headers=headers).json()
        assert st["status"] == "MISSING"
        assert st["is_dev_licence"] is False
        assert st["allows_writes"] is False

    # Dev mode with no licence -> Valid (Dev)
    dev_app, _, _ = _build_env(tmp_path / "dev", dev=True, public_key_b64=pub_b64)
    with TestClient(dev_app) as client:
        headers = _login(client, "admin@test.com", "AdminPass123!")
        st = client.get("/api/licence/status", headers=headers).json()
        assert st["status"] == "VALID"
        assert st["is_dev_licence"] is True
        assert st["allows_writes"] is True


def test_valid_tampered_wrong_machine_and_expired_licences(tmp_path: Path):
    priv, pub_b64 = _make_test_keypair()
    mid = "CBT-AAAA-BBBB-CCCC-DDDD"
    app, _, _ = _build_env(tmp_path, dev=False, machine_id=mid, public_key_b64=pub_b64)

    valid_lic = _sign_licence(priv, machine_id=mid, expiry_date=date.today() + timedelta(days=90))
    expiring_lic = _sign_licence(priv, machine_id=mid, expiry_date=date.today() + timedelta(days=15))
    expired_lic = _sign_licence(priv, machine_id=mid, expiry_date=date.today() - timedelta(days=1))
    wrong_lic = _sign_licence(
        priv,
        machine_id="CBT-9999-8888-7777-6666",
        expiry_date=date.today() + timedelta(days=90),
    )
    tampered_obj = json.loads(valid_lic.decode("utf-8"))
    tampered_obj["payload"]["max_students"] = 999999
    tampered_lic = json.dumps(tampered_obj).encode("utf-8")

    with TestClient(app) as client:
        headers = _login(client, "admin@test.com", "AdminPass123!")

        # Tampered rejected
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("bad.lic", tampered_lic, "application/json")},
        )
        assert r.status_code == 400
        assert "signature" in r.json()["detail"].lower()

        # Wrong machine rejected
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("wrong.lic", wrong_lic, "application/json")},
        )
        assert r.status_code == 400
        assert "wrong machine" in r.json()["detail"].lower()

        # Expired rejected
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("expired.lic", expired_lic, "application/json")},
        )
        assert r.status_code == 400
        assert "expired" in r.json()["detail"].lower()

        # Wrong extension rejected
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("note.txt", valid_lic, "text/plain")},
        )
        assert r.status_code == 400

        # Valid accepted
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("valid.lic", valid_lic, "application/json")},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "VALID"
        assert data["customer_name"] == "Fake Test College"
        assert data["allows_writes"] is True

        # Replacing an active licence without Owner Access is now blocked (Fix 4)
        r = client.post(
            "/api/licence/upload",
            headers=headers,
            files={"file": ("expiring.lic", expiring_lic, "application/json")},
        )
        assert r.status_code == 403

        # Expiring soon verifies correctly offline with warn_expiring=True
        exp_info = verify_licence_bytes(expiring_lic, machine_id=mid, public_key_b64=pub_b64)
        assert exp_info.status == "EXPIRING_SOON"
        assert exp_info.warn_expiring is True
        assert exp_info.allows_writes is True

    # Audit log records uploads without leaking signature or full payload JSON
    sig_str = json.loads(valid_lic.decode("utf-8"))["signature"]
    with app.state.session_factory() as db:
        entries = db.query(AuditLog).filter(AuditLog.action.like("LICENCE_%")).all()
        assert len(entries) >= 5
        for e in entries:
            assert sig_str not in (e.detail or "")
            assert '"signature"' not in (e.detail or "")


def test_limits_enforced_for_tutors_excel_and_collector(tmp_path: Path):
    priv, pub_b64 = _make_test_keypair()
    mid = "CBT-1111-2222-3333-4444"
    # Already seeded: 1 tutor, 1 student. Cap at 1 tutor, 2 students.
    lic = _sign_licence(
        priv,
        machine_id=mid,
        expiry_date=date.today() + timedelta(days=60),
        max_tutors=1,
        max_students=2,
    )
    app, _, ids = _build_env(tmp_path, dev=False, machine_id=mid, public_key_b64=pub_b64, licence_bytes=lic)

    with TestClient(app) as client:
        admin_h = _login(client, "admin@test.com", "AdminPass123!")
        tutor_h = _login(client, "tutor@test.com", "TutorPass123!")

        # Creating a 2nd tutor blocked by max_tutors=1
        r = client.post(
            "/api/admin/tutors",
            headers=admin_h,
            json={
                "full_name": "Second Tutor",
                "email": "tutor2@test.com",
                "password": "Password123!",
                "department": "Math",
            },
        )
        assert r.status_code == 403
        assert "maximum 1 tutors" in r.json()["detail"].lower()

        # Uploading 2 new students (total would be 3 > max 2) blocked
        xlsx = _make_students_xlsx([
            ("CSC/002", "Alice Fake", "CS", 100),
            ("CSC/003", "Bob Fake", "CS", 100),
        ])
        r = client.post(
            f"/api/tutor/courses/{ids['course_id']}/students/upload-excel",
            headers=tutor_h,
            files={"file": ("students.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r.status_code == 403
        assert "maximum 2 students" in r.json()["detail"].lower()

        # Collector registration for 2nd student succeeds (hits max_students=2)
        r = client.post(
            "/api/collector/register",
            json={
                "course_id": ids["course_id"],
                "matric_number": "CSC/002",
                "surname": "Alice",
                "other_names": "Fake",
                "department": "CS",
                "level": 100,
            },
        )
        assert r.status_code == 201, r.text

        # Collector registration for 3rd student blocked
        r = client.post(
            "/api/collector/register",
            json={
                "course_id": ids["course_id"],
                "matric_number": "CSC/003",
                "surname": "Bob",
                "other_names": "Fake",
                "department": "CS",
                "level": 100,
            },
        )
        assert r.status_code == 403
        assert "maximum 2 students" in r.json()["detail"].lower()


def test_expired_licence_blocks_writes_but_never_interrupts_student_or_results(tmp_path: Path):
    priv, pub_b64 = _make_test_keypair()
    mid = "CBT-5555-6666-7777-8888"
    valid_lic = _sign_licence(priv, machine_id=mid, expiry_date=date.today() + timedelta(days=60))
    expired_lic = _sign_licence(priv, machine_id=mid, expiry_date=date.today() - timedelta(days=2))

    # Start with dev=True so student can log in without Electron client token header,
    # then install an expired licence file on disk mid-exam.
    app, lic_path, ids = _build_env(
        tmp_path,
        dev=True,
        machine_id=mid,
        public_key_b64=pub_b64,
        licence_bytes=valid_lic,
    )

    with TestClient(app) as client:
        # Student starts exam while licence is valid
        s_login = client.post("/api/auth/student-login", json={"matric_number": "CSC/001"})
        assert s_login.status_code == 200, s_login.text
        student_h = {"Authorization": f"Bearer {s_login.json()['access_token']}"}

        started = client.post(f"/api/student/exams/{ids['exam_id']}/start", headers=student_h)
        assert started.status_code == 200, started.text
        attempt_id = started.json()["attempt_id"]

        # Licence expires right in the middle of the student's exam!
        lic_path.write_bytes(expired_lic)

        admin_h = _login(client, "admin@test.com", "AdminPass123!")
        tutor_h = _login(client, "tutor@test.com", "TutorPass123!")

        assert client.get("/api/licence/status", headers=admin_h).json()["status"] == "EXPIRED"

        # Creating new tutor, course, exam, and registering student are all blocked
        assert (
            client.post(
                "/api/admin/tutors",
                headers=admin_h,
                json={"full_name": "New Tutor", "email": "new@test.com", "password": "Password123!"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/tutor/courses",
                headers=tutor_h,
                json={"semester_id": ids["semester_id"], "code": "MTH101", "title": "Math"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/tutor/exams",
                headers=tutor_h,
                json={
                    "course_id": ids["course_id"],
                    "title": "Blocked Exam",
                    "type": "Quiz",
                    "duration_minutes": 15,
                    "total_marks": 10,
                    "pass_mark": 5,
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/collector/register",
                json={
                    "course_id": ids["course_id"],
                    "matric_number": "CSC/999",
                    "surname": "Blocked",
                    "other_names": "Student",
                    "department": "CS",
                    "level": 100,
                },
            ).status_code
            == 403
        )

        # Student mid-exam is NOT interrupted: heartbeat, answer, and submit succeed!
        hb = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=student_h)
        assert hb.status_code == 200, hb.text

        ans = client.put(
            f"/api/student/attempts/{attempt_id}/answers",
            headers=student_h,
            json={"question_id": ids["question_id"], "selected_option": "B"},
        )
        assert ans.status_code == 200, ans.text

        sub = client.post(f"/api/student/attempts/{attempt_id}/submit", headers=student_h)
        assert sub.status_code == 200, sub.text
        assert sub.json()["status"] == "SUBMITTED"
        assert sub.json()["answered_count"] == 1

        s_res = client.get(f"/api/student/attempts/{attempt_id}/result", headers=student_h)
        assert s_res.status_code == 200, s_res.text
        assert s_res.json()["score"] == 2

        # Results remain viewable and exportable while licence is expired
        res_view = client.get(f"/api/tutor/exams/{ids['exam_id']}/results", headers=tutor_h)
        assert res_view.status_code == 200, res_view.text
        assert res_view.json()["summary"]["total_students"] == 1

        res_exp = client.get(f"/api/tutor/exams/{ids['exam_id']}/results/export", headers=tutor_h)
        assert res_exp.status_code == 200, res_exp.text
        assert len(res_exp.content) > 100


def test_verify_licence_bytes_rejects_oversized():
    _priv, pub_b64 = _make_test_keypair()
    info = verify_licence_bytes(b"x" * (65 * 1024), machine_id="CBT-0000-0000-0000-0000", public_key_b64=pub_b64)
    assert info.status == "INVALID"
