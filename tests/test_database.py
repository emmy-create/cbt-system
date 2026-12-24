"""Phase 1A tests: schema, SQLite pragmas, constraints, password security, and seeding."""

from pathlib import Path

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.db import CURRENT_SCHEMA_VERSION, create_db_engine, init_db
from server.app.models import (
    AcademicSession,
    Answer,
    Course,
    Enrollment,
    Exam,
    ExamAttempt,
    Question,
    SchemaVersion,
    Semester,
    Student,
    User,
)
from server.app.security import (
    MIN_PASSWORD_LENGTH,
    hash_password,
    validate_password_policy,
    verify_password,
)
from server.app.seed import (
    DEV_ADMIN_EMAIL,
    DEV_ADMIN_PASSWORD,
    DEV_STUDENT_MATRIC_PRIMARY,
    DEV_STUDENT_MATRIC_SECONDARY,
    DEV_TEST_COURSE_CODE,
    DEV_TUTOR_EMAIL,
    DEV_TUTOR_NAME,
    DEV_TUTOR_PASSWORD,
    SeedError,
    main as seed_main,
    seed_database,
)


ROOT_DIR = Path(__file__).resolve().parents[1]

EXPECTED_TABLES = {
    "schema_version",
    "institution_settings",
    "users",
    "academic_sessions",
    "semesters",
    "tutor_semesters",
    "account_transfers",
    "courses",
    "students",
    "enrollments",
    "exams",
    "questions",
    "exam_attempts",
    "answers",
    "violations",
    "audit_log",
    "release_codes",
    "backups",
}


def _make_settings(tmp_path: Path, *, dev: bool = True) -> Settings:
    db_file = tmp_path / "test_cbt.sqlite3"
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=ROOT_DIR,
        data_dir=tmp_path,
        logs_dir=tmp_path,
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
    )


@pytest.fixture()
def temp_engine(tmp_path: Path):
    cfg = _make_settings(tmp_path, dev=True)
    eng = create_db_engine(cfg)
    init_db(eng)
    try:
        yield eng
    finally:
        eng.dispose()


def test_tables_schema_version_and_pragmas(temp_engine) -> None:
    inspector = inspect(temp_engine)
    assert EXPECTED_TABLES.issubset(set(inspector.get_table_names()))

    with Session(temp_engine) as session:
        sv = session.get(SchemaVersion, CURRENT_SCHEMA_VERSION)
        assert sv is not None
        assert sv.version == CURRENT_SCHEMA_VERSION

    with temp_engine.connect() as conn:
        assert str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys;")).scalar() == 1
        assert conn.execute(text("PRAGMA busy_timeout;")).scalar() >= 10000
        assert conn.execute(text("PRAGMA synchronous;")).scalar() == 1  # NORMAL = 1


def test_duplicate_matric_and_email_rejected(temp_engine) -> None:
    pw_hash = hash_password("ValidPass123")
    with Session(temp_engine) as session:
        session.add(Student(matric_number="25/ENG01/001", surname="Alder", other_names="Bram"))
        session.commit()

    with Session(temp_engine) as session:
        session.add(Student(matric_number="25/ENG01/001", surname="Barrow", other_names="Cora"))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    with Session(temp_engine) as session:
        session.add(User(role="TUTOR", email="dup@cbt-demo.example", full_name="Tutor One", password_hash=pw_hash))
        session.commit()

    with Session(temp_engine) as session:
        session.add(User(role="TUTOR", email="dup@cbt-demo.example", full_name="Tutor Two", password_hash=pw_hash))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_student_cannot_enroll_twice_in_same_course(temp_engine) -> None:
    pw_hash = hash_password("ValidPass123")
    with Session(temp_engine) as session:
        tutor = User(role="TUTOR", email="t1@cbt-demo.example", full_name="Tutor One", password_hash=pw_hash)
        acad = AcademicSession(name="2025/2026")
        session.add_all([tutor, acad])
        session.flush()

        sem = Semester(session_id=acad.id, name="First")
        session.add(sem)
        session.flush()

        course = Course(semester_id=sem.id, tutor_id=tutor.id, code="ENG101", title="Intro Eng")
        student = Student(matric_number="25/ENG01/010", surname="Hale", other_names="Ivor")
        session.add_all([course, student])
        session.flush()

        session.add(Enrollment(student_id=student.id, course_id=course.id))
        session.commit()
        student_id, course_id = student.id, course.id

    with Session(temp_engine) as session:
        session.add(Enrollment(student_id=student_id, course_id=course_id))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_one_attempt_per_student_per_exam(temp_engine) -> None:
    pw_hash = hash_password("ValidPass123")
    with Session(temp_engine) as session:
        tutor = User(role="TUTOR", email="t2@cbt-demo.example", full_name="Tutor Two", password_hash=pw_hash)
        acad = AcademicSession(name="2025/2026")
        session.add_all([tutor, acad])
        session.flush()

        sem = Semester(session_id=acad.id, name="First")
        session.add(sem)
        session.flush()

        course = Course(semester_id=sem.id, tutor_id=tutor.id, code="CSC102", title="Computing")
        student = Student(matric_number="25/CSC02/001", surname="Kestrel", other_names="Maren")
        session.add_all([course, student])
        session.flush()

        exam = Exam(
            course_id=course.id,
            title="Mid-term",
            type="Mid-term",
            duration_minutes=30,
            total_marks=10,
            pass_mark=5,
        )
        session.add(exam)
        session.flush()

        question = Question(
            exam_id=exam.id,
            type="TRUE_FALSE",
            text="Sample question?",
            option_a="True",
            option_b="False",
            correct_option="A",
        )
        session.add(question)
        session.flush()

        attempt = ExamAttempt(exam_id=exam.id, student_id=student.id, remaining_seconds=1800)
        session.add(attempt)
        session.flush()

        session.add(Answer(attempt_id=attempt.id, question_id=question.id, selected_option="A"))
        session.commit()
        exam_id, student_id, attempt_id, question_id = exam.id, student.id, attempt.id, question.id

    with Session(temp_engine) as session:
        session.add(ExamAttempt(exam_id=exam_id, student_id=student_id, remaining_seconds=1800))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    with Session(temp_engine) as session:
        session.add(Answer(attempt_id=attempt_id, question_id=question_id, selected_option="B"))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_semester_uniqueness_per_session(temp_engine) -> None:
    with Session(temp_engine) as session:
        s1 = AcademicSession(name="2025/2026")
        s2 = AcademicSession(name="2026/2027")
        session.add_all([s1, s2])
        session.flush()

        session.add(Semester(session_id=s1.id, name="First"))
        session.add(Semester(session_id=s2.id, name="First"))
        session.commit()
        s1_id = s1.id

    with Session(temp_engine) as session:
        session.add(Semester(session_id=s1_id, name="First"))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_password_hashing_and_policy() -> None:
    err_short = validate_password_policy("short123")
    assert err_short is not None
    assert str(MIN_PASSWORD_LENGTH) in err_short

    err_blank = validate_password_policy("         ")
    assert err_blank is not None

    with pytest.raises(ValueError, match=str(MIN_PASSWORD_LENGTH)):
        hash_password("12345678")

    assert validate_password_policy("ValidPass9") is None
    hashed = hash_password("ValidPass9")
    assert hashed.startswith("$argon2")
    assert verify_password("ValidPass9", hashed) is True
    assert verify_password("WrongPass9", hashed) is False
    assert verify_password("ValidPass9", "not-a-valid-hash") is False


def test_seed_requires_dev_mode_creates_counts_and_refuses_rerun(tmp_path: Path, monkeypatch) -> None:
    prod_cfg = _make_settings(tmp_path, dev=False)
    prod_eng = create_db_engine(prod_cfg)
    try:
        with pytest.raises(SeedError, match="CBT_DEV=1"):
            seed_database(settings=prod_cfg, target_engine=prod_eng)
    finally:
        prod_eng.dispose()

    dev_cfg = _make_settings(tmp_path, dev=True)
    dev_eng = create_db_engine(dev_cfg)
    try:
        summary = seed_database(settings=dev_cfg, target_engine=dev_eng)
        assert summary.admins == 1
        assert summary.tutors == 10
        assert summary.sessions == 1
        assert summary.semesters == 2
        assert summary.tutor_semesters == 20
        assert summary.courses == 6
        assert summary.students == 202
        assert summary.enrollments == 207
        assert summary.exams == 6
        assert summary.questions == 65

        with Session(dev_eng) as session:
            admin = session.scalar(select(User).where(User.email == DEV_ADMIN_EMAIL))
            assert admin is not None
            assert admin.role == "ADMIN"
            assert verify_password("123456789", admin.password_hash) is True
            assert verify_password(DEV_ADMIN_PASSWORD, admin.password_hash) is True

            tutor = session.scalar(select(User).where(User.email == DEV_TUTOR_EMAIL))
            assert tutor is not None
            assert tutor.role == "TUTOR"
            assert tutor.full_name == DEV_TUTOR_NAME
            assert verify_password("123456789", tutor.password_hash) is True
            assert verify_password(DEV_TUTOR_PASSWORD, tutor.password_hash) is True

            dev_course = session.scalar(select(Course).where(Course.code == DEV_TEST_COURSE_CODE))
            assert dev_course is not None
            assert dev_course.tutor_id == tutor.id
            dev_exam = session.scalar(select(Exam).where(Exam.course_id == dev_course.id))
            assert dev_exam is not None
            assert dev_exam.status == "ACTIVE"
            dev_q_count = session.scalar(
                select(func.count()).select_from(Question).where(Question.exam_id == dev_exam.id)
            )
            assert dev_q_count == 5

            enrolled_matrics = set(
                session.scalars(
                    select(Student.matric_number)
                    .join(Enrollment, Enrollment.student_id == Student.id)
                    .where(Enrollment.course_id == dev_course.id)
                ).all()
            )
            assert DEV_STUDENT_MATRIC_PRIMARY in enrolled_matrics
            assert DEV_STUDENT_MATRIC_SECONDARY in enrolled_matrics
            assert len(enrolled_matrics) == 7

            assert session.scalar(select(func.count()).select_from(User)) == 11
            assert session.scalar(select(func.count()).select_from(Student)) == 202
            assert session.scalar(select(func.count()).select_from(Question)) == 65

        with pytest.raises(SeedError, match="--reset"):
            seed_database(settings=dev_cfg, target_engine=dev_eng)

        reset_summary = seed_database(reset=True, settings=dev_cfg, target_engine=dev_eng)
        assert reset_summary == summary

        with Session(dev_eng) as session:
            assert session.scalar(select(func.count()).select_from(User)) == 11
            assert session.scalar(select(func.count()).select_from(Question)) == 65
            assert session.scalar(select(User).where(User.email == DEV_TUTOR_EMAIL)) is not None
            assert session.scalar(select(Student).where(Student.matric_number == DEV_STUDENT_MATRIC_PRIMARY)) is not None
            assert session.scalar(select(Student).where(Student.matric_number == DEV_STUDENT_MATRIC_SECONDARY)) is not None
    finally:
        dev_eng.dispose()

    # Verify CLI entrypoint refuses when CBT_DEV is unset
    monkeypatch.delenv("CBT_DEV", raising=False)
    assert seed_main([]) == 1
