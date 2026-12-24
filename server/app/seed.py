"""Development database seeding CLI.

Usage (requires CBT_DEV=1):
    .venv\\Scripts\\python.exe -m server.app.seed
    .venv\\Scripts\\python.exe -m server.app.seed --reset
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import sys

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from server.app.catalog_helpers import ensure_department, normalize_course_code
from server.app.config import Settings, get_settings
from server.app.db import Base, engine as default_engine, init_db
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
from server.app.security import hash_password


DEV_ADMIN_EMAIL = "admin@cbt.com"
DEV_ADMIN_PASSWORD = "123456789"
DEV_TUTOR_EMAIL = "tutor@cbt.com"
DEV_TUTOR_NAME = "Test Tutor"
DEV_TUTOR_PASSWORD = "123456789"
DEV_TUTOR2_EMAIL = "tutor2@cbt.com"
DEV_TUTOR2_NAME = "Empty Tutor"
DEV_TUTOR2_PASSWORD = "123456789"
DEV_STUDENT_MATRIC_PRIMARY = "25/ENG08/001"
DEV_STUDENT_MATRIC_SECONDARY = "00/ABC00/002"
DEV_TEST_COURSE_CODE = "TST101"
DEFAULT_SESSION_NAME = "2025/2026"


class SeedError(RuntimeError):
    """Raised when seeding is refused due to safety or environment guards."""


@dataclass(frozen=True)
class SeedSummary:
    """Counts of records created by the seed run."""

    admins: int
    tutors: int
    sessions: int
    semesters: int
    tutor_semesters: int
    courses: int
    students: int
    enrollments: int
    exams: int
    questions: int


def _database_has_data(session: Session) -> bool:
    """Check whether core tables already contain any rows."""
    checks = (
        select(func.count()).select_from(User),
        select(func.count()).select_from(AcademicSession),
        select(func.count()).select_from(Course),
        select(func.count()).select_from(Student),
        select(func.count()).select_from(Exam),
        select(func.count()).select_from(Question),
    )
    return any((session.scalar(stmt) or 0) > 0 for stmt in checks)


def _wipe_all_data(session: Session) -> None:
    """Delete all rows from application tables in foreign-key-safe order."""
    for table in reversed(Base.metadata.sorted_tables):
        if table.name == "schema_version":
            continue
        session.execute(table.delete())


def seed_database(
    *,
    reset: bool = False,
    settings: Settings | None = None,
    target_engine: Engine | None = None,
    fake_data_path: Path | None = None,
) -> SeedSummary:
    """Load tools/fake_data.json into the database in dev mode."""
    if settings is None and os.getenv("CBT_DEV", "").strip() != "1":
        raise SeedError("Refusing to seed: CBT_DEV=1 is required.")
    cfg = settings or get_settings()
    if not cfg.dev:
        raise SeedError("Refusing to seed: CBT_DEV=1 is required.")

    data_path = fake_data_path or (cfg.base_dir / "tools" / "fake_data.json")
    if not data_path.exists():
        raise SeedError(f"Fake data file not found: {data_path}")

    payload = json.loads(data_path.read_text(encoding="utf-8"))
    active_engine = target_engine or default_engine
    init_db(active_engine)

    with Session(active_engine) as session:
        if _database_has_data(session):
            if not reset:
                raise SeedError(
                    "Database already contains data. Pass --reset (with CBT_DEV=1) to wipe and reload."
                )
            _wipe_all_data(session)
            session.flush()

        existing_settings = session.scalar(select(InstitutionSettings).limit(1))
        if existing_settings is None:
            session.add(
                InstitutionSettings(
                    name="NEW HORIZONS",
                    primary_colour="#1d4ed8",
                    accent_colour="#ffffff",
                    release_secret=secrets.token_hex(32),
                    setup_complete=True,
                )
            )
        else:
            existing_settings.name = existing_settings.name or "NEW HORIZONS"
            existing_settings.primary_colour = existing_settings.primary_colour or "#1d4ed8"
            existing_settings.accent_colour = existing_settings.accent_colour or "#ffffff"
            existing_settings.setup_complete = True

        admin = User(
            role="ADMIN",
            email=DEV_ADMIN_EMAIL,
            full_name="System Admin",
            department="Administration",
            phone="555-0100",
            password_hash=hash_password(DEV_ADMIN_PASSWORD),
            password_prompt_pending=False,
            status="ACTIVE",
        )
        session.add(admin)

        tutors_by_email: dict[str, User] = {}
        tutor_hash = hash_password(DEV_TUTOR_PASSWORD)
        for item in payload["tutors"]:
            tutor = User(
                role="TUTOR",
                email=item["email"].strip().lower(),
                full_name=item["full_name"],
                department=item.get("department"),
                phone=item.get("phone"),
                password_hash=tutor_hash,
                password_prompt_pending=False,
                status=item.get("status", "ACTIVE"),
            )
            session.add(tutor)
            tutors_by_email[tutor.email] = tutor

        test_tutor = User(
            role="TUTOR",
            email=DEV_TUTOR_EMAIL,
            full_name=DEV_TUTOR_NAME,
            department="Systems Engineering",
            phone="555-0199",
            password_hash=tutor_hash,
            password_prompt_pending=False,
            status="ACTIVE",
        )
        session.add(test_tutor)
        tutors_by_email[test_tutor.email] = test_tutor

        # Second dev tutor assigned to the session/semesters with NO courses, students or exams.
        empty_tutor = User(
            role="TUTOR",
            email=DEV_TUTOR2_EMAIL,
            full_name=DEV_TUTOR2_NAME,
            department="General Studies",
            phone="555-0198",
            password_hash=hash_password(DEV_TUTOR2_PASSWORD),
            password_prompt_pending=False,
            status="ACTIVE",
        )
        session.add(empty_tutor)
        tutors_by_email[empty_tutor.email] = empty_tutor

        academic_session = AcademicSession(name=DEFAULT_SESSION_NAME)
        session.add(academic_session)
        session.flush()

        first_semester = Semester(session_id=academic_session.id, name="First")
        second_semester = Semester(session_id=academic_session.id, name="Second")
        session.add_all([first_semester, second_semester])
        session.flush()

        tutor_semester_count = 0
        for tutor in tutors_by_email.values():
            for sem in (first_semester, second_semester):
                session.add(TutorSemester(tutor_id=tutor.id, semester_id=sem.id))
                tutor_semester_count += 1

        courses_by_code: dict[str, Course] = {}
        courses_by_dept: dict[str, list[Course]] = {}
        for item in payload["courses"]:
            owner = tutors_by_email[item["tutor_email"].strip().lower()]
            code, code_norm = normalize_course_code(item["code"])
            dept_obj, _ = ensure_department(session, item.get("department"))
            course = Course(
                semester_id=first_semester.id,
                tutor_id=owner.id,
                code=code,
                code_norm=code_norm,
                title=item["title"],
                department=dept_obj.name if dept_obj is not None else None,
                registration_open=bool(item.get("registration_open", True)),
            )
            session.add(course)
            courses_by_code[course.code] = course
            if course.department:
                courses_by_dept.setdefault(course.department, []).append(course)

        test_code, test_code_norm = normalize_course_code(DEV_TEST_COURSE_CODE)
        test_dept, _ = ensure_department(session, "Systems Engineering")
        test_course = Course(
            semester_id=first_semester.id,
            tutor_id=test_tutor.id,
            code=test_code,
            code_norm=test_code_norm,
            title="Dev Testing Fundamentals",
            department=test_dept.name if test_dept is not None else "Systems Engineering",
            registration_open=True,
        )
        session.add(test_course)
        courses_by_code[test_course.code] = test_course
        session.flush()

        all_courses = list(courses_by_code.values())
        students_created: list[Student] = []
        for item in payload["students"]:
            student = Student(
                matric_number=item["matric_number"].strip().upper(),
                surname=item["surname"],
                other_names=item["other_names"],
                department=item.get("department"),
                level=item.get("level"),
            )
            session.add(student)
            students_created.append(student)

        dev_students: list[Student] = []
        existing_matrics = {s.matric_number for s in students_created}
        for matric, surname, other_names in (
            (DEV_STUDENT_MATRIC_PRIMARY, "Student", "One"),
            (DEV_STUDENT_MATRIC_SECONDARY, "Student", "Two"),
        ):
            normalised = matric.strip().upper()
            if normalised not in existing_matrics:
                dev_student = Student(
                    matric_number=normalised,
                    surname=surname,
                    other_names=other_names,
                    department="Systems Engineering",
                    level=100,
                )
                session.add(dev_student)
                students_created.append(dev_student)
                dev_students.append(dev_student)
                existing_matrics.add(normalised)
        session.flush()

        enrollment_count = 0
        dev_student_ids = {s.id for s in dev_students}
        for idx, student in enumerate(students_created):
            if student.id in dev_student_ids:
                continue
            dept_courses = courses_by_dept.get(student.department or "")
            target_course = dept_courses[0] if dept_courses else all_courses[idx % len(all_courses)]
            session.add(Enrollment(student_id=student.id, course_id=target_course.id))
            enrollment_count += 1

        # Enroll the fixed dev students plus several sample students in the Test Tutor's course.
        for dev_student in dev_students:
            session.add(Enrollment(student_id=dev_student.id, course_id=test_course.id))
            enrollment_count += 1
        for sample_student in students_created[:5]:
            if sample_student.id not in dev_student_ids:
                session.add(Enrollment(student_id=sample_student.id, course_id=test_course.id))
                enrollment_count += 1

        questions_by_course: dict[str, list[dict]] = {}
        for q_item in payload["questions"]:
            questions_by_course.setdefault(q_item["course_code"], []).append(q_item)

        questions_by_course[DEV_TEST_COURSE_CODE] = [
            {
                "type": "MULTIPLE_CHOICE",
                "text": "What is 2 + 2?",
                "option_a": "3",
                "option_b": "4",
                "option_c": "5",
                "option_d": "6",
                "correct_option": "B",
                "marks": 1,
            },
            {
                "type": "MULTIPLE_CHOICE",
                "text": "Which planet is known as the Red Planet?",
                "option_a": "Venus",
                "option_b": "Jupiter",
                "option_c": "Mars",
                "option_d": "Mercury",
                "correct_option": "C",
                "marks": 1,
            },
            {
                "type": "TRUE_FALSE",
                "text": "Water freezes at 0 degrees Celsius at standard pressure.",
                "option_a": "True",
                "option_b": "False",
                "option_c": None,
                "option_d": None,
                "correct_option": "A",
                "marks": 1,
            },
            {
                "type": "MULTIPLE_CHOICE",
                "text": "What does CPU stand for?",
                "option_a": "Central Processing Unit",
                "option_b": "Computer Personal Unit",
                "option_c": "Control Program Utility",
                "option_d": "Central Power Unit",
                "correct_option": "A",
                "marks": 1,
            },
            {
                "type": "TRUE_FALSE",
                "text": "The Earth is flat.",
                "option_a": "True",
                "option_b": "False",
                "option_c": None,
                "option_d": None,
                "correct_option": "B",
                "marks": 1,
            },
        ]

        exams_created: list[Exam] = []
        questions_created_count = 0
        for code, course in courses_by_code.items():
            course_questions = questions_by_course.get(code, [])
            total_marks = float(sum(q.get("marks", 1) for q in course_questions))
            exam = Exam(
                course_id=course.id,
                title=f"{code} Assessment",
                type="Exam",
                duration_minutes=45,
                total_marks=total_marks,
                pass_mark=round(total_marks * 0.5, 2),
                instructions="Answer all questions before submitting.",
                show_count=None,
                shuffle_questions=True,
                shuffle_options=True,
                allow_review=True,
                status="ACTIVE",
            )
            session.add(exam)
            session.flush()
            exams_created.append(exam)

            for q_item in course_questions:
                session.add(
                    Question(
                        exam_id=exam.id,
                        type=q_item["type"],
                        text=q_item["text"],
                        option_a=q_item["option_a"],
                        option_b=q_item["option_b"],
                        option_c=q_item.get("option_c") or None,
                        option_d=q_item.get("option_d") or None,
                        correct_option=q_item["correct_option"],
                        marks=float(q_item.get("marks", 1)),
                    )
                )
                questions_created_count += 1

        session.commit()

    return SeedSummary(
        admins=1,
        tutors=len(tutors_by_email),
        sessions=1,
        semesters=2,
        tutor_semesters=tutor_semester_count,
        courses=len(courses_by_code),
        students=len(students_created),
        enrollments=enrollment_count,
        exams=len(exams_created),
        questions=questions_created_count,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed CBT database from tools/fake_data.json (dev mode only).")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Wipe existing database rows and reload fake data (requires CBT_DEV=1).",
    )
    args = parser.parse_args(argv)

    try:
        summary = seed_database(reset=args.reset)
    except SeedError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        "Seed complete: "
        f"{summary.admins} admin, "
        f"{summary.tutors} tutors, "
        f"{summary.sessions} session ({summary.semesters} semesters), "
        f"{summary.courses} courses, "
        f"{summary.students} students ({summary.enrollments} enrollments), "
        f"{summary.exams} exams, "
        f"{summary.questions} questions."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
