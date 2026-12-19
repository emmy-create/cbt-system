"""Phase 5 tests: live monitor, tutor actions, violations, isolation, rate limit, hardening."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.config import Settings
from server.app.exam_engine import ExamSessionManager
from server.app.logging_setup import BACKUP_COUNT, MAX_LOG_BYTES, redact_secrets
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AuditLog,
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


def _make_app(tmp_path: Path, *, dev: bool = True, clock: FakeClock | None = None):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=Path(__file__).resolve().parent.parent,
        data_dir=data_dir,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{data_dir / 'test_p5.db'}",
        web_dir=Path(__file__).resolve().parent.parent / "web",
    )
    manager = ExamSessionManager(heartbeat_timeout=15.0, flush_interval=10.0, clock=clock)
    app = create_app(settings, exam_manager=manager)
    return app, manager


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_two_tutors_and_exam(session_factory):
    with session_factory() as db:
        db.add(
            InstitutionSettings(
                name="TEST CBT",
                primary_colour="#1e3a8a",
                accent_colour="#2563eb",
                setup_complete=True,
                release_secret="test-secret-phase5",
            )
        )
        t1 = User(
            role="TUTOR",
            email="tutor1@example.test",
            full_name="Fake Tutor One",
            department="CS",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        t2 = User(
            role="TUTOR",
            email="tutor2@example.test",
            full_name="Fake Tutor Two",
            department="Math",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        db.add_all([t1, t2])
        db.flush()

        sess = AcademicSession(name="2025/2026")
        db.add(sess)
        db.flush()
        sem = Semester(session_id=sess.id, name="First")
        db.add(sem)
        db.flush()
        db.add_all([
            TutorSemester(tutor_id=t1.id, semester_id=sem.id),
            TutorSemester(tutor_id=t2.id, semester_id=sem.id),
        ])

        course = Course(
            semester_id=sem.id,
            tutor_id=t1.id,
            code="CSC101",
            title="Intro to CS",
            department="CS",
            registration_open=False,
        )
        db.add(course)
        db.flush()

        exam = Exam(
            course_id=course.id,
            title="Midterm CBT",
            type="Mid-term",
            duration_minutes=30,
            total_marks=5.0,
            pass_mark=3.0,
            shuffle_questions=True,
            shuffle_options=True,
            allow_review=True,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()

        for i in range(5):
            db.add(
                Question(
                    exam_id=exam.id,
                    type="MULTIPLE_CHOICE",
                    text=f"Question {i + 1}?",
                    option_a="A1",
                    option_b="B1",
                    option_c="C1",
                    option_d="D1",
                    correct_option="B",
                    marks=1.0,
                )
            )

        s1 = Student(
            matric_number="00/ABC00/001",
            surname="Fakeone",
            other_names="Student",
            department="CS",
            level=100,
        )
        s2 = Student(
            matric_number="00/ABC00/002",
            surname="Faketwo",
            other_names="Student",
            department="CS",
            level=100,
        )
        db.add_all([s1, s2])
        db.flush()
        db.add_all([
            Enrollment(student_id=s1.id, course_id=course.id),
            Enrollment(student_id=s2.id, course_id=course.id),
        ])
        db.commit()
        return {
            "t1_email": t1.email,
            "t2_email": t2.email,
            "exam_id": exam.id,
            "s1_matric": s1.matric_number,
            "s2_matric": s2.matric_number,
        }


def _staff_login(client: TestClient, email: str, password: str = "TutorPass123!") -> str:
    r = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _student_start(client: TestClient, matric: str, exam_id: int, pc: str = "LAB-PC-01"):
    login = client.post(
        "/api/auth/student-login",
        json={"matric_number": matric, "computer_name": pc},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    started = client.post(
        f"/api/student/exams/{exam_id}/start",
        json={"computer_name": pc},
        headers=_auth(token),
    )
    assert started.status_code == 200, started.text
    return token, started.json()


def test_release_login_lets_student_resume_with_saved_answers(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_two_tutors_and_exam(app.state.session_factory)

    with TestClient(app) as client:
        tutor_tok = _staff_login(client, data["t1_email"])
        stu_tok, started = _student_start(client, data["s1_matric"], data["exam_id"], "PC-01")
        attempt_id = started["attempt_id"]

        # Save 2 answers
        for q in started["questions"][:2]:
            r = client.put(
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": q["id"], "selected_option": "B"},
                headers=_auth(stu_tok),
            )
            assert r.status_code == 200

        # Blocked while session is alive
        dup = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"], "computer_name": "PC-02"},
        )
        assert dup.status_code == 409

        # Tutor releases login
        rel = client.post(
            f"/api/tutor/attempts/{attempt_id}/release-login",
            headers=_auth(tutor_tok),
        )
        assert rel.status_code == 200

        # Same student logs in again on another PC and resumes saved answers
        stu_tok2, resumed = _student_start(client, data["s1_matric"], data["exam_id"], "PC-02")
        assert resumed["attempt_id"] == attempt_id
        assert resumed["answered_count"] == 2
        assert stu_tok2 != stu_tok

        # Audit entry written
        with app.state.session_factory() as db:
            audits = list(
                db.execute(select(AuditLog).where(AuditLog.action == "RELEASE_LOGIN")).scalars().all()
            )
            assert len(audits) == 1


def test_extend_time_and_pause_resume(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_two_tutors_and_exam(app.state.session_factory)

    with TestClient(app) as client:
        tutor_tok = _staff_login(client, data["t1_email"])
        stu_tok, started = _student_start(client, data["s1_matric"], data["exam_id"])
        attempt_id = started["attempt_id"]
        assert started["remaining_seconds"] == 1800

        # Extend time by 10 minutes (+600s)
        ext = client.post(
            f"/api/tutor/attempts/{attempt_id}/extend-time",
            json={"minutes": 10},
            headers=_auth(tutor_tok),
        )
        assert ext.status_code == 200
        assert ext.json()["remaining_seconds"] == 2400

        # Pause stops clock even when heartbeats continue arriving
        p = client.post(
            f"/api/tutor/attempts/{attempt_id}/pause",
            headers=_auth(tutor_tok),
        )
        assert p.status_code == 200
        assert p.json()["status"] == "PAUSED"
        paused_rem = p.json()["remaining_seconds"]

        clock.advance(5.0)
        hb1 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth(stu_tok)).json()
        assert hb1["status"] == "PAUSED"
        assert hb1["remaining_seconds"] == paused_rem

        clock.advance(5.0)
        hb2 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth(stu_tok)).json()
        assert hb2["status"] == "PAUSED"
        assert hb2["remaining_seconds"] == paused_rem

        # Resume restarts the clock
        res = client.post(
            f"/api/tutor/attempts/{attempt_id}/resume",
            headers=_auth(tutor_tok),
        )
        assert res.status_code == 200
        assert res.json()["status"] == "IN_PROGRESS"

        clock.advance(5.0)
        hb3 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth(stu_tok)).json()
        assert hb3["status"] == "IN_PROGRESS"
        assert hb3["remaining_seconds"] == paused_rem - 5

        # Monitor snapshot shows updated counts
        mon = client.get(f"/api/tutor/exams/{data['exam_id']}/monitor", headers=_auth(tutor_tok))
        assert mon.status_code == 200
        mon_body = mon.json()
        assert mon_body["summary"]["online"] == 1
        assert mon_body["summary"]["not_started"] == 1

        # Audit entries recorded
        with app.state.session_factory() as db:
            actions = {a.action for a in db.execute(select(AuditLog)).scalars().all()}
            assert {"EXTEND_TIME", "PAUSE_ATTEMPT", "RESUME_ATTEMPT"}.issubset(actions)


def test_third_violation_auto_submits(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_two_tutors_and_exam(app.state.session_factory)

    with TestClient(app) as client:
        tutor_tok = _staff_login(client, data["t1_email"])
        stu_tok, started = _student_start(client, data["s1_matric"], data["exam_id"])
        attempt_id = started["attempt_id"]

        v1 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            json={"kind": "FOCUS_LOST"},
            headers=_auth(stu_tok),
        ).json()
        assert v1["violation_count"] == 1
        assert v1["auto_submitted"] is False

        v2 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            json={"kind": "TAB_SWITCH"},
            headers=_auth(stu_tok),
        ).json()
        assert v2["violation_count"] == 2
        assert v2["auto_submitted"] is False

        v3 = client.post(
            f"/api/student/attempts/{attempt_id}/violations",
            json={"kind": "WINDOW_BLUR"},
            headers=_auth(stu_tok),
        ).json()
        assert v3["violation_count"] == 3
        assert v3["auto_submitted"] is True
        assert v3["status"] == "AUTO_SUBMITTED"

        # Monitor displays 3 violations and submitted status
        mon = client.get(f"/api/tutor/exams/{data['exam_id']}/monitor", headers=_auth(tutor_tok)).json()
        row = next(s for s in mon["students"] if s["matric_number"] == data["s1_matric"])
        assert row["violation_count"] == 3
        assert row["status"] == "SUBMITTED"

        # DB stored 3 timestamped Violation rows
        with app.state.session_factory() as db:
            viols = list(
                db.execute(select(Violation).where(Violation.attempt_id == attempt_id)).scalars().all()
            )
            assert len(viols) == 3
            assert all(v.at is not None for v in viols)


def test_tutor_cannot_monitor_or_modify_another_tutors_exam(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_two_tutors_and_exam(app.state.session_factory)

    with TestClient(app) as client:
        _stu_tok, started = _student_start(client, data["s1_matric"], data["exam_id"])
        attempt_id = started["attempt_id"]

        t2_tok = _staff_login(client, data["t2_email"])
        assert client.get(f"/api/tutor/exams/{data['exam_id']}/monitor", headers=_auth(t2_tok)).status_code == 404
        assert client.post(f"/api/tutor/attempts/{attempt_id}/release-login", headers=_auth(t2_tok)).status_code == 404
        assert client.post(
            f"/api/tutor/attempts/{attempt_id}/extend-time",
            json={"minutes": 5},
            headers=_auth(t2_tok),
        ).status_code == 404
        assert client.post(f"/api/tutor/attempts/{attempt_id}/pause", headers=_auth(t2_tok)).status_code == 404
        assert client.post(f"/api/tutor/attempts/{attempt_id}/resume", headers=_auth(t2_tok)).status_code == 404

        # Tutor 2 monitor exam list must not include Tutor 1's exam
        t2_exams = client.get("/api/tutor/monitor/exams", headers=_auth(t2_tok)).json()["exams"]
        assert all(e["id"] != data["exam_id"] for e in t2_exams)


def test_repeated_failed_matric_attempts_rate_limited(tmp_path: Path):
    app, _ = _make_app(tmp_path)
    _seed_two_tutors_and_exam(app.state.session_factory)

    with TestClient(app) as client:
        statuses = []
        for i in range(12):
            r = client.post(
                "/api/auth/student-login",
                json={"matric_number": f"BAD-{i:03d}"},
            )
            statuses.append(r.status_code)
        assert 429 in statuses
        assert statuses[-1] == 429


def test_hardening_docs_off_in_prod_and_log_rotation(tmp_path: Path):
    app, _ = _make_app(tmp_path, dev=False)
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/tutor/monitor.html").status_code == 200

    assert MAX_LOG_BYTES == 10 * 1024 * 1024
    assert BACKUP_COUNT == 10
    cleaned = redact_secrets("password=SuperSecret123! token=eyJabc.def.ghi")
    assert "SuperSecret123!" not in cleaned
    assert "eyJabc.def.ghi" not in cleaned
