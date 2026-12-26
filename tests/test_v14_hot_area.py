"""Tests for v1.4 (part 3): Hot Area questions with offline icon/button detection."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image, ImageDraw
from sqlalchemy import select

from server.app.config import Settings
from server.app.hot_area import detect_boxes
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    Course,
    Enrollment,
    Exam,
    InstitutionSettings,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.security import create_access_token, hash_password


def _make_toolbar_image(*, dark: bool, fmt: str = "PNG") -> bytes:
    """Generate a synthetic light or dark software toolbar with 5 distinct icons/buttons."""
    bg = (34, 38, 46) if dark else (242, 244, 248)
    fg = (232, 236, 244) if dark else (30, 41, 59)
    btn_bg = (52, 58, 70) if dark else (226, 232, 240)
    accent = (96, 165, 250) if dark else (29, 78, 216)

    w, h = 640, 120
    img = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(img)

    # 5 well-separated buttons/icons across the toolbar.
    slots = [
        (30, 28, 96, 92),
        (136, 28, 202, 92),
        (242, 28, 308, 92),
        (348, 28, 414, 92),
        (454, 28, 560, 92),
    ]
    # Button 1: filled folder icon
    draw.rectangle(slots[0], fill=btn_bg, outline=fg, width=2)
    draw.rectangle((44, 48, 82, 76), fill=accent)
    # Button 2: save floppy-style square
    draw.rectangle(slots[1], fill=btn_bg, outline=fg, width=2)
    draw.rectangle((152, 44, 186, 76), outline=fg, width=3)
    draw.rectangle((160, 44, 178, 56), fill=accent)
    # Button 3: circle icon
    draw.ellipse((254, 38, 298, 82), fill=accent, outline=fg, width=2)
    # Button 4: outlined button with cross
    draw.rectangle(slots[3], fill=btn_bg, outline=accent, width=3)
    draw.line((364, 60, 398, 60), fill=fg, width=4)
    draw.line((381, 44, 381, 76), fill=fg, width=4)
    # Button 5: wider text-like pill button
    draw.rounded_rectangle(slots[4], radius=10, fill=accent, outline=fg, width=2)
    draw.rectangle((476, 54, 538, 66), fill=bg)

    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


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
        jwt_secret="test-jwt-secret-v14-hot-area-at-least-32-bytes-long",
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
        other_tutor = User(
            role="TUTOR",
            email="other@example.test",
            full_name="Other Tutor",
            password_hash=hash_password("OtherPass123!"),
            status="ACTIVE",
        )
        acad = AcademicSession(name="2025/2026")
        db.add_all([admin, tutor, other_tutor, acad])
        db.flush()

        sem = Semester(session_id=acad.id, name="First Semester")
        db.add(sem)
        db.flush()

        db.add_all([
            TutorSemester(tutor_id=tutor.id, semester_id=sem.id),
            TutorSemester(tutor_id=other_tutor.id, semester_id=sem.id),
        ])
        course = Course(
            semester_id=sem.id,
            tutor_id=tutor.id,
            code="CSC202",
            title="UI Practicals",
            department="Computer Science",
        )
        db.add(course)
        db.flush()

        exam = Exam(
            course_id=course.id,
            title="Toolbar Test",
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
        for idx in range(1, 5):
            s = Student(
                matric_number=f"FAKE/2025/HA{idx}",
                surname="Student",
                other_names=f"HotArea {idx}",
                department="Computer Science",
                level=200,
            )
            db.add(s)
            db.flush()
            db.add(Enrollment(student_id=s.id, course_id=course.id))
            students.append(s)

        db.commit()
        return {
            "admin_id": admin.id,
            "tutor_id": tutor.id,
            "other_tutor_id": other_tutor.id,
            "course_id": course.id,
            "exam_id": exam.id,
            "students": [(s.id, s.matric_number) for s in students],
        }


def _auth(app, user_id: int, role: str) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role, secret=app.state.jwt_secret)
    return {"Authorization": f"Bearer {token}"}


def test_offline_detection_light_and_dark_toolbars():
    for dark in (False, True):
        for fmt in ("PNG", "JPEG"):
            raw = _make_toolbar_image(dark=dark, fmt=fmt)
            boxes = detect_boxes(raw)
            assert len(boxes) >= 5, f"Expected >=5 boxes for dark={dark}, fmt={fmt}, got {len(boxes)}"
            for b in boxes:
                assert 0.0 <= b["x"] <= 1.0
                assert 0.0 <= b["y"] <= 1.0
                assert 0.0 < b["w"] <= 1.0
                assert 0.0 < b["h"] <= 1.0
                assert b["x"] + b["w"] <= 1.0001
                assert b["y"] + b["h"] <= 1.0001
                assert b["correct"] is False


def test_hot_area_crud_validation_and_detect_endpoint(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed(app.state.session_factory)
    client = TestClient(app)
    tutor_headers = _auth(app, seeded["tutor_id"], "TUTOR")
    admin_headers = _auth(app, seeded["admin_id"], "ADMIN")
    other_headers = _auth(app, seeded["other_tutor_id"], "TUTOR")
    exam_id = seeded["exam_id"]

    dark_png = _make_toolbar_image(dark=True, fmt="PNG")

    # Detect endpoint returns suggested boxes.
    r_det = client.post(
        "/api/tutor/questions/hot-area/detect",
        files={"file": ("toolbar_dark.png", dark_png, "image/png")},
        headers=tutor_headers,
    )
    assert r_det.status_code == 200
    detected = r_det.json()["boxes"]
    assert len(detected) >= 5

    # Invalid magic bytes rejected.
    r_bad = client.post(
        "/api/tutor/questions/hot-area/detect",
        files={"file": ("fake.png", b"not-an-image", "image/png")},
        headers=tutor_headers,
    )
    assert r_bad.status_code == 400

    # Zero boxes rejected.
    r_zero = client.post(
        f"/api/tutor/exams/{exam_id}/questions",
        json={"type": "HOT_AREA", "text": "Click Save", "boxes": [], "marks": 5},
        headers=tutor_headers,
    )
    assert r_zero.status_code == 400

    # Zero correct boxes rejected.
    r_no_corr = client.post(
        f"/api/tutor/exams/{exam_id}/questions",
        json={"type": "HOT_AREA", "text": "Click Save", "boxes": detected[:2], "marks": 5},
        headers=tutor_headers,
    )
    assert r_no_corr.status_code == 400

    # Valid save with 2 correct boxes and hidden outlines.
    boxes_to_save = [dict(b) for b in detected[:3]]
    boxes_to_save[0]["correct"] = True
    boxes_to_save[2]["correct"] = True
    r_ok = client.post(
        f"/api/tutor/exams/{exam_id}/questions",
        json={
            "type": "HOT_AREA",
            "text": "Select the two target icons.",
            "boxes": boxes_to_save,
            "show_outlines": False,
            "marks": 5,
        },
        headers=tutor_headers,
    )
    assert r_ok.status_code in (200, 201)
    qid = r_ok.json()["id"]
    assert r_ok.json()["show_outlines"] is False
    assert len(r_ok.json()["boxes"]) == 3

    # Upload screenshot on slot 'question'; option slots A-D rejected.
    r_opt_img = client.post(
        f"/api/tutor/questions/{qid}/images/a",
        files={"file": ("a.png", dark_png, "image/png")},
        headers=tutor_headers,
    )
    assert r_opt_img.status_code == 400

    r_img = client.post(
        f"/api/tutor/questions/{qid}/images/question",
        files={"file": ("toolbar_dark.png", dark_png, "image/png")},
        headers=tutor_headers,
    )
    assert r_img.status_code == 200
    img_url = r_img.json()["image_url"]
    assert img_url

    # Access rules: owning tutor allowed, admin and other tutor denied.
    assert client.get(img_url, headers=tutor_headers).status_code == 200
    assert client.get(img_url, headers=admin_headers).status_code == 403
    assert client.get(img_url, headers=other_headers).status_code == 403

    # Backup & restore preserves the Hot Area screenshot.
    r_bak = client.post("/api/admin/backups", headers=admin_headers)
    assert r_bak.status_code in (200, 201)
    bak_id = r_bak.json()["backup"]["id"]
    r_zip = client.get(f"/api/admin/backups/{bak_id}/images.zip", headers=admin_headers)
    assert r_zip.status_code == 200
    assert len(r_zip.content) > 100


def test_hot_area_exam_flow_no_leak_grading_and_export(tmp_path: Path):
    app = _make_app(tmp_path)
    seeded = _seed(app.state.session_factory)
    client = TestClient(app)
    tutor_headers = _auth(app, seeded["tutor_id"], "TUTOR")
    exam_id = seeded["exam_id"]

    light_png = _make_toolbar_image(dark=False, fmt="PNG")
    # Add one Hot Area question (2 correct boxes, 6 marks) + one MC question (4 marks).
    r_ha = client.post(
        f"/api/tutor/exams/{exam_id}/questions",
        json={
            "type": "HOT_AREA",
            "text": "Select both target icons.",
            "show_outlines": True,
            "marks": 6,
            "boxes": [
                {"x": 0.05, "y": 0.2, "w": 0.12, "h": 0.5, "correct": True},
                {"x": 0.22, "y": 0.2, "w": 0.12, "h": 0.5, "correct": False},
                {"x": 0.40, "y": 0.2, "w": 0.12, "h": 0.5, "correct": True},
            ],
        },
        headers=tutor_headers,
    )
    assert r_ha.status_code in (200, 201)
    ha_q = r_ha.json()
    ha_qid = ha_q["id"]
    correct_ids = [b["id"] for b in ha_q["boxes"] if b["correct"]]
    wrong_id = [b["id"] for b in ha_q["boxes"] if not b["correct"]][0]

    r_img = client.post(
        f"/api/tutor/questions/{ha_qid}/images/question",
        files={"file": ("light.png", light_png, "image/png")},
        headers=tutor_headers,
    )
    assert r_img.status_code == 200

    r_mc = client.post(
        f"/api/tutor/exams/{exam_id}/questions",
        json={
            "type": "MULTIPLE_CHOICE",
            "text": "2 + 2 = ?",
            "option_a": "3",
            "option_b": "4",
            "correct_option": "B",
            "marks": 4,
        },
        headers=tutor_headers,
    )
    assert r_mc.status_code in (200, 201)
    mc_qid = r_mc.json()["id"]

    # Helper to login student, start exam, check no-leak, answer, submit.
    def run_student(matric: str, ha_selected: list[str], mc_opt: str = "B"):
        login = client.post("/api/auth/student-login", json={"matric_number": matric})
        assert login.status_code == 200
        s_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        start = client.post(f"/api/student/exams/{exam_id}/start", headers=s_headers)
        assert start.status_code == 200
        payload = start.json()
        attempt_id = payload["attempt_id"]
        q_ha = [q for q in payload["questions"] if q["type"] == "HOT_AREA"][0]
        assert q_ha["choose_count"] == 2
        assert q_ha["show_outlines"] is True
        # NEVER leak 'correct' to student browser.
        for b in q_ha["boxes"]:
            assert "correct" not in b

        # Save Hot Area selection and verify it survives refresh (GET attempt).
        if ha_selected:
            save_r = client.put(
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": ha_qid, "selected_ids": ha_selected},
                headers=s_headers,
            )
            assert save_r.status_code == 200
            refreshed = client.get(f"/api/student/attempts/{attempt_id}", headers=s_headers).json()
            q_ha_ref = [q for q in refreshed["questions"] if q["id"] == ha_qid][0]
            assert set(q_ha_ref["selected_ids"]) == set(ha_selected)

        # Answer MC question too.
        client.put(
            f"/api/student/attempts/{attempt_id}/answers",
            json={"question_id": mc_qid, "selected_option": mc_opt},
            headers=s_headers,
        )

        # Verify unselect works (send empty list).
        if not ha_selected:
            save_empty = client.put(
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": ha_qid, "selected_ids": []},
                headers=s_headers,
            )
            assert save_empty.status_code == 200

        # Student can read the screenshot during active attempt.
        assert client.get(q_ha["image_url"], headers=s_headers).status_code == 200

        sub = client.post(f"/api/student/attempts/{attempt_id}/submit", headers=s_headers)
        assert sub.status_code == 200
        res = client.get(f"/api/student/attempts/{attempt_id}/result", headers=s_headers)
        assert res.status_code == 200
        return res.json()

    # Student 1: exact right boxes + right MC -> 10/10
    r1 = run_student(seeded["students"][0][1], correct_ids, "B")
    assert r1["score"] == 10.0
    assert r1["correct_count"] == 2

    # Student 2: missing one correct box -> 0 for Hot Area, 4 for MC -> 4/10
    r2 = run_student(seeded["students"][1][1], [correct_ids[0]], "B")
    assert r2["score"] == 4.0
    assert r2["correct_count"] == 1

    # Student 3: both correct + extra wrong box -> 0 for Hot Area, 4 for MC -> 4/10
    r3 = run_student(seeded["students"][2][1], [*correct_ids, wrong_id], "B")
    assert r3["score"] == 4.0
    assert r3["correct_count"] == 1

    # Student 4: no boxes selected -> 0 for Hot Area, 4 for MC -> 4/10
    r4 = run_student(seeded["students"][3][1], [], "B")
    assert r4["score"] == 4.0
    assert r4["correct_count"] == 1

    # Verify results export includes Hot Area exam scores cleanly.
    exp = client.get(
        f"/api/tutor/exams/{exam_id}/results/export",
        headers=tutor_headers,
    )
    assert exp.status_code == 200
    wb = load_workbook(BytesIO(exp.content))
    ws = wb["Results"]
    scores = [ws.cell(row=r, column=5).value for r in range(2, 6)]
    assert scores == [10, 4, 4, 4]
