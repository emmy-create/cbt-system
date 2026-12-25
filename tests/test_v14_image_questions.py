"""Tests for v1.4: Images on exam questions and answer options."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sqlite3
import zipfile

from fastapi.testclient import TestClient
from openpyxl import Workbook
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


# Minimal valid 1x1 PNG and tiny valid JPEG header bytes
VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
VALID_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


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
        jwt_secret="test-jwt-secret-v14-image-questions-at-least-32-bytes",
        discovery_enabled=False,
        backups_dir_override=backups_dir,
    )
    return create_app(settings)


def _seed_env(session_factory):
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
        tutor1 = User(
            role="TUTOR",
            email="tutor1@example.test",
            full_name="Fake Tutor One",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        tutor2 = User(
            role="TUTOR",
            email="tutor2@example.test",
            full_name="Fake Tutor Two",
            password_hash=hash_password("TutorPass123!"),
            status="ACTIVE",
        )
        acad = AcademicSession(name="2025/2026")
        db.add_all([admin, tutor1, tutor2, acad])
        db.flush()

        sem = Semester(session_id=acad.id, name="First Semester")
        db.add(sem)
        db.flush()

        db.add_all(
            [
                TutorSemester(tutor_id=tutor1.id, semester_id=sem.id),
                TutorSemester(tutor_id=tutor2.id, semester_id=sem.id),
            ]
        )
        course1 = Course(
            semester_id=sem.id,
            tutor_id=tutor1.id,
            code="BIO101",
            title="General Biology",
            department="Biology",
        )
        course2 = Course(
            semester_id=sem.id,
            tutor_id=tutor2.id,
            code="CHM101",
            title="General Chemistry",
            department="Chemistry",
        )
        db.add_all([course1, course2])
        db.flush()

        exam1 = Exam(
            course_id=course1.id,
            title="Biology CA",
            type="CA",
            duration_minutes=30,
            total_marks=10,
            pass_mark=5,
            shuffle_questions=False,
            shuffle_options=True,
            allow_review=True,
            status="ACTIVE",
        )
        exam2 = Exam(
            course_id=course2.id,
            title="Chemistry CA",
            type="CA",
            duration_minutes=30,
            total_marks=10,
            pass_mark=5,
            status="ACTIVE",
        )
        db.add_all([exam1, exam2])
        db.flush()

        q1 = Question(
            exam_id=exam1.id,
            type="MULTIPLE_CHOICE",
            text="Identify the diagram.",
            option_a="Cell wall",
            option_b="Nucleus",
            option_c="Mitochondria",
            option_d="Ribosome",
            correct_option="B",
            marks=2.0,
        )
        q2 = Question(
            exam_id=exam2.id,
            type="MULTIPLE_CHOICE",
            text="Identify the flask.",
            option_a="Beaker",
            option_b="Conical",
            correct_option="A",
            marks=2.0,
        )
        db.add_all([q1, q2])

        student = Student(
            matric_number="26/IMG/001",
            surname="Fake",
            other_names="Student",
            department="Biology",
            level=100,
        )
        db.add(student)
        db.flush()
        db.add(Enrollment(student_id=student.id, course_id=course1.id))
        db.commit()

        return {
            "admin_id": admin.id,
            "tutor1_id": tutor1.id,
            "tutor2_id": tutor2.id,
            "exam1_id": exam1.id,
            "exam2_id": exam2.id,
            "q1_id": q1.id,
            "q2_id": q2.id,
            "student_id": student.id,
            "student_matric": student.matric_number,
        }


def _staff_headers(user_id: int, role: str, secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id=user_id, role=role, secret=secret)}"}


def test_schema_version_is_v5(tmp_path: Path):
    app = _make_app(tmp_path)
    assert CURRENT_SCHEMA_VERSION == 5
    db_file = app.state.settings.database_path
    conn = sqlite3.connect(str(db_file))
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(questions)").fetchall()}
        assert {
            "image_path",
            "option_a_image",
            "option_b_image",
            "option_c_image",
            "option_d_image",
        }.issubset(cols)
    finally:
        conn.close()


def test_upload_validation_magic_bytes_and_size_limit(tmp_path: Path):
    app = _make_app(tmp_path)
    env = _seed_env(app.state.session_factory)
    client = TestClient(app)
    t1 = _staff_headers(env["tutor1_id"], "TUTOR", app.state.jwt_secret)

    # Disguised HTML with .png extension must be rejected.
    bad_ext = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1,
        files={"file": ("fake.png", b"<html><script>alert(1)</script></html>", "image/png")},
    )
    assert bad_ext.status_code == 400
    assert "png or jpg" in bad_ext.json()["detail"].lower()

    # SVG disguised as .jpg must be rejected.
    bad_svg = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/a",
        headers=t1,
        files={"file": ("fake.jpg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/jpeg")},
    )
    assert bad_svg.status_code == 400

    # Empty file rejected.
    empty = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/a",
        headers=t1,
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert empty.status_code == 400

    # File over 2 MB rejected.
    oversized = VALID_PNG + (b"\x00" * (2 * 1024 * 1024))
    too_big = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1,
        files={"file": ("big.png", oversized, "image/png")},
    )
    assert too_big.status_code == 400
    assert "2 mb" in too_big.json()["detail"].lower()


def test_upload_replace_remove_and_image_only_option(tmp_path: Path):
    app = _make_app(tmp_path)
    env = _seed_env(app.state.session_factory)
    client = TestClient(app)
    t1 = _staff_headers(env["tutor1_id"], "TUTOR", app.state.jwt_secret)

    # Upload PNG to question
    up_q = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1,
        files={"file": ("diagram.png", VALID_PNG, "image/png")},
    )
    assert up_q.status_code == 200
    first_url = up_q.json()["image_url"]
    assert first_url is not None

    # Old file count = 1
    files_after_first = list(app.state.settings.question_images_dir.iterdir())
    assert len(files_after_first) == 1

    # Replace with JPG -> old PNG should be deleted
    up_q2 = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1,
        files={"file": ("diagram2.jpg", VALID_JPG, "image/jpeg")},
    )
    assert up_q2.status_code == 200
    second_url = up_q2.json()["image_url"]
    assert second_url != first_url
    files_after_replace = list(app.state.settings.question_images_dir.iterdir())
    assert len(files_after_replace) == 1
    assert files_after_replace[0].suffix == ".jpg"

    # Upload image to option B, then make option B image-only (empty text)
    up_b = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/b",
        headers=t1,
        files={"file": ("optb.png", VALID_PNG, "image/png")},
    )
    assert up_b.status_code == 200
    upd = client.put(
        f"/api/tutor/questions/{env['q1_id']}",
        headers=t1,
        json={
            "type": "MULTIPLE_CHOICE",
            "text": "Identify the diagram.",
            "option_a": "Cell wall",
            "option_b": "",
            "option_c": "Mitochondria",
            "option_d": "Ribosome",
            "correct_option": "B",
            "marks": 2.0,
        },
    )
    assert upd.status_code == 200
    assert upd.json()["option_b"] == ""
    assert upd.json()["option_b_image_url"] is not None

    # Removing image from an image-only required option must fail
    rem_fail = client.delete(f"/api/tutor/questions/{env['q1_id']}/images/b", headers=t1)
    assert rem_fail.status_code == 400

    # Removing question image succeeds and cleans up file
    rem_q = client.delete(f"/api/tutor/questions/{env['q1_id']}/images/question", headers=t1)
    assert rem_q.status_code == 200
    assert rem_q.json()["image_url"] is None


def test_authorization_and_shuffle_pairing(tmp_path: Path):
    app = _make_app(tmp_path)
    env = _seed_env(app.state.session_factory)
    client = TestClient(app)

    admin_h = _staff_headers(env["admin_id"], "ADMIN", app.state.jwt_secret)
    t1_h = _staff_headers(env["tutor1_id"], "TUTOR", app.state.jwt_secret)
    t2_h = _staff_headers(env["tutor2_id"], "TUTOR", app.state.jwt_secret)

    # Upload images to exam1 (q1: question + option B) and exam2 (q2: question)
    r_q1 = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1_h,
        files={"file": ("q1.png", VALID_PNG, "image/png")},
    )
    assert r_q1.status_code == 200
    r_optb = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/b",
        headers=t1_h,
        files={"file": ("b.jpg", VALID_JPG, "image/jpeg")},
    )
    assert r_optb.status_code == 200
    r_q2 = client.post(
        f"/api/tutor/questions/{env['q2_id']}/images/question",
        headers=t2_h,
        files={"file": ("q2.png", VALID_PNG, "image/png")},
    )
    assert r_q2.status_code == 200

    q1_img_url = r_q1.json()["image_url"]
    q2_img_url = r_q2.json()["image_url"]

    # Unauthenticated -> 401
    assert client.get(q1_img_url).status_code == 401

    # Admin -> 403 (never allowed to view questions/images)
    assert client.get(q1_img_url, headers=admin_h).status_code == 403
    assert client.get(q2_img_url, headers=admin_h).status_code == 403

    # Other tutor -> 403
    assert client.get(q1_img_url, headers=t2_h).status_code == 403
    # Owner tutor -> 200
    own_res = client.get(q1_img_url, headers=t1_h)
    assert own_res.status_code == 200
    assert own_res.headers.get("x-content-type-options") == "nosniff"
    assert "no-store" in own_res.headers.get("cache-control", "")

    # Student logs in
    s_login = client.post(
        "/api/auth/student-login",
        json={"matric_number": env["student_matric"]},
    )
    assert s_login.status_code == 200
    s_h = {"Authorization": f"Bearer {s_login.json()['access_token']}"}

    # Before starting exam1, student cannot fetch its images OR exam2's images.
    assert client.get(q1_img_url, headers=s_h).status_code == 403
    assert client.get(q2_img_url, headers=s_h).status_code == 403

    # Start exam1
    start = client.post(f"/api/student/exams/{env['exam1_id']}/start", headers=s_h)
    assert start.status_code == 200
    attempt_data = start.json()
    attempt_id = attempt_data["attempt_id"]
    q_payload = attempt_data["questions"][0]

    # Never leak correct_option
    assert "correct_option" not in q_payload
    assert q_payload["image_url"] is not None

    # Shuffling keeps option B's image paired strictly with key 'B'
    opt_b_items = [o for o in q_payload["options"] if o["key"] == "B"]
    assert len(opt_b_items) == 1
    assert opt_b_items[0]["text"] == "Nucleus"
    assert opt_b_items[0]["image_url"] is not None
    for other in q_payload["options"]:
        if other["key"] != "B":
            assert other["image_url"] is None

    # Student CAN fetch active exam1 images, still CANNOT fetch exam2 image
    ok_img = client.get(q_payload["image_url"], headers=s_h)
    assert ok_img.status_code == 200
    assert ok_img.content == VALID_PNG

    ok_opt = client.get(opt_b_items[0]["image_url"], headers=s_h)
    assert ok_opt.status_code == 200
    assert ok_opt.content == VALID_JPG

    assert client.get(q2_img_url, headers=s_h).status_code == 403

    # After submitting exam1, student can no longer fetch its images
    sub = client.post(f"/api/student/attempts/{attempt_id}/submit", headers=s_h)
    assert sub.status_code == 200
    assert client.get(q_payload["image_url"], headers=s_h).status_code == 403


def test_backup_and_restore_includes_question_images(tmp_path: Path):
    app = _make_app(tmp_path)
    env = _seed_env(app.state.session_factory)
    client = TestClient(app)

    admin_h = _staff_headers(env["admin_id"], "ADMIN", app.state.jwt_secret)
    t1_h = _staff_headers(env["tutor1_id"], "TUTOR", app.state.jwt_secret)

    # Upload an image
    up = client.post(
        f"/api/tutor/questions/{env['q1_id']}/images/question",
        headers=t1_h,
        files={"file": ("diag.png", VALID_PNG, "image/png")},
    )
    assert up.status_code == 200
    img_url = up.json()["image_url"]

    # Create backup
    bk_res = client.post("/api/admin/backups", headers=admin_h)
    assert bk_res.status_code == 201
    bk = bk_res.json()["backup"]
    assert bk["has_images"] is True

    # Companion images zip endpoint works
    zip_dl = client.get(f"/api/admin/backups/{bk['id']}/images.zip", headers=admin_h)
    assert zip_dl.status_code == 200
    with zipfile.ZipFile(BytesIO(zip_dl.content)) as zf:
        assert len(zf.namelist()) == 1

    # Remove image from question (deletes file on disk)
    rem = client.delete(f"/api/tutor/questions/{env['q1_id']}/images/question", headers=t1_h)
    assert rem.status_code == 200
    assert list(app.state.settings.question_images_dir.iterdir()) == []

    # Restore backup -> both DB column and image file return
    rest = client.post(f"/api/admin/backups/{bk['id']}/restore", headers=admin_h)
    assert rest.status_code == 200
    assert rest.json()["images_restored"] == 1

    fetched = client.get(img_url, headers=t1_h)
    assert fetched.status_code == 200
    assert fetched.content == VALID_PNG


def test_excel_and_txt_uploads_still_work(tmp_path: Path):
    app = _make_app(tmp_path)
    env = _seed_env(app.state.session_factory)
    client = TestClient(app)
    t1_h = _staff_headers(env["tutor1_id"], "TUTOR", app.state.jwt_secret)

    # TXT upload
    txt_body = (
        "TYPE: MULTIPLE_CHOICE\n"
        "QUESTION: What is 3 + 4?\n"
        "A: 6\n"
        "B: 7\n"
        "C: 8\n"
        "D: 9\n"
        "ANSWER: B\n"
        "MARKS: 1\n"
    ).encode("utf-8")
    r_txt = client.post(
        f"/api/tutor/exams/{env['exam1_id']}/questions/upload-txt",
        headers=t1_h,
        files={"file": ("questions.txt", txt_body, "text/plain")},
    )
    assert r_txt.status_code == 200
    assert r_txt.json()["created"] == 1

    # Excel upload
    wb = Workbook()
    ws = wb.active
    ws.append(
        ["Question Text", "Type", "Option A", "Option B", "Option C", "Option D", "Correct Answer", "Marks"]
    )
    ws.append(["Is water H2O?", "TRUE_FALSE", "True", "False", "", "", "A", 1])
    buf = BytesIO()
    wb.save(buf)
    r_xlsx = client.post(
        f"/api/tutor/exams/{env['exam1_id']}/questions/upload-excel",
        headers=t1_h,
        files={"file": ("questions.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_xlsx.status_code == 200
    assert r_xlsx.json()["created"] == 1


def test_ui_assets_have_image_editor_and_click_to_zoom(tmp_path: Path):
    app = _make_app(tmp_path)
    client = TestClient(app)

    tutor_js = client.get("/assets/js/tutor-questions.js").text
    assert "Upload Image" in tutor_js
    assert "Replace Image" in tutor_js
    assert "Remove Image" in tutor_js
    assert "fetchAuthImageObjectUrl" in tutor_js

    student_js = client.get("/assets/js/student-exam.js").text
    assert "openImageLightbox" in student_js
    assert "stopPropagation()" in student_js
    assert "Click image to zoom" in student_js

    css = client.get("/assets/css/app.css").text
    assert ".image-lightbox" in css
    assert ".exam-option__image" in css
    assert "@media (max-width: 640px)" in css
