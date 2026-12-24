"""Phase 3A tests: Tutor portal server API (scope, semesters, courses, exams, questions, students, results, profile)."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
import pytest
from sqlalchemy import select

from server.app.config import Settings
from server.app.main import create_app
from server.app.models import ExamAttempt, Student, User


ROOT_DIR = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = "admin@demo.test"
ADMIN_PASSWORD = "AdminPass123"
TUTOR_A_EMAIL = "tutor.ada@demo.test"
TUTOR_B_EMAIL = "tutor.bola@demo.test"
TUTOR_C_EMAIL = "tutor.chidi@demo.test"
TUTOR_PASSWORD = "TutorPass123"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=ROOT_DIR,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{(tmp_path / 'phase3a.sqlite3').as_posix()}",
        jwt_secret=None,
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return _headers(res.json()["access_token"])


def _make_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        res = client.post(
            "/api/setup",
            data={
                "primary_colour": "#1d4ed8",
                "accent_colour": "#ffffff",
                "admin_full_name": "Admin Tester",
                "admin_email": ADMIN_EMAIL,
                "admin_password": ADMIN_PASSWORD,
            },
        )
        assert res.status_code == 201
        admin_h = _login(client, ADMIN_EMAIL, ADMIN_PASSWORD)

        sess = client.post("/api/admin/sessions", json={"name": "2025/2026"}, headers=admin_h).json()
        sem1_id = next(s["id"] for s in sess["semesters"] if s["name"] == "First Semester")
        sem2_id = next(s["id"] for s in sess["semesters"] if s["name"] == "Second Semester")

        sess_unassigned = client.post(
            "/api/admin/sessions", json={"name": "2026/2027"}, headers=admin_h
        ).json()
        sem_unassigned_id = sess_unassigned["semesters"][0]["id"]

        tutors = {}
        for key, name, email in [
            ("a", "Ada Tutor", TUTOR_A_EMAIL),
            ("b", "Bola Tutor", TUTOR_B_EMAIL),
            ("c", "Chidi Tutor", TUTOR_C_EMAIL),
        ]:
            t = client.post(
                "/api/admin/tutors",
                json={
                    "full_name": name,
                    "email": email,
                    "password": TUTOR_PASSWORD,
                    "department": "Computer Science",
                    "phone": "08000000001",
                },
                headers=admin_h,
            ).json()
            for sid in (sem1_id, sem2_id):
                client.post(
                    f"/api/admin/semesters/{sid}/tutors",
                    json={"tutor_id": t["id"]},
                    headers=admin_h,
                )
            tutors[key] = SimpleNamespace(
                id=t["id"],
                email=email,
                h=_login(client, email, TUTOR_PASSWORD),
            )

        yield SimpleNamespace(
            app=app,
            client=client,
            admin_h=admin_h,
            sem1_id=sem1_id,
            sem2_id=sem2_id,
            sem_unassigned_id=sem_unassigned_id,
            tutors=tutors,
        )


def test_dashboard_semester_separation_and_remembered_choice(env):
    ta = env.tutors["a"]

    # Admin cannot access tutor endpoints
    assert env.client.get("/api/tutor/dashboard", headers=env.admin_h).status_code == 403

    # Unassigned semester is rejected
    assert (
        env.client.get(
            f"/api/tutor/dashboard?semester_id={env.sem_unassigned_id}", headers=ta.h
        ).status_code
        == 403
    )

    # Create a course in First semester and another in Second semester
    c1 = env.client.post(
        "/api/tutor/courses",
        json={
            "code": "CSC101",
            "title": "Intro to Computing",
            "department": "Computer Science",
            "semester_id": env.sem1_id,
        },
        headers=ta.h,
    )
    assert c1.status_code == 201, c1.text

    c2 = env.client.post(
        "/api/tutor/courses",
        json={
            "code": "CSC102",
            "title": "Data Structures",
            "department": "Computer Science",
            "semester_id": env.sem2_id,
        },
        headers=ta.h,
    )
    assert c2.status_code == 201, c2.text

    # Select sem1 explicitly -> remembered
    d1 = env.client.get(f"/api/tutor/dashboard?semester_id={env.sem1_id}", headers=ta.h).json()
    assert d1["selected_semester_id"] == env.sem1_id
    assert [c["code"] for c in d1["courses"]] == ["CSC101"]

    # Select sem2 explicitly -> remembered
    d2 = env.client.get(f"/api/tutor/dashboard?semester_id={env.sem2_id}", headers=ta.h).json()
    assert d2["selected_semester_id"] == env.sem2_id
    assert [c["code"] for c in d2["courses"]] == ["CSC102"]

    # Calling dashboard without semester_id returns remembered sem2
    d_rem = env.client.get("/api/tutor/dashboard", headers=ta.h).json()
    assert d_rem["selected_semester_id"] == env.sem2_id
    assert [c["code"] for c in d_rem["courses"]] == ["CSC102"]


def test_courses_crud_registration_toggle_and_tutor_isolation(env):
    ta = env.tutors["a"]
    tb = env.tutors["b"]

    c = env.client.post(
        "/api/tutor/courses",
        json={
            "code": "csc201",
            "title": "Algorithms",
            "department": "Computer Science",
            "semester_id": env.sem1_id,
        },
        headers=ta.h,
    ).json()
    assert c["code"] == "CSC201"
    assert c["registration_open"] is False

    # Toggle registration open
    toggled = env.client.patch(
        f"/api/tutor/courses/{c['id']}/registration",
        json={"registration_open": True},
        headers=ta.h,
    ).json()
    assert toggled["registration_open"] is True

    # Tutor B cannot see or modify Tutor A's course
    b_courses = env.client.get(
        f"/api/tutor/courses?semester_id={env.sem1_id}", headers=tb.h
    ).json()
    assert b_courses["items"] == []
    assert (
        env.client.patch(
            f"/api/tutor/courses/{c['id']}/registration",
            json={"registration_open": False},
            headers=tb.h,
        ).status_code
        == 404
    )
    assert env.client.delete(f"/api/tutor/courses/{c['id']}", headers=tb.h).status_code == 404

    # Tutor A deletes own course
    assert env.client.delete(f"/api/tutor/courses/{c['id']}", headers=ta.h).status_code == 200
    after = env.client.get(f"/api/tutor/courses?semester_id={env.sem1_id}", headers=ta.h).json()
    assert after["items"] == []


def test_additional_role_access_and_isolation(env):
    ta = env.tutors["a"]
    tb = env.tutors["b"]
    tc = env.tutors["c"]

    # Both Tutor A and Tutor B have courses so transfer uses ADDITIONAL_ROLE
    env.client.post(
        "/api/tutor/courses",
        json={"code": "CSC101", "title": "Course A", "semester_id": env.sem1_id},
        headers=ta.h,
    )
    course_b = env.client.post(
        "/api/tutor/courses",
        json={"code": "MTH101", "title": "Calculus", "semester_id": env.sem1_id},
        headers=tb.h,
    ).json()

    tr = env.client.post(
        f"/api/admin/tutors/{tb.id}/transfer",
        json={"to_tutor_id": ta.id},
        headers=env.admin_h,
    )
    assert tr.status_code == 201
    assert tr.json()["mode"] == "ADDITIONAL_ROLE"

    # Tutor A sees Additional Role box on dashboard
    dash = env.client.get(f"/api/tutor/dashboard?semester_id={env.sem1_id}", headers=ta.h).json()
    assert len(dash["additional_roles"]) == 1
    assert dash["additional_roles"][0]["account_id"] == tb.id

    # Tutor A can view and manage Tutor B's courses via account_id
    b_dash = env.client.get(
        f"/api/tutor/dashboard?semester_id={env.sem1_id}&account_id={tb.id}",
        headers=ta.h,
    ).json()
    assert b_dash["working_as"]["is_additional_role"] is True
    assert [c["id"] for c in b_dash["courses"]] == [course_b["id"]]

    # Tutor C cannot access Tutor B's account
    assert (
        env.client.get(
            f"/api/tutor/dashboard?semester_id={env.sem1_id}&account_id={tb.id}",
            headers=tc.h,
        ).status_code
        == 403
    )


def test_exams_crud_activate_and_edit_blocked_in_session(env):
    ta = env.tutors["a"]
    tb = env.tutors["b"]
    course = env.client.post(
        "/api/tutor/courses",
        json={"code": "CSC301", "title": "Operating Systems", "semester_id": env.sem1_id},
        headers=ta.h,
    ).json()

    exam = env.client.post(
        "/api/tutor/exams",
        json={
            "course_id": course["id"],
            "title": "Mid-Term Test",
            "type": "Quiz",
            "duration_minutes": 45,
            "total_marks": 30,
            "pass_mark": 15,
            "instructions": "Answer all questions.",
            "show_count": 20,
            "shuffle_questions": True,
            "shuffle_options": False,
            "allow_review": True,
        },
        headers=ta.h,
    ).json()
    assert exam["status"] == "INACTIVE"
    assert exam["type"] == "Quiz"

    # Activate & deactivate
    act = env.client.post(f"/api/tutor/exams/{exam['id']}/activate", headers=ta.h).json()
    assert act["status"] == "ACTIVE"

    # Tutor B cannot edit or delete Tutor A's exam
    assert (
        env.client.post(f"/api/tutor/exams/{exam['id']}/deactivate", headers=tb.h).status_code
        == 404
    )

    # Seed an IN_PROGRESS attempt directly -> edit must be blocked
    with env.app.state.session_factory() as db:
        stu = Student(
            matric_number="CSC/2025/900",
            surname="Demo",
            other_names="Student",
            department="Computer Science",
            level=300,
        )
        db.add(stu)
        db.flush()
        attempt = ExamAttempt(
            exam_id=exam["id"],
            student_id=stu.id,
            status="IN_PROGRESS",
            remaining_seconds=1200,
        )
        db.add(attempt)
        db.commit()
        attempt_id = attempt.id

    blocked = env.client.put(
        f"/api/tutor/exams/{exam['id']}",
        json={
            "title": "Mid-Term Updated",
            "type": "Quiz",
            "duration_minutes": 60,
            "total_marks": 30,
            "pass_mark": 15,
        },
        headers=ta.h,
    )
    assert blocked.status_code == 409
    assert "in session" in blocked.json()["detail"].lower()

    # Once submitted, edit succeeds
    with env.app.state.session_factory() as db:
        att = db.get(ExamAttempt, attempt_id)
        att.status = "SUBMITTED"
        db.commit()

    updated = env.client.put(
        f"/api/tutor/exams/{exam['id']}",
        json={
            "title": "Mid-Term Updated",
            "type": "Quiz",
            "duration_minutes": 60,
            "total_marks": 30,
            "pass_mark": 15,
        },
        headers=ta.h,
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Mid-Term Updated"


def test_questions_crud_excel_txt_and_bulk(env):
    ta = env.tutors["a"]
    course = env.client.post(
        "/api/tutor/courses",
        json={"code": "CSC202", "title": "Databases", "semester_id": env.sem1_id},
        headers=ta.h,
    ).json()
    exam = env.client.post(
        "/api/tutor/exams",
        json={
            "course_id": course["id"],
            "title": "Quiz 1",
            "type": "Quiz",
            "duration_minutes": 20,
            "total_marks": 10,
            "pass_mark": 5,
        },
        headers=ta.h,
    ).json()

    # Add, edit, delete
    q1 = env.client.post(
        f"/api/tutor/exams/{exam['id']}/questions",
        json={
            "type": "MULTIPLE_CHOICE",
            "text": "Which SQL keyword retrieves rows?",
            "option_a": "GET",
            "option_b": "SELECT",
            "option_c": "FETCH",
            "option_d": "PULL",
            "correct_option": "B",
            "marks": 2,
        },
        headers=ta.h,
    ).json()
    q1_edit = env.client.put(
        f"/api/tutor/questions/{q1['id']}",
        json={
            "type": "MULTIPLE_CHOICE",
            "text": "Which SQL keyword retrieves data?",
            "option_a": "GET",
            "option_b": "SELECT",
            "option_c": "FETCH",
            "option_d": "PULL",
            "correct_option": "B",
            "marks": 3,
        },
        headers=ta.h,
    ).json()
    assert q1_edit["marks"] == 3.0

    # Template download
    tpl = env.client.get("/api/tutor/questions/template.xlsx", headers=ta.h)
    assert tpl.status_code == 200
    wb_tpl = load_workbook(BytesIO(tpl.content))
    assert wb_tpl.active.cell(1, 1).value == "Question Text"

    # Excel upload
    xlsx_bytes = _make_xlsx(
        {
            "Questions": [
                [
                    "Question Text",
                    "Type",
                    "Option A",
                    "Option B",
                    "Option C",
                    "Option D",
                    "Correct Answer",
                    "Marks",
                ],
                ["Primary keys must be unique.", "TRUE_FALSE", "True", "False", "", "", "A", 2],
            ]
        }
    )
    up_xlsx = env.client.post(
        f"/api/tutor/exams/{exam['id']}/questions/upload-excel",
        files={"file": ("questions.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=ta.h,
    )
    assert up_xlsx.status_code == 200
    assert up_xlsx.json()["created"] == 1

    # TXT upload & Bulk Create
    txt_block = (
        "TYPE: MULTIPLE_CHOICE\n"
        "QUESTION: What is 2 + 2?\n"
        "A: 3\n"
        "B: 4\n"
        "C: 5\n"
        "D: 6\n"
        "ANSWER: B\n"
        "MARKS: 1\n\n"
        "TYPE: TRUE_FALSE\n"
        "QUESTION: Python is a programming language.\n"
        "A: True\n"
        "B: False\n"
        "ANSWER: A\n"
        "MARKS: 1\n"
    )
    up_txt = env.client.post(
        f"/api/tutor/exams/{exam['id']}/questions/upload-txt",
        files={"file": ("qs.txt", txt_block.encode("utf-8"), "text/plain")},
        headers=ta.h,
    )
    assert up_txt.status_code == 200
    assert up_txt.json()["created"] == 2

    bulk = env.client.post(
        f"/api/tutor/exams/{exam['id']}/questions/bulk",
        json={"text": txt_block},
        headers=ta.h,
    )
    assert bulk.status_code == 200
    assert bulk.json()["created"] == 2

    listed = env.client.get(f"/api/tutor/exams/{exam['id']}/questions", headers=ta.h).json()
    assert listed["total_questions"] == 6
    assert listed["total_marks"] == 9.0

    # Delete one question
    assert env.client.delete(f"/api/tutor/questions/{q1['id']}", headers=ta.h).status_code == 200


def test_students_template_upload_duplicate_skip_filter_and_deletes(env):
    ta = env.tutors["a"]
    course = env.client.post(
        "/api/tutor/courses",
        json={"code": "CSC401", "title": "Software Engineering", "semester_id": env.sem1_id},
        headers=ta.h,
    ).json()

    # Download template -> Students (header + 3 sample rows) & Instructions sheet
    tpl = env.client.get("/api/tutor/students/template.xlsx", headers=ta.h)
    assert tpl.status_code == 200
    wb = load_workbook(BytesIO(tpl.content))
    assert "Students" in wb.sheetnames
    assert "Instructions" in wb.sheetnames
    assert wb["Students"].max_row == 4

    # Upload with mixed-format matrics & duplicate inside file
    xlsx_bytes = _make_xlsx(
        {
            "Students": [
                ["Matric Number", "Full Name", "Department", "Level"],
                ["  sci-25/001x ", "Adaobi Okafor", "Computer Science", 200],
                ["ENG/2025/002", "Tunde Balogun", "Engineering", 300],
                ["SCI-25/001X", "Adaobi Duplicate", "Computer Science", 200],
            ]
        }
    )
    up1 = env.client.post(
        f"/api/tutor/courses/{course['id']}/students/upload-excel",
        data={"skip_duplicates": "true"},
        files={"file": ("students.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=ta.h,
    )
    assert up1.status_code == 200
    assert up1.json() == {"added": 2, "skipped": 1, "departments_added": ["Engineering"]}

    # Re-uploading with skip_duplicates=false fails with 409
    up2 = env.client.post(
        f"/api/tutor/courses/{course['id']}/students/upload-excel",
        data={"skip_duplicates": "false"},
        files={"file": ("students.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=ta.h,
    )
    assert up2.status_code == 409

    # List, search, level filter, counters
    listed = env.client.get(
        f"/api/tutor/courses/{course['id']}/students?level=200&search=adaobi",
        headers=ta.h,
    ).json()
    assert listed["total_count"] == 2
    assert listed["filtered_count"] == 1
    assert listed["level_counts"]["200"] == 1
    assert listed["level_counts"]["300"] == 1
    s1 = listed["items"][0]
    assert s1["matric_number"] == "SCI-25/001X"

    # Edit student
    edited = env.client.put(
        f"/api/tutor/courses/{course['id']}/students/{s1['id']}",
        json={
            "matric_number": " sci-25/001y ",
            "full_name": "Adaobi Nwosu",
            "department": "Computer Science",
            "level": 400,
        },
        headers=ta.h,
    ).json()
    assert edited["matric_number"] == "SCI-25/001Y"
    assert edited["level"] == 400

    # Remove single student (enrollment removed, global Student preserved)
    assert (
        env.client.delete(
            f"/api/tutor/courses/{course['id']}/students/{s1['id']}", headers=ta.h
        ).status_code
        == 200
    )
    with env.app.state.session_factory() as db:
        assert db.scalar(select(Student).where(Student.id == s1["id"])) is not None

    # Add 2 more students, bulk delete 1, then delete all
    xlsx_more = _make_xlsx(
        {
            "Students": [
                ["Matric Number", "Full Name", "Department", "Level"],
                ["CSC/2025/010", "Zainab Musa", "Computer Science", 100],
                ["CSC/2025/011", "Ibrahim Bello", "Computer Science", 100],
            ]
        }
    )
    env.client.post(
        f"/api/tutor/courses/{course['id']}/students/upload-excel",
        data={"skip_duplicates": "true"},
        files={"file": ("more.xlsx", xlsx_more, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=ta.h,
    )
    all_now = env.client.get(f"/api/tutor/courses/{course['id']}/students", headers=ta.h).json()
    assert all_now["total_count"] == 3

    bulk_del = env.client.post(
        f"/api/tutor/courses/{course['id']}/students/bulk-delete",
        json={"student_ids": [all_now["items"][0]["id"]]},
        headers=ta.h,
    )
    assert bulk_del.json()["removed"] == 1

    del_all = env.client.delete(f"/api/tutor/courses/{course['id']}/students", headers=ta.h)
    assert del_all.json()["removed"] == 2


def test_results_summary_and_absentees_last_exports(env):
    ta = env.tutors["a"]
    course = env.client.post(
        "/api/tutor/courses",
        json={"code": "CSC501", "title": "Compilers", "semester_id": env.sem1_id},
        headers=ta.h,
    ).json()
    exam1 = env.client.post(
        "/api/tutor/exams",
        json={
            "course_id": course["id"],
            "title": "CA Test",
            "type": "CA",
            "duration_minutes": 30,
            "total_marks": 40,
            "pass_mark": 20,
        },
        headers=ta.h,
    ).json()
    exam2 = env.client.post(
        "/api/tutor/exams",
        json={
            "course_id": course["id"],
            "title": "Final Exam",
            "type": "Exam",
            "duration_minutes": 60,
            "total_marks": 60,
            "pass_mark": 30,
        },
        headers=ta.h,
    ).json()

    xlsx_stu = _make_xlsx(
        {
            "Students": [
                ["Matric Number", "Full Name", "Department", "Level"],
                ["CSC/2025/001", "Adaobi Okafor", "Computer Science", 500],
                ["CSC/2025/002", "Bola Adeyemi", "Computer Science", 500],
                ["CSC/2025/003", "Chidi Eze", "Computer Science", 500],
            ]
        }
    )
    env.client.post(
        f"/api/tutor/courses/{course['id']}/students/upload-excel",
        data={"skip_duplicates": "true"},
        files={"file": ("s.xlsx", xlsx_stu, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=ta.h,
    )
    students = {
        s["matric_number"]: s["id"]
        for s in env.client.get(f"/api/tutor/courses/{course['id']}/students", headers=ta.h).json()[
            "items"
        ]
    }

    # Student 1 (001) is absent; 002 passes; 003 fails
    with env.app.state.session_factory() as db:
        db.add(
            ExamAttempt(
                exam_id=exam1["id"],
                student_id=students["CSC/2025/002"],
                status="SUBMITTED",
                remaining_seconds=0,
                score=32.0,
                percentage=80.0,
                grade="A",
                submitted_at=datetime.now(timezone.utc),
            )
        )
        db.add(
            ExamAttempt(
                exam_id=exam1["id"],
                student_id=students["CSC/2025/003"],
                status="AUTO_SUBMITTED",
                remaining_seconds=0,
                score=12.0,
                percentage=30.0,
                grade="F",
                submitted_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

    res = env.client.get(f"/api/tutor/exams/{exam1['id']}/results", headers=ta.h).json()
    assert res["summary"] == {
        "total_students": 3,
        "passed": 1,
        "failed": 1,
        "average_score": 22.0,
        "pass_rate": 50.0,
        "took_exam": 2,
        "did_not_take_exam": 1,
    }
    # Absentees come last even though 001 sorts before 002 alphabetically
    assert [r["matric_number"] for r in res["items"]] == [
        "CSC/2025/002",
        "CSC/2025/003",
        "CSC/2025/001",
    ]
    assert res["items"][-1]["result"] == "ABSENT"

    # Export This Exam (v1.3 Fix 3 layout: Results + Summary, 11 columns starting at row 2)
    exp_one = env.client.get(f"/api/tutor/exams/{exam1['id']}/results/export", headers=ta.h)
    assert exp_one.status_code == 200
    wb_one = load_workbook(BytesIO(exp_one.content))
    assert wb_one.sheetnames == ["Results", "Summary"]
    ws_one = wb_one["Results"]
    rows_one = list(ws_one.iter_rows(min_row=2, values_only=True))
    assert [r[1] for r in rows_one] == ["CSC/2025/002", "CSC/2025/003", "CSC/2025/001"]
    assert rows_one[-1][9] == "ABSENT"

    # Export Selected Students (001 absent + 002 present -> 002 first, 001 last)
    exp_sel = env.client.get(
        f"/api/tutor/exams/{exam1['id']}/results/export"
        f"?student_ids={students['CSC/2025/001']}&student_ids={students['CSC/2025/002']}",
        headers=ta.h,
    )
    assert exp_sel.status_code == 200
    wb_sel = load_workbook(BytesIO(exp_sel.content))
    assert wb_sel.sheetnames == ["Results", "Summary"]
    rows_sel = list(wb_sel["Results"].iter_rows(min_row=2, values_only=True))
    assert [r[1] for r in rows_sel] == ["CSC/2025/002", "CSC/2025/001"]
    assert rows_sel[-1][9] == "ABSENT"

    # Export All Exams in Course (one file)
    exp_all = env.client.get(f"/api/tutor/courses/{course['id']}/results/export", headers=ta.h)
    assert exp_all.status_code == 200
    wb_all = load_workbook(BytesIO(exp_all.content))
    assert wb_all.sheetnames == ["CA Test", "Final Exam", "Combined", "Summary"]
    assert exam2["title"] == "Final Exam"


def test_tutor_profile_and_change_password(env):
    ta = env.tutors["a"]

    prof = env.client.get("/api/tutor/profile", headers=ta.h).json()
    assert prof["email"] == TUTOR_A_EMAIL

    upd = env.client.put(
        "/api/tutor/profile",
        json={
            "full_name": "Adaobi Tutor",
            "email": "adaobi.updated@demo.test",
            "department": "Software Engineering",
            "phone": "08099999999",
        },
        headers=ta.h,
    )
    assert upd.status_code == 200
    assert upd.json()["full_name"] == "Adaobi Tutor"
    assert upd.json()["phone"] == "08099999999"
    # Email and department are read-only for tutors (v1.3 Fix 1)
    assert upd.json()["email"] == TUTOR_A_EMAIL
    assert upd.json()["department"] == "Computer Science"

    # Too short (< 9 chars) fails
    short_pw = env.client.post(
        "/api/tutor/change-password",
        json={
            "current_password": TUTOR_PASSWORD,
            "new_password": "short",
            "confirm_password": "short",
        },
        headers=ta.h,
    )
    assert short_pw.status_code == 400

    # Mismatch fails
    mismatch = env.client.post(
        "/api/tutor/change-password",
        json={
            "current_password": TUTOR_PASSWORD,
            "new_password": "NewTutorPass123",
            "confirm_password": "DifferentPass123",
        },
        headers=ta.h,
    )
    assert mismatch.status_code == 400

    # Valid change succeeds and works for login
    ok = env.client.post(
        "/api/tutor/change-password",
        json={
            "current_password": TUTOR_PASSWORD,
            "new_password": "NewTutorPass123",
            "confirm_password": "NewTutorPass123",
        },
        headers=ta.h,
    )
    assert ok.status_code == 200
    assert ok.json()["changed"] is True

    _login(env.client, TUTOR_A_EMAIL, "NewTutorPass123")
