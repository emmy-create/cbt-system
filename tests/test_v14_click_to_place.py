"""Tests for v1.4 (part 2): Click-to-Place questions."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from server.app.config import Settings
from server.app.db import CURRENT_SCHEMA_VERSION, init_db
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
    TutorSemester,
    User,
)
from server.app.security import create_access_token, hash_password


VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_app(tmp_path: Path):
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    backups_dir = tmp_path / "backups"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "test.db"
    repo_root = Path(__file__).resolve().parents[1]
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=repo_root,
        data_dir=data_dir,
        logs_dir=logs_dir,
        web_dir=repo_root / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret="test-jwt-secret-v14-click-to-place-at-least-32-bytes",
        discovery_enabled=False,
        backups_dir_override=backups_dir,
    )
    return create_app(settings)


def _seed(session_factory):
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
        acad = AcademicSession(name="2025/2026")
        db.add_all([tutor, acad])
        db.flush()

        sem = Semester(session_id=acad.id, name="First Semester")
        db.add(sem)
        db.flush()

        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem.id))
        course = Course(
            semester_id=sem.id,
            tutor_id=tutor.id,
            code="CSC101",
            title="Intro Computing",
            department="Computer Science",
        )
        db.add(course)
        db.flush()

        exam = Exam(
            course_id=course.id,
            title="CTP Quiz",
            type="Quiz",
            duration_minutes=20,
            total_marks=10,
            pass_mark=5,
            shuffle_questions=False,
            shuffle_options=True,
            allow_review=True,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()

        students = []
        for idx in range(1, 7):
            s = Student(
                matric_number=f"FAKE/2025/00{idx}",
                surname="Student",
                other_names=f"Test {idx}",
                department="Computer Science",
                level=100,
            )
            db.add(s)
            db.flush()
            db.add(Enrollment(student_id=s.id, course_id=course.id))
            students.append(s)

        db.commit()
        return {
            "tutor_id": tutor.id,
            "course_id": course.id,
            "exam_id": exam.id,
            "matrics": [s.matric_number for s in students],
        }


def _tutor_headers(app, tutor_id: int) -> dict[str, str]:
    tok = create_access_token(
        user_id=tutor_id,
        role="TUTOR",
        secret=app.state.jwt_secret,
    )
    return {"Authorization": f"Bearer {tok}"}


def _student_login(client: TestClient, matric: str) -> dict[str, str]:
    res = client.post("/api/auth/student-login", json={"matric_number": matric})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_schema_v6_columns_exist(tmp_path: Path):
    assert CURRENT_SCHEMA_VERSION == 6
    app = _make_app(tmp_path)
    with TestClient(app):
        db_file = tmp_path / "data" / "test.db"
        conn = sqlite3.connect(str(db_file))
        try:
            q_cols = {r[1] for r in conn.execute("PRAGMA table_info(questions)").fetchall()}
            a_cols = {r[1] for r in conn.execute("PRAGMA table_info(answers)").fetchall()}
            assert "config_json" in q_cols
            assert "answer_json" in a_cols
        finally:
            conn.close()


def test_tutor_crud_validation_and_code_whitespace_preservation(tmp_path: Path):
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        env = _seed(app.state.session_factory)
        hdrs = _tutor_headers(app, env["tutor_id"])
        exam_id = env["exam_id"]

        # Reject fewer than 2 boxes
        bad = client.post(
            f"/api/tutor/exams/{exam_id}/questions",
            headers=hdrs,
            json={
                "type": "CLICK_TO_PLACE",
                "text": "Order one box",
                "mode": "WORDS",
                "items": ["only"],
                "marks": 2,
            },
        )
        assert bad.status_code == 400

        # Reject bad mode
        bad_mode = client.post(
            f"/api/tutor/exams/{exam_id}/questions",
            headers=hdrs,
            json={
                "type": "CLICK_TO_PLACE",
                "text": "Bad mode",
                "mode": "SENTENCES",
                "items": ["a", "b"],
                "marks": 2,
            },
        )
        assert bad_mode.status_code == 400

        # Create CODE_LINES preserving indentation & trailing spaces
        code_lines = [
            "for i in range(3):",
            "    print(i)",
            "        # nested  ",
        ]
        res = client.post(
            f"/api/tutor/exams/{exam_id}/questions",
            headers=hdrs,
            json={
                "type": "CLICK_TO_PLACE",
                "text": "Arrange the loop",
                "mode": "CODE_LINES",
                "items": code_lines,
                "distractors": ["    break"],
                "marks": 5,
            },
        )
        assert res.status_code == 201, res.text
        created = res.json()
        assert created["type"] == "CLICK_TO_PLACE"
        assert created["mode"] == "CODE_LINES"
        assert [x["text"] for x in created["items"]] == code_lines
        assert [x["text"] for x in created["distractors"]] == ["    break"]

        # Question image allowed, option A image rejected
        img_ok = client.post(
            f"/api/tutor/questions/{created['id']}/images/question",
            headers=hdrs,
            files={"file": ("diagram.png", VALID_PNG, "image/png")},
        )
        assert img_ok.status_code == 200, img_ok.text
        assert img_ok.json()["image_url"] is not None

        img_bad = client.post(
            f"/api/tutor/questions/{created['id']}/images/a",
            headers=hdrs,
            files={"file": ("opt.png", VALID_PNG, "image/png")},
        )
        assert img_bad.status_code == 400

        # Update question keeps image and changes boxes
        upd = client.put(
            f"/api/tutor/questions/{created['id']}",
            headers=hdrs,
            json={
                "type": "CLICK_TO_PLACE",
                "text": "Arrange the loop (updated)",
                "mode": "CODE_LINES",
                "items": ["def f():", "    return 1"],
                "distractors": ["return 2"],
                "marks": 5,
            },
        )
        assert upd.status_code == 200, upd.text
        assert [x["text"] for x in upd.json()["items"]] == ["def f():", "    return 1"]
        assert upd.json()["image_url"] is not None


def test_student_payload_never_leaks_order_and_marks_all_cases(tmp_path: Path):
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        env = _seed(app.state.session_factory)
        hdrs = _tutor_headers(app, env["tutor_id"])
        exam_id = env["exam_id"]

        # Q1: WORDS with identical repeated word "the" and a distractor whose text ALSO equals "the"
        r1 = client.post(
            f"/api/tutor/exams/{exam_id}/questions",
            headers=hdrs,
            json={
                "type": "CLICK_TO_PLACE",
                "text": "Form the sentence",
                "mode": "WORDS",
                "items": ["the", "cat", "saw", "the", "dog"],
                "distractors": ["the", "bird"],
                "marks": 6,
            },
        )
        assert r1.status_code == 201, r1.text
        q1 = r1.json()
        q1_items = q1["items"]
        q1_distractors = q1["distractors"]

        # Q2: regular MCQ to ensure existing question types still coexist
        r2 = client.post(
            f"/api/tutor/exams/{exam_id}/questions",
            headers=hdrs,
            json={
                "type": "MULTIPLE_CHOICE",
                "text": "What is 1 + 1?",
                "option_a": "1",
                "option_b": "2",
                "correct_option": "B",
                "marks": 4,
            },
        )
        assert r2.status_code == 201, r2.text
        q2 = r2.json()

        # Verify student payload never leaks correct order, items, distractors, or config_json
        s1_hdrs = _student_login(client, env["matrics"][0])
        start1 = client.post(f"/api/student/exams/{exam_id}/start", headers=s1_hdrs)
        assert start1.status_code == 200, start1.text
        attempt1 = start1.json()
        sq1 = next(q for q in attempt1["questions"] if q["id"] == q1["id"])
        assert "items" not in sq1
        assert "distractors" not in sq1
        assert "config_json" not in sq1
        assert "correct_option" not in sq1
        assert sq1["slot_count"] == 5
        assert len(sq1["pool"]) == 7  # 5 items + 2 distractors
        assert all(set(b.keys()) == {"id", "text"} for b in sq1["pool"])

        # Refresh / resume preserves the exact same shuffled pool order
        resumed = client.get(f"/api/student/attempts/{attempt1['attempt_id']}", headers=s1_hdrs)
        assert resumed.status_code == 200
        sq1_resumed = next(q for q in resumed.json()["questions"] if q["id"] == q1["id"])
        assert sq1_resumed["pool"] == sq1["pool"]

        # Case 1 (s1): Exact order with the two identical "the" boxes swapped -> FULL MARKS (6 + 4 = 10)
        swapped_ids = [
            q1_items[3]["id"],  # second "the"
            q1_items[1]["id"],  # "cat"
            q1_items[2]["id"],  # "saw"
            q1_items[0]["id"],  # first "the"
            q1_items[4]["id"],  # "dog"
        ]
        sv1 = client.put(
            f"/api/student/attempts/{attempt1['attempt_id']}/answers",
            headers=s1_hdrs,
            json={"question_id": q1["id"], "placed_ids": swapped_ids},
        )
        assert sv1.status_code == 200
        assert sv1.json()["placed_ids"] == swapped_ids
        # Survives refresh
        after_save = client.get(f"/api/student/attempts/{attempt1['attempt_id']}", headers=s1_hdrs)
        assert after_save.json()["answers"][str(q1["id"])] == swapped_ids
        # Also answer MCQ correctly
        client.put(
            f"/api/student/attempts/{attempt1['attempt_id']}/answers",
            headers=s1_hdrs,
            json={"question_id": q2["id"], "selected_option": "B"},
        )
        # Reject invalid / duplicate / too many boxes
        dup_res = client.put(
            f"/api/student/attempts/{attempt1['attempt_id']}/answers",
            headers=s1_hdrs,
            json={"question_id": q1["id"], "placed_ids": [q1_items[0]["id"], q1_items[0]["id"]]},
        )
        assert dup_res.status_code == 400
        bad_id = client.put(
            f"/api/student/attempts/{attempt1['attempt_id']}/answers",
            headers=s1_hdrs,
            json={"question_id": q1["id"], "placed_ids": ["nonexistent"]},
        )
        assert bad_id.status_code == 400

        client.post(f"/api/student/attempts/{attempt1['attempt_id']}/submit", headers=s1_hdrs)
        res1 = client.get(f"/api/student/attempts/{attempt1['attempt_id']}/result", headers=s1_hdrs).json()
        assert res1["score"] == 10.0
        assert res1["correct_count"] == 2
        assert res1["passed"] is True

        # Case 2 (s2): Uses distractor "the" instead of correct "the" -> ZERO on Q1
        s2_hdrs = _student_login(client, env["matrics"][1])
        a2 = client.post(f"/api/student/exams/{exam_id}/start", headers=s2_hdrs).json()
        wrong_box_ids = [
            q1_distractors[0]["id"],  # distractor "the"
            q1_items[1]["id"],
            q1_items[2]["id"],
            q1_items[3]["id"],
            q1_items[4]["id"],
        ]
        client.put(
            f"/api/student/attempts/{a2['attempt_id']}/answers",
            headers=s2_hdrs,
            json={"question_id": q1["id"], "placed_ids": wrong_box_ids},
        )
        client.post(f"/api/student/attempts/{a2['attempt_id']}/submit", headers=s2_hdrs)
        res2 = client.get(f"/api/student/attempts/{a2['attempt_id']}/result", headers=s2_hdrs).json()
        assert res2["score"] == 0.0
        assert res2["correct_count"] == 0

        # Case 3 (s3): Wrong order -> ZERO on Q1
        s3_hdrs = _student_login(client, env["matrics"][2])
        a3 = client.post(f"/api/student/exams/{exam_id}/start", headers=s3_hdrs).json()
        client.put(
            f"/api/student/attempts/{a3['attempt_id']}/answers",
            headers=s3_hdrs,
            json={"question_id": q1["id"], "placed_ids": [x["id"] for x in reversed(q1_items)]},
        )
        client.post(f"/api/student/attempts/{a3['attempt_id']}/submit", headers=s3_hdrs)
        res3 = client.get(f"/api/student/attempts/{a3['attempt_id']}/result", headers=s3_hdrs).json()
        assert res3["score"] == 0.0

        # Case 4 (s4): Place then Clear -> unanswered, score 0
        s4_hdrs = _student_login(client, env["matrics"][3])
        a4 = client.post(f"/api/student/exams/{exam_id}/start", headers=s4_hdrs).json()
        client.put(
            f"/api/student/attempts/{a4['attempt_id']}/answers",
            headers=s4_hdrs,
            json={"question_id": q1["id"], "placed_ids": [q1_items[0]["id"]]},
        )
        clr = client.put(
            f"/api/student/attempts/{a4['attempt_id']}/answers",
            headers=s4_hdrs,
            json={"question_id": q1["id"], "placed_ids": []},
        )
        assert clr.status_code == 200
        assert clr.json()["answered_count"] == 0
        client.post(f"/api/student/attempts/{a4['attempt_id']}/submit", headers=s4_hdrs)
        res4 = client.get(f"/api/student/attempts/{a4['attempt_id']}/result", headers=s4_hdrs).json()
        assert res4["answered_count"] == 0
        assert res4["unanswered_count"] == 2
        assert res4["score"] == 0.0

        # Results endpoint & Excel export work cleanly
        t_res = client.get(f"/api/tutor/exams/{exam_id}/results", headers=hdrs)
        assert t_res.status_code == 200, t_res.text
        rows = t_res.json()["items"]
        by_matric = {r["matric_number"]: r for r in rows}
        assert by_matric[env["matrics"][0]]["score"] == 10.0
        assert by_matric[env["matrics"][1]]["score"] == 0.0
        assert by_matric[env["matrics"][4]]["result"] == "ABSENT"

        exp = client.get(f"/api/tutor/exams/{exam_id}/results/export", headers=hdrs)
        assert exp.status_code == 200
        wb = load_workbook(BytesIO(exp.content))
        assert "Results" in wb.sheetnames
        assert "Summary" in wb.sheetnames
        ws = wb["Results"]
        assert ws.cell(row=2, column=5).value == 10.0  # Top score first
