"""Phase 6B tests: violation rules, pre-start/post-submit guards, and timer sync on reconnect."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.config import Settings
from server.app.exam_engine import ExamSessionManager
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    Course,
    Enrollment,
    Exam,
    ExamAttempt,
    InstitutionSettings,
    Question,
    Semester,
    Student,
    TutorSemester,
    User,
    Violation,
)
from server.app.security import hash_password


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def _make_app(tmp_path: Path, *, clock: FakeClock | None = None):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=Path(__file__).resolve().parent.parent,
        data_dir=data_dir,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{data_dir / 'test_p6b.db'}",
        web_dir=Path(__file__).resolve().parent.parent / "web",
    )
    manager = ExamSessionManager(heartbeat_timeout=15.0, flush_interval=10.0, clock=clock)
    app = create_app(settings, exam_manager=manager)
    return app, manager


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_exam_and_student(session_factory):
    with session_factory() as db:
        db.add(
            InstitutionSettings(
                name="TEST CBT",
                primary_colour="#1e2d8f",
                accent_colour="#2563eb",
                setup_complete=True,
                release_secret="test-secret-phase6b",
            )
        )
        tutor = User(
            role="TUTOR",
            email="tutor6b@example.test",
            full_name="Fake Tutor SixB",
            department="CS",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        db.add(tutor)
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
            code="CSC602",
            title="Lockdown Testing",
            department="CS",
        )
        db.add(course)
        db.flush()

        student = Student(
            matric_number="FAKE/2025/602",
            surname="Tester",
            other_names="SixB",
            department="CS",
            level=200,
        )
        db.add(student)
        db.flush()

        db.add(Enrollment(student_id=student.id, course_id=course.id))

        exam = Exam(
            course_id=course.id,
            title="Phase 6B Exam",
            type="Quiz",
            duration_minutes=10,
            total_marks=2.0,
            pass_mark=1.0,
            instructions="Stay inside the exam window.",
            show_count=None,
            shuffle_questions=True,
            shuffle_options=True,
            allow_review=True,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()

        q1 = Question(
            exam_id=exam.id,
            type="MULTIPLE_CHOICE",
            text="What is 3 + 3?",
            option_a="5",
            option_b="6",
            option_c="7",
            option_d="8",
            correct_option="B",
            marks=1.0,
        )
        q2 = Question(
            exam_id=exam.id,
            type="TRUE_FALSE",
            text="Water freezes at 0C.",
            option_a="True",
            option_b="False",
            correct_option="A",
            marks=1.0,
        )
        db.add_all([q1, q2])
        db.commit()
        return {
            "exam_id": exam.id,
            "q1_id": q1.id,
            "matric": student.matric_number,
        }


def test_violations_before_start_are_rejected(tmp_path: Path) -> None:
    app, _manager = _make_app(tmp_path)
    seeded = _seed_exam_and_student(app.state.session_factory)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/student-login",
            json={"matric_number": seeded["matric"], "computer_name": "LAB-PC-6B"},
        )
        assert login.status_code == 200
        headers = _auth(login.json()["access_token"])

        # No attempt has started yet; reporting a violation must fail cleanly.
        resp = client.post(
            "/api/student/attempts/9999/violations",
            headers=headers,
            json={"kind": "FOCUS_LOST"},
        )
        assert resp.status_code == 404

    with app.state.session_factory() as db:
        rows = db.execute(select(Violation)).scalars().all()
        assert rows == []


def test_violations_count_and_third_auto_submits_then_ignores_after(tmp_path: Path) -> None:
    app, _manager = _make_app(tmp_path)
    seeded = _seed_exam_and_student(app.state.session_factory)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/student-login",
            json={"matric_number": seeded["matric"], "computer_name": "LAB-PC-6B"},
        )
        headers = _auth(login.json()["access_token"])

        start = client.post(f"/api/student/exams/{seeded['exam_id']}/start", headers=headers)
        assert start.status_code == 200
        attempt_id = start.json()["attempt_id"]

        # 1st violation: warning only
        v1 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            headers=headers,
            json={"kind": "FOCUS_LOST"},
        )
        assert v1.status_code == 200
        assert v1.json()["violation_count"] == 1
        assert v1.json()["max_violations"] == 3
        assert v1.json()["auto_submitted"] is False
        assert v1.json()["status"] == "IN_PROGRESS"

        # 2nd violation: warning only
        v2 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            headers=headers,
            json={"kind": "VISIBILITY_LOST"},
        )
        assert v2.status_code == 200
        assert v2.json()["violation_count"] == 2
        assert v2.json()["auto_submitted"] is False
        assert v2.json()["status"] == "IN_PROGRESS"

        # 3rd violation: auto-submit
        v3 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            headers=headers,
            json={"kind": "FOCUS_LOST"},
        )
        assert v3.status_code == 200
        assert v3.json()["violation_count"] == 3
        assert v3.json()["auto_submitted"] is True
        assert v3.json()["status"] == "AUTO_SUBMITTED"

        # 4th violation after auto-submit: must NOT increment count or add row
        v4 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            headers=headers,
            json={"kind": "FOCUS_LOST"},
        )
        assert v4.status_code == 200
        assert v4.json()["violation_count"] == 3
        assert v4.json()["auto_submitted"] is True
        assert v4.json()["status"] == "AUTO_SUBMITTED"

    with app.state.session_factory() as db:
        attempt = db.get(ExamAttempt, attempt_id)
        assert attempt is not None
        assert attempt.violation_count == 3
        assert attempt.status == "AUTO_SUBMITTED"
        violation_rows = db.execute(select(Violation)).scalars().all()
        assert len(violation_rows) == 3


def test_violations_ignored_after_manual_submit(tmp_path: Path) -> None:
    app, _manager = _make_app(tmp_path)
    seeded = _seed_exam_and_student(app.state.session_factory)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/student-login",
            json={"matric_number": seeded["matric"], "computer_name": "LAB-PC-6B"},
        )
        headers = _auth(login.json()["access_token"])

        start = client.post(f"/api/student/exams/{seeded['exam_id']}/start", headers=headers)
        attempt_id = start.json()["attempt_id"]

        submit = client.post(f"/api/student/attempts/{attempt_id}/submit", headers=headers)
        assert submit.status_code == 200
        assert submit.json()["status"] == "SUBMITTED"

        v_after = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            headers=headers,
            json={"kind": "FOCUS_LOST"},
        )
        assert v_after.status_code == 200
        assert v_after.json()["violation_count"] == 0
        assert v_after.json()["auto_submitted"] is False
        assert v_after.json()["status"] == "SUBMITTED"

    with app.state.session_factory() as db:
        rows = db.execute(select(Violation)).scalars().all()
        assert rows == []


def test_heartbeat_timer_pauses_on_network_gap_and_resumes_in_sync(tmp_path: Path) -> None:
    clock = FakeClock(start=2000.0)
    app, manager = _make_app(tmp_path, clock=clock)
    seeded = _seed_exam_and_student(app.state.session_factory)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/student-login",
            json={"matric_number": seeded["matric"], "computer_name": "LAB-PC-6B"},
        )
        headers = _auth(login.json()["access_token"])

        start = client.post(f"/api/student/exams/{seeded['exam_id']}/start", headers=headers)
        attempt_id = start.json()["attempt_id"]

        # First heartbeat establishes baseline (600s).
        hb1 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=headers)
        assert hb1.status_code == 200
        rem1 = hb1.json()["remaining_seconds"]
        assert rem1 == 600

        # Normal 5s tick consumes 5s.
        clock.advance(5.0)
        hb2 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=headers)
        assert hb2.status_code == 200
        assert hb2.json()["remaining_seconds"] == 595

        # Simulate network unplugged for 60s; server pauses stale attempts.
        clock.advance(60.0)
        manager.flush_all(app.state.session_factory)

        # Save an answer upon reconnect and send heartbeat: downtime must NOT consume exam time.
        ans = client.put(
            f"/api/student/attempts/{attempt_id}/answers",
            headers=headers,
            json={"question_id": seeded["q1_id"], "selected_option": "B"},
        )
        assert ans.status_code == 200
        assert ans.json()["saved"] is True

        hb3 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=headers)
        assert hb3.status_code == 200
        assert hb3.json()["remaining_seconds"] == 595
        assert hb3.json()["auto_submitted"] is False
