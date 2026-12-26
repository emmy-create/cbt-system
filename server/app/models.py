"""SQLAlchemy ORM models for the CBT System (Section 5 of PROJECT_PLAN.md)."""

from __future__ import annotations

from datetime import datetime, timezone
import json

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from server.app.db import Base


DEFAULT_GRADE_SCALE = [
    {"grade": "A", "min_percentage": 70},
    {"grade": "B", "min_percentage": 60},
    {"grade": "C", "min_percentage": 50},
    {"grade": "D", "min_percentage": 40},
    {"grade": "F", "min_percentage": 0},
]


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class SchemaVersion(Base):
    """Tracks applied schema version without Alembic."""

    __tablename__ = "schema_version"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)


class InstitutionSettings(Base):
    """Institution branding, grading, and security settings."""

    __tablename__ = "institution_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="NEW HORIZONS")
    logo_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    primary_colour: Mapped[str] = mapped_column(String(32), nullable=False, default="#1d4ed8")
    accent_colour: Mapped[str] = mapped_column(String(32), nullable=False, default="#ffffff")
    setup_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    grade_scale_json: Mapped[str] = mapped_column(
        Text, nullable=False, default=lambda: json.dumps(DEFAULT_GRADE_SCALE)
    )
    release_secret: Mapped[str] = mapped_column(String(128), nullable=False)
    cloud_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    registration_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    period_type: Mapped[str] = mapped_column(String(16), nullable=False, default="SEMESTER")
    owner_password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    owner_failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    owner_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_session_token_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    owner_last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsedOwnerReset(Base):
    """One-time owner password reset IDs that have already been consumed."""

    __tablename__ = "used_owner_resets"

    reset_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    machine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    used_by_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Department(Base):
    """Managed list of departments/faculties/classes."""

    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    name_norm: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class User(Base):
    """Staff users (ADMIN or TUTOR)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    password_prompt_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    courses: Mapped[list["Course"]] = relationship(back_populates="tutor")
    semester_links: Mapped[list["TutorSemester"]] = relationship(back_populates="tutor")


class AcademicSession(Base):
    """Academic session (for example, 2025/2026)."""

    __tablename__ = "academic_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    semesters: Mapped[list["Semester"]] = relationship(back_populates="session")


class Semester(Base):
    """Semester belonging to an academic session (First / Second)."""

    __tablename__ = "semesters"
    __table_args__ = (
        UniqueConstraint("session_id", "name", name="uq_semesters_session_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("academic_sessions.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)

    session: Mapped["AcademicSession"] = relationship(back_populates="semesters")
    tutor_links: Mapped[list["TutorSemester"]] = relationship(back_populates="semester")
    courses: Mapped[list["Course"]] = relationship(back_populates="semester")


class TutorSemester(Base):
    """Assignment of a tutor to a semester."""

    __tablename__ = "tutor_semesters"

    tutor_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    semester_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("semesters.id", ondelete="CASCADE"), primary_key=True
    )

    tutor: Mapped["User"] = relationship(back_populates="semester_links")
    semester: Mapped["Semester"] = relationship(back_populates="tutor_links")


class AccountTransfer(Base):
    """History and active state of tutor account transfers."""

    __tablename__ = "account_transfers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    holder_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Course(Base):
    """Course in a specific semester/term; tutor_id is NULL while unclaimed in catalogue."""

    __tablename__ = "courses"
    __table_args__ = (
        UniqueConstraint("semester_id", "code_norm", name="uq_courses_semester_code_norm"),
        Index("ix_courses_semester_id", "semester_id"),
        Index("ix_courses_tutor_id", "tutor_id"),
        Index("ix_courses_semester_tutor", "semester_id", "tutor_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    semester_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("semesters.id", ondelete="CASCADE"), nullable=False
    )
    tutor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    code_norm: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    registration_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    semester: Mapped["Semester"] = relationship(back_populates="courses")
    tutor: Mapped["User | None"] = relationship(back_populates="courses")
    enrollments: Mapped[list["Enrollment"]] = relationship(back_populates="course")
    exams: Mapped[list["Exam"]] = relationship(back_populates="course")


@event.listens_for(Course, "before_insert")
@event.listens_for(Course, "before_update")
def _populate_course_code_norm(_mapper, _connection, target: Course) -> None:
    from server.app.catalog_helpers import normalize_course_code

    _disp, norm = normalize_course_code(target.code)
    if norm:
        target.code_norm = norm


class Student(Base):
    """Student identity identified globally by normalised matric_number."""

    __tablename__ = "students"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    matric_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    surname: Mapped[str] = mapped_column(String(128), nullable=False)
    other_names: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    level: Mapped[int | None] = mapped_column(Integer, nullable=True)

    enrollments: Mapped[list["Enrollment"]] = relationship(back_populates="student")
    attempts: Mapped[list["ExamAttempt"]] = relationship(back_populates="student")


class Enrollment(Base):
    """Unique student-to-course enrollment link."""

    __tablename__ = "enrollments"
    __table_args__ = (
        UniqueConstraint("student_id", "course_id", name="uq_enrollments_student_course"),
        Index("ix_enrollments_course_id", "course_id"),
    )

    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("students.id", ondelete="CASCADE"), primary_key=True
    )
    course_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )

    student: Mapped["Student"] = relationship(back_populates="enrollments")
    course: Mapped["Course"] = relationship(back_populates="enrollments")


class Exam(Base):
    """Exam belonging to a course."""

    __tablename__ = "exams"
    __table_args__ = (
        Index("ix_exams_course_id", "course_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    total_marks: Mapped[float] = mapped_column(Float, nullable=False)
    pass_mark: Mapped[float] = mapped_column(Float, nullable=False)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    show_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    shuffle_questions: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    shuffle_options: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="INACTIVE")

    course: Mapped["Course"] = relationship(back_populates="exams")
    questions: Mapped[list["Question"]] = relationship(back_populates="exam")
    attempts: Mapped[list["ExamAttempt"]] = relationship(back_populates="exam")


class Question(Base):
    """Question belonging to an exam."""

    __tablename__ = "questions"
    __table_args__ = (
        Index("ix_questions_exam_id", "exam_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exam_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    option_a: Mapped[str] = mapped_column(Text, nullable=False, default="")
    option_b: Mapped[str] = mapped_column(Text, nullable=False, default="")
    option_c: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_d: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    option_a_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    option_b_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    option_c_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    option_d_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    config_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    correct_option: Mapped[str] = mapped_column(String(4), nullable=False)
    marks: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    exam: Mapped["Exam"] = relationship(back_populates="questions")


class ExamAttempt(Base):
    """One exam attempt per student per exam."""

    __tablename__ = "exam_attempts"
    __table_args__ = (
        UniqueConstraint("exam_id", "student_id", name="uq_exam_attempts_exam_student"),
        Index("ix_exam_attempts_exam_id", "exam_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exam_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
    )
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="IN_PROGRESS")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    remaining_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    violation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    computer_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    question_order_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_order_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    percentage: Mapped[float | None] = mapped_column(Float, nullable=True)
    grade: Mapped[str | None] = mapped_column(String(8), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    exam: Mapped["Exam"] = relationship(back_populates="attempts")
    student: Mapped["Student"] = relationship(back_populates="attempts")
    answers: Mapped[list["Answer"]] = relationship(back_populates="attempt")
    violations: Mapped[list["Violation"]] = relationship(back_populates="attempt")


class Answer(Base):
    """Student answer for a specific question within an attempt."""

    __tablename__ = "answers"
    __table_args__ = (
        UniqueConstraint("attempt_id", "question_id", name="uq_answers_attempt_question"),
        Index("ix_answers_attempt_id", "attempt_id"),
    )

    attempt_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_attempts.id", ondelete="CASCADE"), primary_key=True
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    selected_option: Mapped[str] = mapped_column(String(4), nullable=False)
    answer_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    attempt: Mapped["ExamAttempt"] = relationship(back_populates="answers")


class Violation(Base):
    """Lockdown violation recorded against an attempt."""

    __tablename__ = "violations"
    __table_args__ = (
        Index("ix_violations_attempt_id", "attempt_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attempt_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_attempts.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    attempt: Mapped["ExamAttempt"] = relationship(back_populates="violations")


class AuditLog(Base):
    """Immutable audit log of staff write actions."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ReleaseCode(Base):
    """One-time network or exit release code record."""

    __tablename__ = "release_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issued_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    request_code: Mapped[str] = mapped_column(String(64), nullable=False)
    computer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Backup(Base):
    """Local or cloud database backup metadata."""

    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
