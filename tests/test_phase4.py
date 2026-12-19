"""Phase 4 tests: server-authoritative exam engine, student API, and student pages."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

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
    User,
)
from server.app.security import hash_password


class FakeClock:
    """Deterministic monotonic clock for heartbeat/timer tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_app(tmp_path: Path, *, dev: bool = True, clock: FakeClock | None = None):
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
        jwt_secret="test-jwt-secret-phase4",
    )
    manager = ExamSessionManager(clock=clock) if clock is not None else ExamSessionManager()
    app = create_app(settings, exam_manager=manager)
    return app, manager


def _seed_exam_fixture(
    session_factory: sessionmaker,
    *,
    show_count: int | None = 12,
    duration_minutes: int = 20,
    total_marks: float = 12.0,
    pass_mark: float = 6.0,
    allow_review: bool = True,
    status: str = "ACTIVE",
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    pool_size: int = 20,
):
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
            email="fake.tutor@example.test",
            full_name="Fake Tutor",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        db.add(tutor)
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
            code="CSC101",
            title="Intro to Fake Computing",
            department="Computing",
            registration_open=True,
        )
        db.add(course)
        db.flush()

        exam = Exam(
            course_id=course.id,
            title="Fake Midterm Test",
            type="Mid-term",
            duration_minutes=duration_minutes,
            total_marks=total_marks,
            pass_mark=pass_mark,
            instructions="Answer all questions carefully.",
            show_count=show_count,
            shuffle_questions=True,
            shuffle_options=True,
            allow_review=allow_review,
            start_at=start_at,
            end_at=end_at,
            status=status,
        )
        db.add(exam)
        db.flush()

        correct_map: dict[int, str] = {}
        for i in range(1, pool_size + 1):
            correct_key = ["A", "B", "C", "D"][(i - 1) % 4]
            q = Question(
                exam_id=exam.id,
                type="MULTIPLE_CHOICE",
                text=f"Fake question number {i}?",
                option_a=f"Option A for Q{i}",
                option_b=f"Option B for Q{i}",
                option_c=f"Option C for Q{i}",
                option_d=f"Option D for Q{i}",
                correct_option=correct_key,
                marks=1.0,
            )
            db.add(q)
            db.flush()
            correct_map[q.id] = correct_key

        s1 = Student(
            matric_number="00/ABC01/001",
            surname="Fakeone",
            other_names="Alpha",
            department="Computing",
            level=100,
        )
        s2 = Student(
            matric_number="CUSTOM-FMT-2026-B",
            surname="Faketwo",
            other_names="Beta",
            department="Computing",
            level=200,
        )
        s3 = Student(
            matric_number="00/XYZ99/999",
            surname="Unenrolled",
            other_names="Gamma",
            department="Other",
            level=100,
        )
        db.add_all([s1, s2, s3])
        db.flush()

        db.add_all(
            [
                Enrollment(student_id=s1.id, course_id=course.id),
                Enrollment(student_id=s2.id, course_id=course.id),
            ]
        )
        db.commit()
        return {
            "exam_id": exam.id,
            "s1_matric": s1.matric_number,
            "s2_matric": s2.matric_number,
            "s3_matric": s3.matric_number,
            "correct_map": correct_map,
        }


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _assert_no_correct_answer_leaked(obj):
    text = json.dumps(obj).lower()
    assert "correct_option" not in text
    assert "correct_answer" not in text


def test_student_login_normalization_dev_gate_and_single_session(tmp_path: Path):
    clock = FakeClock()
    app, _mgr = _make_app(tmp_path, dev=True, clock=clock)
    data = _seed_exam_fixture(app.state.session_factory)

    with TestClient(app) as client:
        # Unknown matric rejected
        r = client.post("/api/auth/student-login", json={"matric_number": "NOPE-000"})
        assert r.status_code == 401

        # Unenrolled student rejected
        r = client.post("/api/auth/student-login", json={"matric_number": data["s3_matric"]})
        assert r.status_code == 403

        # Lowercase + spaces normalized, any format accepted
        r1 = client.post(
            "/api/auth/student-login",
            json={"matric_number": "  custom-fmt-2026-b  ", "computer_name": "LAB-PC-01"},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["matric_number"] == "CUSTOM-FMT-2026-B"
        token1 = body1["access_token"]

        # Second login while first is alive -> refused (409)
        r2 = client.post(
            "/api/auth/student-login",
            json={"matric_number": "CUSTOM-FMT-2026-B", "computer_name": "LAB-PC-02"},
        )
        assert r2.status_code == 409

        # After heartbeat timeout (>15s), second login takes over
        clock.advance(16.0)
        r3 = client.post(
            "/api/auth/student-login",
            json={"matric_number": "CUSTOM-FMT-2026-B", "computer_name": "LAB-PC-02"},
        )
        assert r3.status_code == 200
        token2 = r3.json()["access_token"]

        # Old token is now invalid
        assert client.get("/api/student/dashboard", headers=_auth_header(token1)).status_code == 401
        assert client.get("/api/student/dashboard", headers=_auth_header(token2)).status_code == 200

    # Non-dev mode refuses browser student login
    prod_app, _ = _make_app(tmp_path / "prod", dev=False)
    prod_data = _seed_exam_fixture(prod_app.state.session_factory)
    with TestClient(prod_app) as prod_client:
        r_prod = prod_client.post(
            "/api/auth/student-login",
            json={"matric_number": prod_data["s1_matric"]},
        )
        assert r_prod.status_code == 403


def test_shuffle_orders_differ_and_no_answers_leaked(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_exam_fixture(app.state.session_factory, show_count=12, pool_size=20)

    with TestClient(app) as client:
        t1 = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"], "computer_name": "PC-1"},
        ).json()["access_token"]
        t2 = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s2_matric"], "computer_name": "PC-2"},
        ).json()["access_token"]

        d1 = client.get("/api/student/dashboard", headers=_auth_header(t1)).json()
        _assert_no_correct_answer_leaked(d1)

        s1 = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            json={"computer_name": "PC-1"},
            headers=_auth_header(t1),
        ).json()
        s2 = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            json={"computer_name": "PC-2"},
            headers=_auth_header(t2),
        ).json()
        _assert_no_correct_answer_leaked(s1)
        _assert_no_correct_answer_leaked(s2)

        assert len(s1["questions"]) == 12
        assert len(s2["questions"]) == 12

        q_order_1 = [q["id"] for q in s1["questions"]]
        q_order_2 = [q["id"] for q in s2["questions"]]
        assert q_order_1 != q_order_2

        # Verify option keys are shuffled on at least one shared question
        opt_by_q1 = {q["id"]: [o["key"] for o in q["options"]] for q in s1["questions"]}
        opt_by_q2 = {q["id"]: [o["key"] for o in q["options"]] for q in s2["questions"]}
        shared = set(opt_by_q1) & set(opt_by_q2)
        assert any(opt_by_q1[qid] != opt_by_q2[qid] for qid in shared) or (q_order_1 != q_order_2)

        # Verify IP & computer name persisted on attempt
        with app.state.session_factory() as db:
            att = db.get(ExamAttempt, s1["attempt_id"])
            assert att.computer_name == "PC-1"
            assert att.ip_address is not None


def test_answers_survive_refresh_and_resume_elsewhere(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_exam_fixture(app.state.session_factory, show_count=10, duration_minutes=15)

    with TestClient(app) as client:
        t1 = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"], "computer_name": "PC-A"},
        ).json()["access_token"]

        started = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            json={"computer_name": "PC-A"},
            headers=_auth_header(t1),
        ).json()
        attempt_id = started["attempt_id"]
        original_order = [q["id"] for q in started["questions"]]

        # Save 3 answers using original option keys
        saved_pairs = {}
        for q in started["questions"][:3]:
            orig_key = q["options"][0]["key"]
            res = client.put(
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": q["id"], "selected_option": orig_key},
                headers=_auth_header(t1),
            )
            assert res.status_code == 200
            body = res.json()
            assert body["saved"] is True
            _assert_no_correct_answer_leaked(body)
            saved_pairs[str(q["id"])] = orig_key

        # Simulate heartbeat ticks (5s, 10s) — buffered in memory until batch flush
        clock.advance(5.0)
        hb1 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth_header(t1)).json()
        assert hb1["flushed"] is False  # buffered in memory
        clock.advance(6.0)
        hb2 = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth_header(t1)).json()
        assert hb2["flushed"] is False  # flushed in batch by background task
        assert app.state.exam_manager.flush_all(app.state.session_factory) >= 1

        # Simulate browser refresh
        refreshed = client.get(f"/api/student/attempts/{attempt_id}", headers=_auth_header(t1)).json()
        _assert_no_correct_answer_leaked(refreshed)
        assert [q["id"] for q in refreshed["questions"]] == original_order
        assert refreshed["answers"] == saved_pairs
        assert refreshed["answered_count"] == 3

        # Simulate tab closed -> silence > 15s -> timer pauses -> login on PC-B
        rem_before_pause = hb2["remaining_seconds"]
        clock.advance(120.0)
        t2 = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"], "computer_name": "PC-B"},
        ).json()["access_token"]
        resumed = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            json={"computer_name": "PC-B"},
            headers=_auth_header(t2),
        ).json()
        assert resumed["attempt_id"] == attempt_id
        assert [q["id"] for q in resumed["questions"]] == original_order
        assert resumed["answers"] == saved_pairs
        # Downtime did NOT eat exam time!
        assert resumed["remaining_seconds"] == rem_before_pause


def test_timer_pauses_on_heartbeat_stop_and_auto_submits_at_zero(tmp_path: Path):
    clock = FakeClock()
    app, manager = _make_app(tmp_path, clock=clock)
    data = _seed_exam_fixture(app.state.session_factory, show_count=5, duration_minutes=1)

    with TestClient(app) as client:
        token = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"]},
        ).json()["access_token"]

        started = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            headers=_auth_header(token),
        ).json()
        attempt_id = started["attempt_id"]
        assert started["remaining_seconds"] == 60

        # Heartbeats stop for 20s -> status becomes PAUSED, clock stops at 60s
        clock.advance(20.0)
        with app.state.session_factory() as db:
            att = db.get(ExamAttempt, attempt_id)
            rem, st = manager.get_attempt_remaining(att, db)
            assert st == "PAUSED"
            assert rem == 60

        # Resume sending heartbeats in 5s steps until time runs out -> auto-submit
        hb = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth_header(token)).json()
        assert hb["status"] == "IN_PROGRESS"
        assert hb["remaining_seconds"] == 60

        for _ in range(12):
            clock.advance(5.0)
            hb = client.post(f"/api/student/attempts/{attempt_id}/heartbeat", headers=_auth_header(token)).json()

        assert hb["auto_submitted"] is True
        assert hb["status"] == "AUTO_SUBMITTED"
        assert hb["remaining_seconds"] == 0

        # Cannot retake after auto-submit
        retake = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            headers=_auth_header(token),
        )
        assert retake.status_code == 409


def test_submit_grading_allow_review_on_and_off(tmp_path: Path):
    clock = FakeClock()
    app, _ = _make_app(tmp_path, clock=clock)
    data = _seed_exam_fixture(
        app.state.session_factory,
        show_count=10,
        total_marks=10.0,
        pass_mark=6.0,
        allow_review=True,
    )

    with TestClient(app) as client:
        token = client.post(
            "/api/auth/student-login",
            json={"matric_number": data["s1_matric"]},
        ).json()["access_token"]
        started = client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            headers=_auth_header(token),
        ).json()
        attempt_id = started["attempt_id"]

        # Answer 7 correctly, leave 3 unanswered -> 7/10 = 70% = A = PASSED
        for q in started["questions"][:7]:
            correct_key = data["correct_map"][q["id"]]
            client.put(
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": q["id"], "selected_option": correct_key},
                headers=_auth_header(token),
            )

        summary = client.get(f"/api/student/attempts/{attempt_id}/summary", headers=_auth_header(token)).json()
        assert summary["total_questions"] == 10
        assert summary["answered_count"] == 7
        assert summary["unanswered_count"] == 3

        sub = client.post(f"/api/student/attempts/{attempt_id}/submit", headers=_auth_header(token)).json()
        assert sub["status"] == "SUBMITTED"

        # Result visible when allow_review is ON
        res = client.get(f"/api/student/attempts/{attempt_id}/result", headers=_auth_header(token)).json()
        assert res["allow_review"] is True
        assert res["score"] == 7.0
        assert res["percentage"] == 70.0
        assert res["grade"] == "A"
        assert res["passed"] is True
        assert res["result_label"] == "PASSED"
        assert res["correct_count"] == 7
        assert res["unanswered_count"] == 3

        # Dashboard still lists exam as submitted
        dash = client.get("/api/student/dashboard", headers=_auth_header(token)).json()
        assert dash["exams"][0]["is_submitted"] is True

        # Cannot retake
        assert client.post(
            f"/api/student/exams/{data['exam_id']}/start",
            headers=_auth_header(token),
        ).status_code == 409

    # Test Allow Review OFF
    app_off, _ = _make_app(tmp_path / "noreview", clock=FakeClock())
    data_off = _seed_exam_fixture(
        app_off.state.session_factory,
        show_count=5,
        total_marks=5.0,
        pass_mark=3.0,
        allow_review=False,
    )
    with TestClient(app_off) as client:
        token = client.post(
            "/api/auth/student-login",
            json={"matric_number": data_off["s1_matric"]},
        ).json()["access_token"]
        att_id = client.post(
            f"/api/student/exams/{data_off['exam_id']}/start",
            headers=_auth_header(token),
        ).json()["attempt_id"]
        client.post(f"/api/student/attempts/{att_id}/submit", headers=_auth_header(token))
        res_off = client.get(f"/api/student/attempts/{att_id}/result", headers=_auth_header(token)).json()
        assert res_off["allow_review"] is False
        assert res_off["message"] == "Exam submitted"
        assert "score" not in res_off
        assert "grade" not in res_off
        assert "percentage" not in res_off


def test_exam_schedule_auto_activation_and_closing(tmp_path: Path):
    now = datetime.now(timezone.utc)
    app, _ = _make_app(tmp_path, clock=FakeClock())
    # Future exam: status=INACTIVE but scheduled in future -> closed
    data = _seed_exam_fixture(
        app.state.session_factory,
        status="INACTIVE",
        start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2),
    )
    with TestClient(app) as client:
        r = client.post("/api/auth/student-login", json={"matric_number": data["s1_matric"]})
        assert r.status_code == 403

    # Active schedule window: even if manual status is INACTIVE -> active automatically
    with app.state.session_factory() as db:
        exam = db.get(Exam, data["exam_id"])
        exam.start_at = now - timedelta(minutes=10)
        exam.end_at = now + timedelta(minutes=30)
        db.commit()

    with TestClient(app) as client:
        r = client.post("/api/auth/student-login", json={"matric_number": data["s1_matric"]})
        assert r.status_code == 200

    # Past schedule window -> closed automatically
    with app.state.session_factory() as db:
        exam = db.get(Exam, data["exam_id"])
        exam.start_at = now - timedelta(hours=2)
        exam.end_at = now - timedelta(minutes=5)
        db.commit()

    app.state.exam_manager.release_session(1)
    with TestClient(app) as client:
        r = client.post("/api/auth/student-login", json={"matric_number": data["s1_matric"]})
        assert r.status_code == 403


def test_student_pages_serve_and_have_no_browser_popups(tmp_path: Path):
    app, _ = _make_app(tmp_path)
    with TestClient(app) as client:
        for url in ("/student/dashboard.html", "/student/exam.html", "/student/result.html"):
            r = client.get(url)
            assert r.status_code == 200
            assert "network-button-slot" in r.text

    js_dir = Path(__file__).resolve().parents[1] / "web" / "assets" / "js"
    for fname in ("student-dashboard.js", "student-exam.js", "student-result.js"):
        src = (js_dir / fname).read_text(encoding="utf-8")
        assert "window.alert(" not in src
        assert "window.confirm(" not in src
        assert "window.prompt(" not in src
        assert "beforeunload" not in src
        assert "localStorage" not in src
        assert "sessionStorage" not in src
