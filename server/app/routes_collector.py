"""Public Student Information Collector routes (Phase 7)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.catalog_helpers import ensure_department, get_period_type, period_label
from server.app.licensing import ensure_licence_allows_write, ensure_student_limit
from server.app.deps import get_client_ip, get_db
from server.app.exam_engine import commit_with_retry, normalize_matric
from server.app.models import (
    AcademicSession,
    Course,
    Department,
    Enrollment,
    InstitutionSettings,
    Semester,
    Student,
    utc_now,
)


router = APIRouter(prefix="/api/collector", tags=["collector"])

ALLOWED_LEVELS = {100, 200, 300, 400, 500}
COLLECTOR_RATE_LIMIT_MAX = 15
COLLECTOR_RATE_LIMIT_WINDOW_SECONDS = 60


class CollectorRegisterRequest(BaseModel):
    course_id: int
    matric_number: str
    surname: str
    other_names: str
    department: str
    level: int


def _ensure_registration_open(db: Session) -> None:
    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is not None and not inst.registration_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is closed",
        )


def _get_open_course_or_403(db: Session, course_id: int) -> tuple[Course, Semester, AcademicSession]:
    row = db.execute(
        select(Course, Semester, AcademicSession)
        .join(Semester, Course.semester_id == Semester.id)
        .join(AcademicSession, Semester.session_id == AcademicSession.id)
        .where(Course.id == course_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found.",
        )
    course, semester, academic_session = row
    if not course.registration_open:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is closed for this course.",
        )
    return course, semester, academic_session


def _clean_required_text(value: str, label: str, max_length: int) -> str:
    cleaned = " ".join((value or "").split()).strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} is required.",
        )
    if len(cleaned) > max_length:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} must be at most {max_length} characters.",
        )
    return cleaned


@router.get("/courses")
def list_open_courses(db: Session = Depends(get_db)) -> dict[str, Any]:
    """List only courses where the tutor turned registration open."""
    _ensure_registration_open(db)
    rows = db.execute(
        select(Course, Semester, AcademicSession)
        .join(Semester, Course.semester_id == Semester.id)
        .join(AcademicSession, Semester.session_id == AcademicSession.id)
        .where(Course.registration_open.is_(True))
        .order_by(AcademicSession.name.desc(), Semester.name.asc(), Course.code.asc())
    ).all()

    items = [
        {
            "id": course.id,
            "code": course.code,
            "title": course.title,
            "department": course.department or "",
            "semester_id": semester.id,
            "semester_name": semester.name,
            "session_id": academic_session.id,
            "session_name": academic_session.name,
        }
        for course, semester, academic_session in rows
    ]
    mode = get_period_type(db)
    return {"courses": items, "period_type": mode, "period_label": period_label(mode)}


@router.get("/departments")
def list_collector_departments(db: Session = Depends(get_db)) -> dict[str, Any]:
    """List departments for the student registration dropdown."""
    _ensure_registration_open(db)
    rows = db.scalars(select(Department).order_by(Department.name_norm.asc())).all()
    return {"items": [{"id": d.id, "name": d.name} for d in rows]}


@router.get("/check-matric")
def check_matric(
    course_id: int = Query(..., ge=1),
    matric_number: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Normalise matric and check if already registered for an open course."""
    _ensure_registration_open(db)
    course, _semester, _academic_session = _get_open_course_or_403(db, course_id)
    normalized = normalize_matric(matric_number)
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Matric number is required.",
        )

    existing_student = db.execute(
        select(Student).where(Student.matric_number == normalized)
    ).scalar_one_or_none()
    already_registered = False
    if existing_student is not None:
        enrollment = db.execute(
            select(Enrollment).where(
                Enrollment.student_id == existing_student.id,
                Enrollment.course_id == course.id,
            )
        ).scalar_one_or_none()
        already_registered = enrollment is not None

    return {
        "course_id": course.id,
        "course_code": course.code,
        "normalized_matric": normalized,
        "already_registered": already_registered,
        "message": "Already registered" if already_registered else "Available",
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_student(
    payload: CollectorRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Register a student into an open course immediately."""
    _ensure_registration_open(db)
    client_ip = get_client_ip(request)
    rate_limiter = request.app.state.collector_rate_limiter
    if not rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many submissions from this computer. Please wait a minute and try again.",
        )

    course, semester, academic_session = _get_open_course_or_403(db, payload.course_id)
    ensure_licence_allows_write(request, "register a new student")

    normalized_matric = normalize_matric(payload.matric_number)
    if not normalized_matric:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Matric number is required.",
        )
    if len(normalized_matric) > 64:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Matric number must be at most 64 characters.",
        )

    surname = _clean_required_text(payload.surname, "Surname", 128)
    other_names = _clean_required_text(payload.other_names, "Other names", 255)
    raw_department = _clean_required_text(payload.department, "Department", 255)
    dept_obj, _ = ensure_department(db, raw_department)
    department = dept_obj.name if dept_obj is not None else raw_department
    if payload.level not in ALLOWED_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Level must be one of: 100, 200, 300, 400, 500.",
        )

    student = db.execute(
        select(Student).where(Student.matric_number == normalized_matric)
    ).scalar_one_or_none()

    if student is not None:
        existing_enrollment = db.execute(
            select(Enrollment).where(
                Enrollment.student_id == student.id,
                Enrollment.course_id == course.id,
            )
        ).scalar_one_or_none()
        if existing_enrollment is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Already registered",
            )
    else:
        ensure_student_limit(request, db, adding=1)
        student = Student(
            matric_number=normalized_matric,
            surname=surname,
            other_names=other_names,
            department=department,
            level=payload.level,
        )
        db.add(student)
        db.flush()

    db.add(Enrollment(student_id=student.id, course_id=course.id))

    now = utc_now()
    # System audit log entry: course, matric, and time only (no other personal data).
    record_audit(
        db,
        user_id=None,
        action="COLLECTOR_REGISTER",
        target=f"course:{course.id}",
        detail=f"course={course.code}; matric={normalized_matric}; time={now.isoformat()}",
        ip=client_ip,
        at=now,
    )
    commit_with_retry(db)

    full_name = f"{student.surname} {student.other_names}".strip()
    return {
        "registered": True,
        "course_id": course.id,
        "course_code": course.code,
        "course_title": course.title,
        "semester_name": semester.name,
        "session_name": academic_session.name,
        "matric_number": student.matric_number,
        "full_name": full_name,
        "department": student.department or "",
        "level": student.level,
        "message": f"Registration successful for {course.code}.",
    }
