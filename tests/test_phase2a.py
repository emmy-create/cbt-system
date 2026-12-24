"""Phase 2A tests: admin dashboard, sessions, semesters, tutors, transfers and student tools."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from server.app.config import Settings
from server.app.main import create_app
from server.app.models import (
    AcademicSession,
    AccountTransfer,
    AuditLog,
    Course,
    Enrollment,
    Exam,
    ExamAttempt,
    Question,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.security import verify_password
from server.app.seed import seed_database


ROOT_DIR = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = "admin@demo.test"
ADMIN_PASSWORD = "AdminPass123"
TUTOR_PASSWORD = "TutorPass123"


def _settings(tmp_path: Path, *, dev: bool = True) -> Settings:
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=ROOT_DIR,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{(tmp_path / 'phase2a.sqlite3').as_posix()}",
        jwt_secret=None,
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str):
    return client.post("/api/auth/staff-login", json={"email": email, "password": password})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        created = client.post(
            "/api/setup",
            data={
                "institution_name": "Demo Academy",
                "primary_colour": "#1d4ed8",
                "accent_colour": "#ffffff",
                "admin_full_name": "Admin Tester",
                "admin_email": ADMIN_EMAIL,
                "admin_password": ADMIN_PASSWORD,
            },
        )
        assert created.status_code == 201
        token = _login(client, ADMIN_EMAIL, ADMIN_PASSWORD).json()["access_token"]
        yield SimpleNamespace(app=app, client=client, h=_headers(token))


def _new_tutor(env, name="Tutor One", email="t1@demo.test", password=TUTOR_PASSWORD, **extra):
    body = {"full_name": name, "email": email, "password": password, **extra}
    return env.client.post("/api/admin/tutors", headers=env.h, json=body)


def _new_session(env, name="2025/2026"):
    resp = env.client.post("/api/admin/sessions", headers=env.h, json={"name": name})
    assert resp.status_code == 201
    return resp.json()


def _add_course(env, tutor_id: int, semester_id: int, code="CSC101", students=0, exams=0) -> int:
    """Insert a course with optional students and exams directly in the database."""
    with env.app.state.session_factory() as db:
        course = Course(semester_id=semester_id, tutor_id=tutor_id, code=code, title=f"{code} title")
        db.add(course)
        db.flush()
        for i in range(students):
            student = Student(
                matric_number=f"{code}/{i + 1:03d}", surname=f"Sur{i}", other_names=f"Name{i}"
            )
            db.add(student)
            db.flush()
            db.add(Enrollment(student_id=student.id, course_id=course.id))
        for i in range(exams):
            exam = Exam(
                course_id=course.id,
                title=f"{code} exam {i}",
                type="CA",
                duration_minutes=20,
                total_marks=10,
                pass_mark=5,
                status="ACTIVE" if i == 0 else "INACTIVE",
            )
            db.add(exam)
            db.flush()
            db.add(
                Question(
                    exam_id=exam.id,
                    type="MULTIPLE_CHOICE",
                    text="Q?",
                    option_a="a",
                    option_b="b",
                    option_c="c",
                    option_d="d",
                    correct_option="A",
                    marks=1,
                )
            )
        db.commit()
        return course.id


def _semester_id(env, session: dict, which: int = 0) -> int:
    return session["semesters"][which]["id"]


def _audit_actions(env) -> list[str]:
    with env.app.state.session_factory() as db:
        return [a for a in db.scalars(select(AuditLog.action)).all()]


# ---------------------------------------------------------------------------
# Role guard
# ---------------------------------------------------------------------------


def test_tutor_gets_403_on_every_admin_endpoint(env) -> None:
    tutor = _new_tutor(env).json()
    token = _login(env.client, "t1@demo.test", TUTOR_PASSWORD).json()["access_token"]
    h = _headers(token)
    session = _new_session(env)
    sid = _semester_id(env, session)

    calls = [
        ("get", "/api/admin/dashboard", None),
        ("get", "/api/admin/sessions", None),
        ("post", "/api/admin/sessions", {"name": "2026/2027"}),
        ("patch", f"/api/admin/sessions/{session['id']}", {"name": "x"}),
        ("delete", f"/api/admin/sessions/{session['id']}", None),
        ("get", f"/api/admin/semesters/{sid}/tutors", None),
        ("post", f"/api/admin/semesters/{sid}/tutors", {"tutor_id": tutor["id"]}),
        ("delete", f"/api/admin/semesters/{sid}/tutors/{tutor['id']}", None),
        ("get", "/api/admin/tutors", None),
        ("post", "/api/admin/tutors", {"full_name": "x", "email": "x@x.co", "password": "Password123"}),
        ("get", f"/api/admin/tutors/{tutor['id']}", None),
        ("patch", f"/api/admin/tutors/{tutor['id']}", {"full_name": "x"}),
        ("post", f"/api/admin/tutors/{tutor['id']}/reset-password", {"generate": True}),
        ("post", f"/api/admin/tutors/{tutor['id']}/archive", None),
        ("post", f"/api/admin/tutors/{tutor['id']}/restore", None),
        ("delete", f"/api/admin/tutors/{tutor['id']}", None),
        ("get", f"/api/admin/tutors/{tutor['id']}/transfer-preview?to=1", None),
        ("post", f"/api/admin/tutors/{tutor['id']}/transfer", {"to_tutor_id": 1}),
        ("get", "/api/admin/transfers", None),
        ("post", "/api/admin/transfers/1/reassign", {"to_tutor_id": 1}),
        ("get", "/api/admin/students", None),
        ("patch", "/api/admin/students/1", {"surname": "x"}),
        ("delete", "/api/admin/students/1", None),
    ]
    for method, url, body in calls:
        kwargs = {"headers": h}
        if body is not None:
            kwargs["json"] = body
        resp = getattr(env.client, method)(url, **kwargs)
        assert resp.status_code == 403, f"{method.upper()} {url} -> {resp.status_code}"

    # And no token at all is 401
    assert env.client.get("/api/admin/dashboard").status_code == 401


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


def test_dashboard_counts_and_filters(env) -> None:
    t1 = _new_tutor(env, "Tutor One", "t1@demo.test").json()
    t2 = _new_tutor(env, "Tutor Two", "t2@demo.test").json()
    t3 = _new_tutor(env, "Tutor Three", "t3@demo.test").json()
    env.client.patch(f"/api/admin/tutors/{t3['id']}", headers=env.h, json={"status": "SUSPENDED"})

    s1 = _new_session(env, "2025/2026")
    s2 = _new_session(env, "2026/2027")
    c1 = _add_course(env, t1["id"], _semester_id(env, s1, 0), "AAA101", students=3, exams=2)
    _add_course(env, t2["id"], _semester_id(env, s2, 0), "BBB101", students=2, exams=1)

    # Attempts in course 1: one SUBMITTED, one AUTO_SUBMITTED, one IN_PROGRESS
    with env.app.state.session_factory() as db:
        exam_id = db.scalars(select(Exam.id).where(Exam.course_id == c1, Exam.status == "ACTIVE")).one()
        student_ids = db.scalars(
            select(Enrollment.student_id).where(Enrollment.course_id == c1).order_by(Enrollment.student_id)
        ).all()
        for sid, state in zip(student_ids, ["SUBMITTED", "AUTO_SUBMITTED", "IN_PROGRESS"]):
            db.add(ExamAttempt(exam_id=exam_id, student_id=sid, status=state, remaining_seconds=10))
        db.commit()

    full = env.client.get("/api/admin/dashboard", headers=env.h).json()
    assert full["tutors"] == {"total": 3, "active": 2, "suspended": 1, "archived": 0}
    assert full["courses"] == 2
    assert full["students_enrolled"] == 5
    assert full["students_took_exam"] == 2
    assert full["students_not_taken"] == 3
    assert full["exams"] == {"total": 3, "active": 2, "inactive": 1}

    one = env.client.get(f"/api/admin/dashboard?session_id={s1['id']}", headers=env.h).json()
    assert one["courses"] == 1 and one["students_enrolled"] == 3
    assert one["students_took_exam"] == 2 and one["students_not_taken"] == 1

    sem = env.client.get(
        f"/api/admin/dashboard?semester_id={_semester_id(env, s2, 0)}", headers=env.h
    ).json()
    assert sem["courses"] == 1 and sem["students_enrolled"] == 2 and sem["students_took_exam"] == 0


def test_dashboard_on_seeded_fake_data(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    cfg = _settings(tmp_path, dev=True)
    app = create_app(cfg)
    seed_database(settings=cfg, target_engine=app.state.db_engine)
    with TestClient(app) as client:
        token = _login(client, "admin@cbt.com", "123456789").json()["access_token"]
        data = client.get("/api/admin/dashboard", headers=_headers(token)).json()
    assert data["tutors"]["total"] == 10
    assert data["courses"] == 6
    assert data["students_enrolled"] == 202
    assert data["exams"]["total"] == 6
    assert data["students_took_exam"] == 0 and data["students_not_taken"] == 202


# ---------------------------------------------------------------------------
# Sessions and semesters
# ---------------------------------------------------------------------------


def test_session_create_rename_delete_rules(env) -> None:
    session = _new_session(env, "2025/2026")
    assert [s["name"] for s in session["semesters"]] == ["First Semester", "Second Semester"]

    dup = env.client.post("/api/admin/sessions", headers=env.h, json={"name": " 2025/2026 "})
    assert dup.status_code == 409
    assert env.client.post("/api/admin/sessions", headers=env.h, json={"name": "  "}).status_code == 400

    other = _new_session(env, "2026/2027")
    clash = env.client.patch(
        f"/api/admin/sessions/{other['id']}", headers=env.h, json={"name": "2025/2026"}
    )
    assert clash.status_code == 409
    renamed = env.client.patch(
        f"/api/admin/sessions/{other['id']}", headers=env.h, json={"name": "2026-2027"}
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "2026-2027"

    listing = env.client.get("/api/admin/sessions", headers=env.h).json()["items"]
    assert {s["name"] for s in listing} == {"2025/2026", "2026-2027"}

    # Deleting a session with courses is blocked; an empty one can be deleted
    tutor = _new_tutor(env).json()
    _add_course(env, tutor["id"], _semester_id(env, session, 0), "CSC101")
    blocked = env.client.delete(f"/api/admin/sessions/{session['id']}", headers=env.h)
    assert blocked.status_code == 409
    ok = env.client.delete(f"/api/admin/sessions/{other['id']}", headers=env.h)
    assert ok.status_code == 200
    with env.app.state.session_factory() as db:
        assert db.scalar(select(Semester.id).where(Semester.session_id == other["id"])) is None
    assert env.client.delete("/api/admin/sessions/9999", headers=env.h).status_code == 404


def test_assign_and_remove_tutors(env) -> None:
    session = _new_session(env)
    sem = _semester_id(env, session, 0)
    tutor = _new_tutor(env).json()

    assert env.client.post(
        f"/api/admin/semesters/{sem}/tutors", headers=env.h, json={"tutor_id": tutor["id"]}
    ).status_code == 201
    again = env.client.post(
        f"/api/admin/semesters/{sem}/tutors", headers=env.h, json={"tutor_id": tutor["id"]}
    )
    assert again.status_code == 409
    listed = env.client.get(f"/api/admin/semesters/{sem}/tutors", headers=env.h).json()["items"]
    assert [t["email"] for t in listed] == ["t1@demo.test"]

    # A suspended tutor cannot be assigned
    t2 = _new_tutor(env, "Two", "t2@demo.test").json()
    env.client.patch(f"/api/admin/tutors/{t2['id']}", headers=env.h, json={"status": "SUSPENDED"})
    assert env.client.post(
        f"/api/admin/semesters/{sem}/tutors", headers=env.h, json={"tutor_id": t2["id"]}
    ).status_code == 409
    assert env.client.post(
        "/api/admin/semesters/9999/tutors", headers=env.h, json={"tutor_id": tutor["id"]}
    ).status_code == 404

    # Cannot remove a tutor who owns a course in that semester
    _add_course(env, tutor["id"], sem, "CSC101")
    assert env.client.delete(
        f"/api/admin/semesters/{sem}/tutors/{tutor['id']}", headers=env.h
    ).status_code == 409

    # Another semester: assign then remove works
    sem2 = _semester_id(env, session, 1)
    env.client.post(f"/api/admin/semesters/{sem2}/tutors", headers=env.h, json={"tutor_id": tutor["id"]})
    removed = env.client.delete(f"/api/admin/semesters/{sem2}/tutors/{tutor['id']}", headers=env.h)
    assert removed.status_code == 200
    assert env.client.delete(
        f"/api/admin/semesters/{sem2}/tutors/{tutor['id']}", headers=env.h
    ).status_code == 404


# ---------------------------------------------------------------------------
# Tutors
# ---------------------------------------------------------------------------


def test_tutor_create_edit_rename_suspend_and_listing(env) -> None:
    created = _new_tutor(env, "Ada Obi", "Ada@Demo.Test", department="Physics", phone="0801")
    assert created.status_code == 201
    tutor = created.json()
    assert tutor["email"] == "ada@demo.test"
    assert tutor["status"] == "ACTIVE" and tutor["password_prompt_pending"] is True

    # Duplicate email (different case) and bad email are rejected
    assert _new_tutor(env, "Other", "ADA@demo.test").status_code == 409
    assert _new_tutor(env, "Other", "not-an-email").status_code == 400
    assert _new_tutor(env, "  ", "blank@demo.test").status_code == 400

    # The new tutor can log in with the password the admin set
    assert _login(env.client, "ada@demo.test", TUTOR_PASSWORD).status_code == 200

    # Rename, change email and details
    edited = env.client.patch(
        f"/api/admin/tutors/{tutor['id']}",
        headers=env.h,
        json={"full_name": "Ada Okafor", "email": "ada.okafor@demo.test", "department": "Chemistry"},
    )
    assert edited.status_code == 200
    body = edited.json()
    assert body["full_name"] == "Ada Okafor" and body["email"] == "ada.okafor@demo.test"
    assert body["department"] == "Chemistry"
    assert _login(env.client, "ada.okafor@demo.test", TUTOR_PASSWORD).status_code == 200

    # Email clash on edit
    _new_tutor(env, "Bola", "bola@demo.test")
    clash = env.client.patch(
        f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"email": "bola@demo.test"}
    )
    assert clash.status_code == 409

    # Suspend blocks login; reactivate restores it; ARCHIVED is not settable here
    env.client.patch(f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"status": "SUSPENDED"})
    assert _login(env.client, "ada.okafor@demo.test", TUTOR_PASSWORD).status_code != 200
    env.client.patch(f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"status": "ACTIVE"})
    assert _login(env.client, "ada.okafor@demo.test", TUTOR_PASSWORD).status_code == 200
    bad = env.client.patch(
        f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"status": "ARCHIVED"}
    )
    assert bad.status_code == 400

    # Listing: search, status filter, paging
    listing = env.client.get("/api/admin/tutors?q=bola", headers=env.h).json()
    assert listing["total"] == 1 and listing["items"][0]["email"] == "bola@demo.test"
    env.client.patch(f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"status": "SUSPENDED"})
    susp = env.client.get("/api/admin/tutors?status=SUSPENDED", headers=env.h).json()
    assert susp["total"] == 1
    assert env.client.get("/api/admin/tutors?status=NOPE", headers=env.h).status_code == 400
    paged = env.client.get("/api/admin/tutors?page=1&page_size=1", headers=env.h).json()
    assert paged["total"] == 2 and len(paged["items"]) == 1 and paged["pages"] == 2

    # Admin accounts never show up as tutors
    assert env.client.get("/api/admin/tutors/1", headers=env.h).status_code == 404


def test_tutor_password_policy(env) -> None:
    assert _new_tutor(env, password="short1").status_code == 400
    assert _new_tutor(env, password="         ").status_code == 400
    assert _new_tutor(env, password="ninechars").status_code == 201


def test_reset_password_sets_prompt_and_clears_lock(env) -> None:
    tutor = _new_tutor(env).json()
    # Lock the account with 6 wrong passwords
    for _ in range(6):
        _login(env.client, "t1@demo.test", "WrongPassword1")
    assert _login(env.client, "t1@demo.test", TUTOR_PASSWORD).status_code != 200
    locked = env.client.get(f"/api/admin/tutors/{tutor['id']}", headers=env.h).json()
    assert locked["locked"] is True

    # Both or neither option is rejected
    url = f"/api/admin/tutors/{tutor['id']}/reset-password"
    assert env.client.post(url, headers=env.h, json={}).status_code == 400
    assert env.client.post(url, headers=env.h, json={"new_password": "NewPass1234", "generate": True}).status_code == 400
    assert env.client.post(url, headers=env.h, json={"new_password": "short"}).status_code == 400

    given = env.client.post(url, headers=env.h, json={"new_password": "BrandNew12345"})
    assert given.status_code == 200 and given.json()["password_prompt_pending"] is True
    assert "generated_password" not in given.json()
    assert _login(env.client, "t1@demo.test", "BrandNew12345").status_code == 200

    generated = env.client.post(url, headers=env.h, json={"generate": True}).json()
    pw = generated["generated_password"]
    assert len(pw) >= 9
    assert _login(env.client, "t1@demo.test", pw).status_code == 200

    # The password never appears in the audit log
    with env.app.state.session_factory() as db:
        text = " ".join(f"{a.action} {a.target} {a.detail}" for a in db.scalars(select(AuditLog)))
        user = db.scalars(select(User).where(User.email == "t1@demo.test")).one()
        assert pw not in text and "BrandNew12345" not in text
        assert verify_password(pw, user.password_hash)


def test_archive_restore_rules(env) -> None:
    tutor = _new_tutor(env).json()
    tid = tutor["id"]
    assert env.client.post(f"/api/admin/tutors/{tid}/archive", headers=env.h).status_code == 409
    assert env.client.post(f"/api/admin/tutors/{tid}/restore", headers=env.h).status_code == 409

    env.client.patch(f"/api/admin/tutors/{tid}", headers=env.h, json={"status": "SUSPENDED"})
    archived = env.client.post(f"/api/admin/tutors/{tid}/archive", headers=env.h)
    assert archived.status_code == 200 and archived.json()["status"] == "ARCHIVED"
    assert _login(env.client, "t1@demo.test", TUTOR_PASSWORD).status_code != 200
    # Archived accounts must be restored before their status can be edited
    assert env.client.patch(
        f"/api/admin/tutors/{tid}", headers=env.h, json={"status": "ACTIVE"}
    ).status_code == 409
    # Archived tutors are hidden unless filtered for
    visible = env.client.get("/api/admin/tutors?status=ARCHIVED", headers=env.h).json()
    assert visible["total"] == 1

    restored = env.client.post(f"/api/admin/tutors/{tid}/restore", headers=env.h)
    assert restored.status_code == 200 and restored.json()["status"] == "ACTIVE"
    assert _login(env.client, "t1@demo.test", TUTOR_PASSWORD).status_code == 200


def test_delete_tutor_rules(env) -> None:
    session = _new_session(env)
    sem = _semester_id(env, session)
    empty = _new_tutor(env, "Empty", "empty@demo.test").json()
    owner = _new_tutor(env, "Owner", "owner@demo.test").json()
    course_id = _add_course(env, owner["id"], sem, "OWN101", students=2, exams=1)

    # A tutor without content is deleted directly
    gone = env.client.delete(f"/api/admin/tutors/{empty['id']}", headers=env.h)
    assert gone.status_code == 200 and gone.json()["content_deleted"] is False

    # A tutor with content is blocked, with a helpful message
    blocked = env.client.delete(f"/api/admin/tutors/{owner['id']}", headers=env.h)
    assert blocked.status_code == 409 and "Transfer" in blocked.json()["detail"]
    # delete_content without the correct confirmation is still blocked
    wrong = env.client.delete(
        f"/api/admin/tutors/{owner['id']}?delete_content=true&confirm=nope", headers=env.h
    )
    assert wrong.status_code == 409

    ok = env.client.delete(
        f"/api/admin/tutors/{owner['id']}?delete_content=true&confirm=OWNER@demo.test",
        headers=env.h,
    )
    assert ok.status_code == 200 and ok.json()["content_deleted"] is True
    with env.app.state.session_factory() as db:
        assert db.get(Course, course_id) is None
        assert db.scalar(select(Exam.id).where(Exam.course_id == course_id)) is None
        assert db.scalar(select(Enrollment.student_id).where(Enrollment.course_id == course_id)) is None
        # Student records themselves are kept
        assert db.scalar(select(Student.id)) is not None
    assert env.client.delete("/api/admin/tutors/9999", headers=env.h).status_code == 404


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


def _two_tutors_with_content(env):
    session = _new_session(env)
    sem1, sem2 = _semester_id(env, session, 0), _semester_id(env, session, 1)
    a = _new_tutor(env, "Alpha", "alpha@demo.test").json()
    b = _new_tutor(env, "Bravo", "bravo@demo.test").json()
    env.client.post(f"/api/admin/semesters/{sem1}/tutors", headers=env.h, json={"tutor_id": a["id"]})
    env.client.post(f"/api/admin/semesters/{sem2}/tutors", headers=env.h, json={"tutor_id": a["id"]})
    _add_course(env, a["id"], sem1, "ALP101", students=2, exams=1)
    _add_course(env, a["id"], sem2, "ALP102", students=1, exams=1)
    return session, a, b


def test_transfer_preview_and_moved_mode_for_empty_new_tutor(env) -> None:
    _, source, target = _two_tutors_with_content(env)

    preview = env.client.get(
        f"/api/admin/tutors/{source['id']}/transfer-preview?to={target['id']}", headers=env.h
    ).json()
    assert preview["mode"] == "MOVED"
    assert preview["content"]["courses"] == 2 and preview["content"]["students"] == 3
    assert preview["content"]["exams"] == 2 and preview["content"]["questions"] == 2
    # Preview changes nothing
    assert env.client.get(f"/api/admin/tutors/{source['id']}", headers=env.h).json()["status"] == "ACTIVE"

    done = env.client.post(
        f"/api/admin/tutors/{source['id']}/transfer", headers=env.h, json={"to_tutor_id": target["id"]}
    )
    assert done.status_code == 201
    result = done.json()
    assert result["mode"] == "MOVED" and result["active"] is False and result["ended_at"] is not None

    with env.app.state.session_factory() as db:
        owners = set(db.scalars(select(Course.tutor_id)).all())
        assert owners == {target["id"]}
        sems = set(db.scalars(select(TutorSemester.semester_id).where(TutorSemester.tutor_id == target["id"])))
        assert len(sems) == 2
    # The old login is closed, the new tutor works normally
    assert _login(env.client, "alpha@demo.test", TUTOR_PASSWORD).status_code != 200
    assert _login(env.client, "bravo@demo.test", TUTOR_PASSWORD).status_code == 200
    archived = env.client.get(f"/api/admin/tutors/{source['id']}", headers=env.h).json()
    assert archived["status"] == "ARCHIVED" and archived["course_count"] == 0
    assert env.client.get(f"/api/admin/tutors/{target['id']}", headers=env.h).json()["course_count"] == 2


def test_transfer_additional_role_mode_for_tutor_with_content(env) -> None:
    session, source, target = _two_tutors_with_content(env)
    sem1 = _semester_id(env, session, 0)
    _add_course(env, target["id"], sem1, "BRA101", students=1, exams=0)

    preview = env.client.get(
        f"/api/admin/tutors/{source['id']}/transfer-preview?to={target['id']}", headers=env.h
    ).json()
    assert preview["mode"] == "ADDITIONAL_ROLE"

    done = env.client.post(
        f"/api/admin/tutors/{source['id']}/transfer", headers=env.h, json={"to_tutor_id": target["id"]}
    )
    assert done.status_code == 201
    result = done.json()
    assert result["mode"] == "ADDITIONAL_ROLE" and result["active"] is True
    assert result["account_id"] == source["id"] and result["holder_id"] == target["id"]

    with env.app.state.session_factory() as db:
        # Content stays owned by the source account
        assert set(db.scalars(select(Course.tutor_id).where(Course.code.like("ALP%")))) == {source["id"]}
    src = env.client.get(f"/api/admin/tutors/{source['id']}", headers=env.h).json()
    assert src["status"] == "ARCHIVED" and src["transferred_to"]["holder_id"] == target["id"]
    holder = env.client.get(f"/api/admin/tutors/{target['id']}", headers=env.h).json()
    assert holder["holding"][0]["account_id"] == source["id"]
    assert _login(env.client, "alpha@demo.test", TUTOR_PASSWORD).status_code != 200

    # Already transferred accounts must use reassign instead
    again = env.client.post(
        f"/api/admin/tutors/{source['id']}/transfer", headers=env.h, json={"to_tutor_id": target["id"]}
    )
    assert again.status_code == 409

    # Restoring warns that two people can now work in the account
    restored = env.client.post(f"/api/admin/tutors/{source['id']}/restore", headers=env.h).json()
    assert "warning" in restored

    listing = env.client.get("/api/admin/transfers?active=true", headers=env.h).json()
    assert listing["total"] == 1
    assert listing["items"][0]["account_name"] == "Alpha" and listing["items"][0]["holder_name"] == "Bravo"


def test_transfer_validation_rules(env) -> None:
    _, source, target = _two_tutors_with_content(env)
    url = f"/api/admin/tutors/{source['id']}/transfer"

    assert env.client.post(url, headers=env.h, json={"to_tutor_id": source["id"]}).status_code == 400
    assert env.client.post(url, headers=env.h, json={"to_tutor_id": 1}).status_code == 404  # admin
    assert env.client.post(url, headers=env.h, json={"to_tutor_id": 9999}).status_code == 404
    env.client.patch(f"/api/admin/tutors/{target['id']}", headers=env.h, json={"status": "SUSPENDED"})
    assert env.client.post(url, headers=env.h, json={"to_tutor_id": target["id"]}).status_code == 409
    assert env.client.get(
        f"/api/admin/tutors/{source['id']}/transfer-preview?to={target['id']}", headers=env.h
    ).status_code == 409


def test_reassign_ends_old_holder_and_applies_rules(env) -> None:
    session, source, holder = _two_tutors_with_content(env)
    sem1 = _semester_id(env, session, 0)
    _add_course(env, holder["id"], sem1, "BRA101", students=1)
    first = env.client.post(
        f"/api/admin/tutors/{source['id']}/transfer", headers=env.h, json={"to_tutor_id": holder["id"]}
    ).json()
    assert first["mode"] == "ADDITIONAL_ROLE"

    # Re-assign to a brand-new empty tutor: the records move into that tutor's own account
    newbie = _new_tutor(env, "Charlie", "charlie@demo.test").json()
    resp = env.client.post(
        f"/api/admin/transfers/{first['id']}/reassign", headers=env.h, json={"to_tutor_id": newbie["id"]}
    )
    assert resp.status_code == 201
    second = resp.json()
    assert second["mode"] == "MOVED" and second["holder_id"] == newbie["id"]

    with env.app.state.session_factory() as db:
        old = db.get(AccountTransfer, first["id"])
        assert old.active is False and old.ended_at is not None
        alp = set(db.scalars(select(Course.tutor_id).where(Course.code.like("ALP%"))))
        assert alp == {newbie["id"]}
    holder_view = env.client.get(f"/api/admin/tutors/{holder['id']}", headers=env.h).json()
    assert holder_view["holding"] == []

    # An ended transfer cannot be re-assigned again; missing ones are 404
    again = env.client.post(
        f"/api/admin/transfers/{first['id']}/reassign", headers=env.h, json={"to_tutor_id": holder["id"]}
    )
    assert again.status_code == 409
    assert env.client.post(
        "/api/admin/transfers/9999/reassign", headers=env.h, json={"to_tutor_id": holder["id"]}
    ).status_code == 404


def test_reassign_to_another_tutor_with_content_creates_new_additional_role(env) -> None:
    session, source, holder = _two_tutors_with_content(env)
    sem1 = _semester_id(env, session, 0)
    _add_course(env, holder["id"], sem1, "BRA101", students=1)
    other = _new_tutor(env, "Delta", "delta@demo.test").json()
    _add_course(env, other["id"], sem1, "DEL101", students=1)

    first = env.client.post(
        f"/api/admin/tutors/{source['id']}/transfer", headers=env.h, json={"to_tutor_id": holder["id"]}
    ).json()
    # Same holder again is refused
    assert env.client.post(
        f"/api/admin/transfers/{first['id']}/reassign", headers=env.h, json={"to_tutor_id": holder["id"]}
    ).status_code == 409
    second = env.client.post(
        f"/api/admin/transfers/{first['id']}/reassign", headers=env.h, json={"to_tutor_id": other["id"]}
    ).json()
    assert second["mode"] == "ADDITIONAL_ROLE" and second["active"] is True
    active = env.client.get("/api/admin/transfers?active=true", headers=env.h).json()
    assert active["total"] == 1 and active["items"][0]["holder_name"] == "Delta"
    ended = env.client.get("/api/admin/transfers?active=false", headers=env.h).json()
    assert ended["total"] == 1


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------


def test_student_search_edit_and_delete_rules(env) -> None:
    session = _new_session(env)
    tutor = _new_tutor(env).json()
    course_id = _add_course(env, tutor["id"], _semester_id(env, session), "CSC101", students=3, exams=1)

    found = env.client.get("/api/admin/students?q=CSC101/002", headers=env.h).json()
    assert found["total"] == 1
    student_id = found["items"][0]["id"]
    assert found["items"][0]["courses_enrolled"] == 1
    assert env.client.get("/api/admin/students?page_size=2", headers=env.h).json()["pages"] == 2

    # Correct the matric: normalised to upper-case and trimmed
    fixed = env.client.patch(
        f"/api/admin/students/{student_id}",
        headers=env.h,
        json={"matric_number": "  csc101/777 ", "surname": "Okoye", "level": 200},
    )
    assert fixed.status_code == 200
    assert fixed.json()["matric_number"] == "CSC101/777" and fixed.json()["level"] == 200

    # Duplicate matric rejected; empty rejected; bad level rejected
    dup = env.client.patch(
        f"/api/admin/students/{student_id}", headers=env.h, json={"matric_number": "csc101/001"}
    )
    assert dup.status_code == 409
    assert env.client.patch(
        f"/api/admin/students/{student_id}", headers=env.h, json={"matric_number": "   "}
    ).status_code == 400
    assert env.client.patch(
        f"/api/admin/students/{student_id}", headers=env.h, json={"level": 150}
    ).status_code == 400
    cleared = env.client.patch(f"/api/admin/students/{student_id}", headers=env.h, json={"level": None})
    assert cleared.status_code == 200 and cleared.json()["level"] is None
    assert env.client.patch("/api/admin/students/9999", headers=env.h, json={"surname": "x"}).status_code == 404

    # A student with an exam attempt needs force=true to be deleted
    with env.app.state.session_factory() as db:
        exam_id = db.scalars(select(Exam.id).where(Exam.course_id == course_id)).one()
        db.add(ExamAttempt(exam_id=exam_id, student_id=student_id, status="SUBMITTED", remaining_seconds=0))
        db.commit()
    blocked = env.client.delete(f"/api/admin/students/{student_id}", headers=env.h)
    assert blocked.status_code == 409
    forced = env.client.delete(f"/api/admin/students/{student_id}?force=true", headers=env.h)
    assert forced.status_code == 200
    with env.app.state.session_factory() as db:
        assert db.get(Student, student_id) is None
        assert db.scalar(select(ExamAttempt.id).where(ExamAttempt.student_id == student_id)) is None

    # A student without attempts is deleted directly and enrolments go with them
    other = env.client.get("/api/admin/students?q=CSC101/003", headers=env.h).json()["items"][0]
    assert env.client.delete(f"/api/admin/students/{other['id']}", headers=env.h).status_code == 200
    with env.app.state.session_factory() as db:
        assert db.scalar(select(Enrollment.student_id).where(Enrollment.student_id == other["id"])) is None


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def test_every_change_writes_an_audit_entry(env) -> None:
    session = _new_session(env)
    sem = _semester_id(env, session)
    tutor = _new_tutor(env).json()
    other = _new_tutor(env, "Two", "t2@demo.test").json()
    env.client.post(f"/api/admin/semesters/{sem}/tutors", headers=env.h, json={"tutor_id": tutor["id"]})
    env.client.patch(f"/api/admin/tutors/{tutor['id']}", headers=env.h, json={"full_name": "Renamed"})
    env.client.post(f"/api/admin/tutors/{tutor['id']}/reset-password", headers=env.h, json={"generate": True})
    env.client.patch(f"/api/admin/sessions/{session['id']}", headers=env.h, json={"name": "2025-26"})
    _add_course(env, tutor["id"], sem, "CSC101", students=1)
    env.client.post(
        f"/api/admin/tutors/{tutor['id']}/transfer", headers=env.h, json={"to_tutor_id": other["id"]}
    )
    env.client.patch(f"/api/admin/tutors/{other['id']}", headers=env.h, json={"status": "SUSPENDED"})
    env.client.post(f"/api/admin/tutors/{other['id']}/archive", headers=env.h)
    env.client.post(f"/api/admin/tutors/{other['id']}/restore", headers=env.h)
    student = env.client.get("/api/admin/students", headers=env.h).json()["items"][0]
    env.client.patch(f"/api/admin/students/{student['id']}", headers=env.h, json={"surname": "Z"})
    env.client.delete(f"/api/admin/students/{student['id']}", headers=env.h)
    env.client.delete(f"/api/admin/tutors/{tutor['id']}", headers=env.h)
    env.client.delete(f"/api/admin/semesters/{sem}/tutors/{tutor['id']}", headers=env.h)

    actions = set(_audit_actions(env))
    expected = {
        "SESSION_CREATED",
        "SESSION_RENAMED",
        "TUTOR_CREATED",
        "TUTOR_ASSIGNED",
        "TUTOR_EDITED",
        "TUTOR_PASSWORD_RESET",
        "TUTOR_TRANSFERRED",
        "TUTOR_ARCHIVED",
        "TUTOR_RESTORED",
        "STUDENT_CORRECTED",
        "STUDENT_DELETED",
        "TUTOR_DELETED",
    }
    assert expected <= actions
    with env.app.state.session_factory() as db:
        entry = db.scalars(select(AuditLog).where(AuditLog.action == "TUTOR_CREATED")).first()
        assert entry.user_id is not None and entry.ip is not None
