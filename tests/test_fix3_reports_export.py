"""Fix 3 (v1.3) targeted tests: Admin Reports API/Excel and new Results Export layout."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import json
import re

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from server.app.config import Settings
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
)
from server.app.results_export import (
    RESULT_COLUMNS,
    build_export_filename,
)


ROOT_DIR = Path(__file__).resolve().parents[1]

EXPECTED_SUMMARY_METRICS = [
    "Exam Title",
    "Exam Type",
    "Course",
    "Total Students Enrolled",
    "Students Passed",
    "Students Failed",
    "Pass Rate (%)",
    "Average Score",
    "Highest Score",
    "Lowest Score",
    "Total Marks",
    "Pass Mark",
]


def _make_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "data" / "cbt.sqlite3"
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=ROOT_DIR,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
    )


def _setup_admin(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/setup",
        data={
            "institution_name": "Demo Poly",
            "admin_full_name": "Admin Demo",
            "admin_email": "admin@demo.edu",
            "admin_password": "AdminPassword123",
        },
    )
    assert r.status_code == 201, r.text
    login = client.post(
        "/api/auth/staff-login",
        json={"email": "admin@demo.edu", "password": "AdminPassword123"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _login_staff(client: TestClient, email: str, password: str) -> dict[str, str]:
    login = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _seed_sample_data(app, admin_headers, client):
    """Create 1 tutor, 1 session/2 semesters, 2 courses (1 unclaimed), 3 exams, 4 fake students."""
    t_res = client.post(
        "/api/admin/tutors",
        headers=admin_headers,
        json={
            "full_name": "Fake Tutor",
            "email": "tutor@demo.edu",
            "password": "TutorPassword123",
            "department": "Computer Science",
        },
    )
    assert t_res.status_code == 201, t_res.text
    tutor_id = t_res.json()["id"]

    sess_res = client.post(
        "/api/admin/sessions",
        headers=admin_headers,
        json={"name": "2025/2026"},
    )
    assert sess_res.status_code == 201, sess_res.text
    sess_id = sess_res.json()["id"]
    sem1_id = sess_res.json()["semesters"][0]["id"]
    sem2_id = sess_res.json()["semesters"][1]["id"]

    assign = client.post(
        f"/api/admin/semesters/{sem1_id}/tutors",
        headers=admin_headers,
        json={"tutor_id": tutor_id},
    )
    assert assign.status_code == 201, assign.text

    with app.state.session_factory() as db:
        # Claimed course with Windows-forbidden chars in title to test filename sanitization
        course1 = Course(
            semester_id=sem1_id,
            tutor_id=tutor_id,
            code="CSC 101",
            code_norm="CSC 101",
            title="Intro: Computing/Basics",
            department="Computer Science",
            registration_open=True,
        )
        # Unclaimed course in second semester
        course2 = Course(
            semester_id=sem2_id,
            tutor_id=None,
            code="MTH 102",
            code_norm="MTH 102",
            title="Linear Algebra",
            department="Mathematics",
            registration_open=False,
        )
        db.add_all([course1, course2])
        db.flush()

        # Students (fake only)
        students = [
            Student(matric_number="FA/001", surname="Ada", other_names="One", department="CS", level=100),
            Student(matric_number="FA/002", surname="Ben", other_names="Two", department="CS", level=100),
            Student(matric_number="FA/003", surname="Chidi", other_names="Three", department="CS", level=100),
            Student(matric_number="FA/004", surname="Dami", other_names="Four", department="CS", level=100),
        ]
        db.add_all(students)
        db.flush()

        for s in students:
            db.add(Enrollment(student_id=s.id, course_id=course1.id))
        db.add(Enrollment(student_id=students[0].id, course_id=course2.id))

        # CA exam (pass mark 12/20 = 60%, so score 10/20 is 50% -> grade C but Passed=No!)
        ca_exam = Exam(
            course_id=course1.id,
            title="Continuous Assessment 1 - Very Long Title Exceeding Limit",
            type="CA",
            duration_minutes=30,
            total_marks=20,
            pass_mark=12,
            status="ACTIVE",
        )
        # Final Exam (30 marks, pass mark 15)
        final_exam = Exam(
            course_id=course1.id,
            title="Main Final Exam",
            type="Exam",
            duration_minutes=60,
            total_marks=30,
            pass_mark=15,
            status="ACTIVE",
        )
        # Unheld assessment on unclaimed course
        unheld_exam = Exam(
            course_id=course2.id,
            title="Quiz 1",
            type="Quiz",
            duration_minutes=15,
            total_marks=10,
            pass_mark=5,
            status="INACTIVE",
        )
        db.add_all([ca_exam, final_exam, unheld_exam])
        db.flush()

        # Secret question text that must NEVER appear in Admin reports
        db.add(
            Question(
                exam_id=ca_exam.id,
                type="MULTIPLE_CHOICE",
                text="SECRET_QUESTION_SHOULD_NOT_LEAK",
                option_a="1",
                option_b="2",
                option_c="3",
                option_d="4",
                correct_option="B",
                marks=1,
            )
        )

        # Attempts for CA:
        # s0: score 16 (submitted earlier) -> Rank 1
        # s1: score 16 (submitted later) -> Rank 2 (auto_submitted)
        # s2: score 10 (submitted, grade C with default scale, Passed=No because pass_mark=12) -> Rank 3
        # s3: IN_PROGRESS (no score)
        db.add_all(
            [
                ExamAttempt(
                    exam_id=ca_exam.id,
                    student_id=students[0].id,
                    status="SUBMITTED",
                    remaining_seconds=0,
                    score=16.0,
                    percentage=80.0,
                    grade="A",
                    submitted_at=datetime(2026, 5, 1, 9, 10, tzinfo=timezone.utc),
                ),
                ExamAttempt(
                    exam_id=ca_exam.id,
                    student_id=students[1].id,
                    status="AUTO_SUBMITTED",
                    remaining_seconds=0,
                    score=16.0,
                    percentage=80.0,
                    grade="A",
                    submitted_at=datetime(2026, 5, 1, 9, 20, tzinfo=timezone.utc),
                ),
                ExamAttempt(
                    exam_id=ca_exam.id,
                    student_id=students[2].id,
                    status="SUBMITTED",
                    remaining_seconds=0,
                    score=10.0,
                    percentage=50.0,
                    grade="C",
                    submitted_at=datetime(2026, 5, 1, 9, 15, tzinfo=timezone.utc),
                ),
                ExamAttempt(
                    exam_id=ca_exam.id,
                    student_id=students[3].id,
                    status="IN_PROGRESS",
                    remaining_seconds=600,
                    score=None,
                    percentage=None,
                    grade=None,
                    submitted_at=None,
                ),
            ]
        )

        # Attempts for Final Exam:
        # s0: score 24 (submitted)
        # s1: no attempt -> ABSENT
        # s2: no attempt -> ABSENT
        # s3: no attempt -> ABSENT
        db.add(
            ExamAttempt(
                exam_id=final_exam.id,
                student_id=students[0].id,
                status="SUBMITTED",
                remaining_seconds=0,
                score=24.0,
                percentage=80.0,
                grade="A",
                submitted_at=datetime(2026, 5, 10, 11, 0, tzinfo=timezone.utc),
            )
        )
        db.commit()

        return {
            "session_id": sess_id,
            "sem1_id": sem1_id,
            "sem2_id": sem2_id,
            "course1_id": course1.id,
            "course2_id": course2.id,
            "ca_exam_id": ca_exam.id,
            "final_exam_id": final_exam.id,
            "unheld_exam_id": unheld_exam.id,
            "student_ids": [s.id for s in students],
        }


def test_build_export_filename_rules():
    assert build_export_filename("CSC 101", "Intro", ["CA"]) == "CSC 101 - Intro - CA.xlsx"
    assert build_export_filename("CSC 101", "Intro", ["Quiz", "Assignment"]) == "CSC 101 - Intro - CA.xlsx"
    assert build_export_filename("CSC 101", "Intro", ["Exam"]) == "CSC 101 - Intro - EXAM.xlsx"
    assert build_export_filename("CSC 101", "Intro", ["CA", "Exam"]) == "CSC 101 - Intro - CA & EXAM.xlsx"
    cleaned = build_export_filename('CSC:101*', 'Intro/to? "Computing"<>|\\', ["CA"])
    assert not re.search(r'[<>:"/\\|?*]', cleaned)


def test_single_exam_export_and_selected_students(tmp_path: Path):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_headers = _setup_admin(client)
        ids = _seed_sample_data(app, admin_headers, client)
        tutor_headers = _login_staff(client, "tutor@demo.edu", "TutorPassword123")

        r = client.get(
            f"/api/tutor/exams/{ids['ca_exam_id']}/results/export",
            headers=tutor_headers,
        )
        assert r.status_code == 200, r.text
        cd = r.headers.get("content-disposition", "")
        assert "CSC 101 - Intro ComputingBasics - CA.xlsx" in cd

        wb = load_workbook(BytesIO(r.content))
        assert wb.sheetnames == ["Results", "Summary"]

        ws = wb["Results"]
        headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
        assert headers == RESULT_COLUMNS

        # Row 2: s0 (16, earlier)
        assert ws.cell(row=2, column=1).value == 1
        assert ws.cell(row=2, column=2).value == "FA/001"
        assert ws.cell(row=2, column=5).value == 16.0
        assert ws.cell(row=2, column=6).value == 20.0
        assert ws.cell(row=2, column=7).value == 80.0
        assert ws.cell(row=2, column=8).value == "A"
        assert ws.cell(row=2, column=9).value == "Yes"
        assert ws.cell(row=2, column=10).value == "submitted"
        assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", ws.cell(row=2, column=11).value)

        # Row 3: s1 (16, later, auto_submitted)
        assert ws.cell(row=3, column=1).value == 2
        assert ws.cell(row=3, column=2).value == "FA/002"
        assert ws.cell(row=3, column=10).value == "auto_submitted"

        # Row 4: s2 (10, grade C, Passed=No because pass_mark is 12)
        assert ws.cell(row=4, column=1).value == 3
        assert ws.cell(row=4, column=2).value == "FA/003"
        assert ws.cell(row=4, column=8).value == "C"
        assert ws.cell(row=4, column=9).value == "No"

        # Row 5: s3 (in_progress, blank rank/score/pct/grade/passed/submitted_at)
        assert ws.cell(row=5, column=1).value is None
        assert ws.cell(row=5, column=2).value == "FA/004"
        assert ws.cell(row=5, column=5).value is None
        assert ws.cell(row=5, column=10).value == "in_progress"

        # Summary sheet
        sws = wb["Summary"]
        metrics = [sws.cell(row=r_i, column=1).value for r_i in range(2, 14)]
        assert metrics == EXPECTED_SUMMARY_METRICS
        values = {sws.cell(row=r_i, column=1).value: sws.cell(row=r_i, column=2).value for r_i in range(2, 14)}
        assert values["Course"] == "CSC 101 - Intro: Computing/Basics"
        assert values["Total Students Enrolled"] == 4
        assert values["Students Passed"] == 2
        assert values["Students Failed"] == 1
        assert values["Pass Rate (%)"] == 66.67
        assert values["Average Score"] == 14.0
        assert values["Highest Score"] == 16.0
        assert values["Lowest Score"] == 10.0
        assert values["Total Marks"] == 20.0
        assert values["Pass Mark"] == 12.0

        # Export selected students (s0 + s3)
        rsel = client.get(
            f"/api/tutor/exams/{ids['ca_exam_id']}/results/export",
            params=[("student_ids", ids["student_ids"][0]), ("student_ids", ids["student_ids"][3])],
            headers=tutor_headers,
        )
        assert rsel.status_code == 200
        wb_sel = load_workbook(BytesIO(rsel.content))
        assert wb_sel.sheetnames == ["Results", "Summary"]
        assert wb_sel["Results"].max_row == 3  # header + 2 students


def test_combined_course_export_and_custom_grade_scale(tmp_path: Path):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_headers = _setup_admin(client)
        ids = _seed_sample_data(app, admin_headers, client)
        tutor_headers = _login_staff(client, "tutor@demo.edu", "TutorPassword123")

        # Update grade scale in settings so 80% is "DIST"
        with app.state.session_factory() as db:
            inst = db.execute(select(InstitutionSettings)).scalars().first()
            assert inst is not None
            inst.grade_scale_json = json.dumps(
                [{"grade": "DIST", "min_percentage": 80}, {"grade": "PASS", "min_percentage": 40}, {"grade": "FAIL", "min_percentage": 0}]
            )
            db.commit()

        r = client.get(
            f"/api/tutor/courses/{ids['course1_id']}/results/export",
            headers=tutor_headers,
        )
        assert r.status_code == 200, r.text
        cd = r.headers.get("content-disposition", "")
        assert "CSC 101 - Intro ComputingBasics - CA & EXAM.xlsx" in cd

        wb = load_workbook(BytesIO(r.content))
        assert "Combined" in wb.sheetnames
        assert "Summary" in wb.sheetnames
        assert len(wb.sheetnames) == 4  # 2 assessment sheets + Combined + Summary
        for name in wb.sheetnames:
            assert len(name) <= 31

        cws = wb["Combined"]
        headers = [cws.cell(row=1, column=c).value for c in range(1, cws.max_column + 1)]
        assert headers[:4] == ["Rank", "Matric Number", "Full Name", "Department"]
        assert "(20)" in headers[4]
        assert "(30)" in headers[5]
        assert headers[6:] == ["Total", "Out Of", "Percentage (%)", "Grade", "Passed", "Status"]

        # s0: 16 + 24 = 40 / 50 = 80% -> DIST, Passed=Yes
        assert cws.cell(row=2, column=2).value == "FA/001"
        assert cws.cell(row=2, column=7).value == 40.0
        assert cws.cell(row=2, column=8).value == 50.0
        assert cws.cell(row=2, column=9).value == 80.0
        assert cws.cell(row=2, column=10).value == "DIST"
        assert cws.cell(row=2, column=11).value == "Yes"

        # s1: 16 + ABSENT = 16 / 50 = 32% -> FAIL, Passed=No (combined pass mark = 27)
        assert cws.cell(row=3, column=2).value == "FA/002"
        assert cws.cell(row=3, column=6).value == "ABSENT"
        assert cws.cell(row=3, column=7).value == 16.0
        assert cws.cell(row=3, column=11).value == "No"

        # s3 missed everything -> last row, Status ABSENT
        assert cws.cell(row=5, column=2).value == "FA/004"
        assert cws.cell(row=5, column=1).value is None
        assert cws.cell(row=5, column=12).value == "ABSENT"


def test_admin_reports_api_and_excel_no_questions(tmp_path: Path):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        admin_headers = _setup_admin(client)
        ids = _seed_sample_data(app, admin_headers, client)
        tutor_headers = _login_staff(client, "tutor@demo.edu", "TutorPassword123")

        # Admin-only guard
        assert client.get("/api/admin/reports", headers=tutor_headers).status_code == 403
        assert client.get("/api/admin/reports/export", headers=tutor_headers).status_code == 403

        # Full report
        r = client.get("/api/admin/reports", headers=admin_headers)
        assert r.status_code == 200, r.text
        assert "SECRET_QUESTION_SHOULD_NOT_LEAK" not in r.text
        data = r.json()
        assert len(data["items"]) == 3

        by_exam = {item["exam_id"]: item for item in data["items"]}
        assert by_exam[ids["unheld_exam_id"]]["not_yet_held"] is True
        assert by_exam[ids["unheld_exam_id"]]["status_label"] == "Not yet held"
        assert by_exam[ids["unheld_exam_id"]]["tutor_name"] == "Unclaimed"

        # Totals exclude the "Not yet held" assessment (only CA + Final Exam counted)
        assert data["totals"]["assessments_held"] == 2
        assert data["totals"]["assessments_not_held"] == 1
        assert data["totals"]["enrolled"] == 8  # 4 + 4
        assert data["totals"]["took_count"] == 4  # 3 + 1
        assert data["totals"]["did_not_take_count"] == 4  # 1 + 3

        # Filter by semester 1
        r1 = client.get(f"/api/admin/reports?session_id={ids['session_id']}&semester_id={ids['sem1_id']}", headers=admin_headers)
        assert r1.status_code == 200
        assert len(r1.json()["items"]) == 2

        # Absent students for CA exam -> s3 (in_progress)
        ra = client.get(f"/api/admin/reports/absent/{ids['ca_exam_id']}", headers=admin_headers)
        assert ra.status_code == 200
        assert "SECRET_QUESTION_SHOULD_NOT_LEAK" not in ra.text
        assert ra.json()["count"] == 1
        assert ra.json()["students"][0]["matric_number"] == "FA/004"
        assert ra.json()["students"][0]["status"] == "in_progress"

        # Absent students for Final Exam -> s1, s2, s3 (ABSENT)
        rf = client.get(f"/api/admin/reports/absent/{ids['final_exam_id']}", headers=admin_headers)
        assert rf.status_code == 200
        assert rf.json()["count"] == 3
        assert all(s["status"] == "ABSENT" for s in rf.json()["students"])

        # Excel download
        rx = client.get("/api/admin/reports/export", headers=admin_headers)
        assert rx.status_code == 200
        wb = load_workbook(BytesIO(rx.content))
        ws = wb["Report"]
        assert ws.max_row >= 6
        assert any("Not yet held" in str(ws.cell(row=i, column=12).value) for i in range(1, ws.max_row + 1))
