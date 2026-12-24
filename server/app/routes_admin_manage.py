"""Phase 2A admin API: dashboard, sessions, semesters, tutors, transfers and student tools.

All endpoints live under /api/admin, require the ADMIN role, and write an audit entry
for every change. Passwords are never written to the audit log or the server log.
"""

from __future__ import annotations

import logging
import math
import secrets
import string

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from server.app.audit import record_audit
from server.app.catalog_helpers import (
    ensure_department,
    get_period_type,
    normalize_course_code,
    normalize_department_name,
    period_label,
    period_names_for_mode,
)
from server.app.licensing import ensure_tutor_limit
from server.app.deps import get_client_ip, get_db, require_admin
from server.app.models import (
    AcademicSession,
    AccountTransfer,
    Course,
    Department,
    Enrollment,
    Exam,
    ExamAttempt,
    Question,
    Semester,
    Student,
    TutorSemester,
    User,
    utc_now,
)
from server.app.security import (
    hash_password,
    normalize_email,
    validate_email,
    validate_password_policy,
)


router = APIRouter(prefix="/api/admin", tags=["admin"])
logger = logging.getLogger("cbt.admin.manage")

SUBMITTED_STATES = ("SUBMITTED", "AUTO_SUBMITTED")
TUTOR_STATUSES = ("ACTIVE", "SUSPENDED", "ARCHIVED")
EDITABLE_TUTOR_STATUSES = ("ACTIVE", "SUSPENDED")
SEMESTER_NAMES = ("First", "Second")
MODE_ADDITIONAL_ROLE = "ADDITIONAL_ROLE"
MODE_MOVED = "MOVED"
VALID_LEVELS = (100, 200, 300, 400, 500)
NO_SYNC = {"synchronize_session": False}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _fail(code: int, message: str) -> None:
    raise HTTPException(status_code=code, detail=message)


def _audit(
    db: Session,
    request: Request,
    admin: User,
    action: str,
    target: str | None = None,
    detail: str | None = None,
) -> None:
    record_audit(
        db,
        user_id=admin.id,
        action=action,
        target=target,
        detail=detail,
        ip=get_client_ip(request),
    )


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _paged(items: list, total: int, page: int, page_size: int) -> dict:
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size) if total > 0 else 0,
    }


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _get_tutor(db: Session, tutor_id: int) -> User:
    user = db.get(User, tutor_id)
    if user is None or user.role != "TUTOR":
        _fail(status.HTTP_404_NOT_FOUND, "Tutor not found.")
    return user


def _active_holder_map(db: Session, account_ids: list[int]) -> dict[int, dict]:
    """Map account id -> the tutor currently working inside it (ADDITIONAL_ROLE only)."""
    if not account_ids:
        return {}
    holder = aliased(User)
    rows = db.execute(
        select(AccountTransfer.id, AccountTransfer.account_id, holder.id, holder.full_name)
        .join(holder, holder.id == AccountTransfer.holder_id)
        .where(
            AccountTransfer.account_id.in_(account_ids),
            AccountTransfer.active.is_(True),
            AccountTransfer.mode == MODE_ADDITIONAL_ROLE,
        )
    ).all()
    return {
        account_id: {"transfer_id": transfer_id, "holder_id": holder_id, "holder_name": name}
        for transfer_id, account_id, holder_id, name in rows
    }


def _course_counts(db: Session, tutor_ids: list[int]) -> dict[int, int]:
    if not tutor_ids:
        return {}
    rows = db.execute(
        select(Course.tutor_id, func.count(Course.id))
        .where(Course.tutor_id.in_(tutor_ids))
        .group_by(Course.tutor_id)
    ).all()
    return {tutor_id: count for tutor_id, count in rows}


def _tutor_row(user: User, course_count: int, holder: dict | None) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "department": user.department,
        "phone": user.phone,
        "status": user.status,
        "locked": user.failed_attempts >= 6,
        "failed_attempts": user.failed_attempts,
        "password_prompt_pending": user.password_prompt_pending,
        "created_at": _iso(user.created_at),
        "course_count": course_count,
        "transferred_to": holder,
    }


def _tutor_summary(db: Session, user: User) -> dict:
    holder = _active_holder_map(db, [user.id]).get(user.id)
    return _tutor_row(user, _course_counts(db, [user.id]).get(user.id, 0), holder)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("/dashboard")
def dashboard(
    session_id: int | None = Query(default=None),
    semester_id: int | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Counts for the admin dashboard, optionally limited to a session or a semester."""
    tutor_counts = dict(
        db.execute(
            select(User.status, func.count(User.id))
            .where(User.role == "TUTOR")
            .group_by(User.status)
        ).all()
    )

    course_ids = select(Course.id)
    if semester_id is not None:
        course_ids = course_ids.where(Course.semester_id == semester_id)
    if session_id is not None:
        course_ids = course_ids.join(Semester, Semester.id == Course.semester_id).where(
            Semester.session_id == session_id
        )

    total_courses = int(
        db.scalar(select(func.count()).select_from(course_ids.subquery())) or 0
    )
    enrolled = int(
        db.scalar(
            select(func.count(func.distinct(Enrollment.student_id))).where(
                Enrollment.course_id.in_(course_ids)
            )
        )
        or 0
    )
    exam_ids = select(Exam.id).where(Exam.course_id.in_(course_ids))
    took = int(
        db.scalar(
            select(func.count(func.distinct(ExamAttempt.student_id))).where(
                ExamAttempt.exam_id.in_(exam_ids),
                ExamAttempt.status.in_(SUBMITTED_STATES),
            )
        )
        or 0
    )
    exam_counts = dict(
        db.execute(
            select(Exam.status, func.count(Exam.id))
            .where(Exam.course_id.in_(course_ids))
            .group_by(Exam.status)
        ).all()
    )
    active_exams = int(exam_counts.get("ACTIVE", 0))
    inactive_exams = int(sum(v for k, v in exam_counts.items() if k != "ACTIVE"))

    return {
        "tutors": {
            "total": int(sum(tutor_counts.values())),
            "active": int(tutor_counts.get("ACTIVE", 0)),
            "suspended": int(tutor_counts.get("SUSPENDED", 0)),
            "archived": int(tutor_counts.get("ARCHIVED", 0)),
        },
        "courses": total_courses,
        "students_enrolled": enrolled,
        "students_took_exam": took,
        "students_not_taken": max(enrolled - took, 0),
        "exams": {
            "total": active_exams + inactive_exams,
            "active": active_exams,
            "inactive": inactive_exams,
        },
    }


# ---------------------------------------------------------------------------
# Sessions and semesters
# ---------------------------------------------------------------------------


class SessionBody(BaseModel):
    name: str


def _session_dict(db: Session, session: AcademicSession) -> dict:
    semesters = []
    for semester in sorted(session.semesters, key=lambda s: s.id):
        course_count = int(
            db.scalar(select(func.count(Course.id)).where(Course.semester_id == semester.id)) or 0
        )
        tutor_count = int(
            db.scalar(
                select(func.count(TutorSemester.tutor_id)).where(
                    TutorSemester.semester_id == semester.id
                )
            )
            or 0
        )
        semesters.append(
            {
                "id": semester.id,
                "name": semester.name,
                "course_count": course_count,
                "tutor_count": tutor_count,
            }
        )
    return {
        "id": session.id,
        "name": session.name,
        "created_at": _iso(session.created_at),
        "semesters": semesters,
    }


def _clean_session_name(raw: str) -> str:
    name = _clean(raw)
    if not name or len(name) > 64:
        _fail(status.HTTP_400_BAD_REQUEST, "Session name is required (maximum 64 characters).")
    return name  # type: ignore[return-value]


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
def create_session(
    body: SessionBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    name = _clean_session_name(body.name)
    if db.scalar(select(AcademicSession.id).where(AcademicSession.name == name)) is not None:
        _fail(status.HTTP_409_CONFLICT, f"Session {name} already exists.")

    mode = get_period_type(db)
    period_names = period_names_for_mode(mode)
    session = AcademicSession(name=name)
    db.add(session)
    db.flush()
    for semester_name in period_names:
        db.add(Semester(session_id=session.id, name=semester_name))
    _audit(
        db,
        request,
        admin,
        "SESSION_CREATED",
        name,
        f"Created with {', '.join(period_names)} ({mode} mode)",
    )
    db.commit()
    db.refresh(session)
    return _session_dict(db, session)


@router.get("/sessions")
def list_sessions(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    sessions = db.scalars(select(AcademicSession).order_by(AcademicSession.name.desc())).all()
    return {"items": [_session_dict(db, s) for s in sessions]}


@router.patch("/sessions/{session_id}")
def rename_session(
    session_id: int,
    body: SessionBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(AcademicSession, session_id)
    if session is None:
        _fail(status.HTTP_404_NOT_FOUND, "Session not found.")
    name = _clean_session_name(body.name)
    clash = db.scalar(
        select(AcademicSession.id).where(
            AcademicSession.name == name, AcademicSession.id != session_id
        )
    )
    if clash is not None:
        _fail(status.HTTP_409_CONFLICT, f"Session {name} already exists.")
    old_name = session.name
    session.name = name
    _audit(db, request, admin, "SESSION_RENAMED", name, f"Was {old_name}")
    db.commit()
    db.refresh(session)
    return _session_dict(db, session)


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(AcademicSession, session_id)
    if session is None:
        _fail(status.HTTP_404_NOT_FOUND, "Session not found.")
    course_count = int(
        db.scalar(
            select(func.count(Course.id))
            .join(Semester, Semester.id == Course.semester_id)
            .where(Semester.session_id == session_id)
        )
        or 0
    )
    if course_count > 0:
        _fail(
            status.HTTP_409_CONFLICT,
            f"Session {session.name} has {course_count} course(s) and cannot be deleted.",
        )
    name = session.name
    db.execute(delete(AcademicSession).where(AcademicSession.id == session_id), execution_options=NO_SYNC)
    _audit(db, request, admin, "SESSION_DELETED", name)
    db.commit()
    return {"deleted": True, "id": session_id, "name": name}


class AssignBody(BaseModel):
    tutor_id: int


def _get_semester(db: Session, semester_id: int) -> Semester:
    semester = db.get(Semester, semester_id)
    if semester is None:
        _fail(status.HTTP_404_NOT_FOUND, "Semester not found.")
    return semester


@router.get("/semesters/{semester_id}/tutors")
def list_semester_tutors(
    semester_id: int,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    _get_semester(db, semester_id)
    tutors = db.scalars(
        select(User)
        .join(TutorSemester, TutorSemester.tutor_id == User.id)
        .where(TutorSemester.semester_id == semester_id)
        .order_by(User.full_name)
    ).all()
    return {
        "items": [
            {
                "id": t.id,
                "full_name": t.full_name,
                "email": t.email,
                "department": t.department,
                "status": t.status,
            }
            for t in tutors
        ]
    }


@router.post("/semesters/{semester_id}/tutors", status_code=status.HTTP_201_CREATED)
def assign_tutor(
    semester_id: int,
    body: AssignBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    semester = _get_semester(db, semester_id)
    tutor = _get_tutor(db, body.tutor_id)
    if tutor.status != "ACTIVE":
        _fail(status.HTTP_409_CONFLICT, "Only ACTIVE tutors can be assigned to a semester.")
    exists = db.get(TutorSemester, (tutor.id, semester_id))
    if exists is not None:
        _fail(status.HTTP_409_CONFLICT, "Tutor is already assigned to this semester.")
    db.add(TutorSemester(tutor_id=tutor.id, semester_id=semester_id))
    _audit(
        db,
        request,
        admin,
        "TUTOR_ASSIGNED",
        tutor.email,
        f"{semester.session.name} {semester.name} semester",
    )
    db.commit()
    return {"tutor_id": tutor.id, "semester_id": semester_id, "assigned": True}


@router.delete("/semesters/{semester_id}/tutors/{tutor_id}")
def unassign_tutor(
    semester_id: int,
    tutor_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    semester = _get_semester(db, semester_id)
    link = db.get(TutorSemester, (tutor_id, semester_id))
    if link is None:
        _fail(status.HTTP_404_NOT_FOUND, "Tutor is not assigned to this semester.")
    owned = int(
        db.scalar(
            select(func.count(Course.id)).where(
                Course.tutor_id == tutor_id, Course.semester_id == semester_id
            )
        )
        or 0
    )
    if owned > 0:
        _fail(
            status.HTTP_409_CONFLICT,
            f"Tutor owns {owned} course(s) in this semester. Transfer or delete them first.",
        )
    tutor = db.get(User, tutor_id)
    db.execute(
        delete(TutorSemester).where(
            TutorSemester.tutor_id == tutor_id, TutorSemester.semester_id == semester_id
        ),
        execution_options=NO_SYNC,
    )
    _audit(
        db,
        request,
        admin,
        "TUTOR_UNASSIGNED",
        tutor.email if tutor else str(tutor_id),
        f"{semester.session.name} {semester.name} semester",
    )
    db.commit()
    return {"tutor_id": tutor_id, "semester_id": semester_id, "assigned": False}


# ---------------------------------------------------------------------------
# Tutors
# ---------------------------------------------------------------------------


class TutorCreate(BaseModel):
    full_name: str
    email: str
    password: str
    department: str | None = None
    phone: str | None = None


class TutorPatch(BaseModel):
    full_name: str | None = None
    email: str | None = None
    department: str | None = None
    phone: str | None = None
    status: str | None = None


class ResetPasswordBody(BaseModel):
    new_password: str | None = None
    generate: bool = False


def _email_taken(db: Session, email: str, exclude_id: int | None = None) -> bool:
    stmt = select(User.id).where(func.lower(User.email) == email)
    if exclude_id is not None:
        stmt = stmt.where(User.id != exclude_id)
    return db.scalar(stmt) is not None


def _checked_email(db: Session, raw: str, exclude_id: int | None = None) -> str:
    error = validate_email(raw)
    if error is not None:
        _fail(status.HTTP_400_BAD_REQUEST, error)
    email = normalize_email(raw)
    if _email_taken(db, email, exclude_id):
        _fail(status.HTTP_409_CONFLICT, "That email is already used by another account.")
    return email


def _generate_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(12))
        if (
            any(c.islower() for c in candidate)
            and any(c.isupper() for c in candidate)
            and any(c.isdigit() for c in candidate)
        ):
            return candidate


@router.get("/tutors")
def list_tutors(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    filters = [User.role == "TUTOR"]
    if status_filter is not None and status_filter.strip():
        wanted = status_filter.strip().upper()
        if wanted not in TUTOR_STATUSES:
            _fail(status.HTTP_400_BAD_REQUEST, "Status must be ACTIVE, SUSPENDED or ARCHIVED.")
        filters.append(User.status == wanted)
    if q is not None and q.strip():
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                User.full_name.ilike(term),
                User.email.ilike(term),
                User.department.ilike(term),
            )
        )
    total = int(db.scalar(select(func.count(User.id)).where(*filters)) or 0)
    users = db.scalars(
        select(User)
        .where(*filters)
        .order_by(User.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    ids = [u.id for u in users]
    counts = _course_counts(db, ids)
    holders = _active_holder_map(db, ids)
    items = [_tutor_row(u, counts.get(u.id, 0), holders.get(u.id)) for u in users]
    return _paged(items, total, page, page_size)


@router.post("/tutors", status_code=status.HTTP_201_CREATED)
def create_tutor(
    body: TutorCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    ensure_tutor_limit(request, db, adding=1)
    full_name = _clean(body.full_name)
    if not full_name:
        _fail(status.HTTP_400_BAD_REQUEST, "Full name is required.")
    email = _checked_email(db, body.email)
    error = validate_password_policy(body.password)
    if error is not None:
        _fail(status.HTTP_400_BAD_REQUEST, error)

    dept_obj, _ = ensure_department(db, body.department)
    tutor = User(
        role="TUTOR",
        email=email,
        full_name=full_name,
        department=dept_obj.name if dept_obj is not None else None,
        phone=_clean(body.phone),
        password_hash=hash_password(body.password),
        password_prompt_pending=True,
        status="ACTIVE",
    )
    db.add(tutor)
    db.flush()
    _audit(db, request, admin, "TUTOR_CREATED", email, f"Name: {full_name}")
    db.commit()
    db.refresh(tutor)
    return _tutor_summary(db, tutor)


@router.get("/tutors/{tutor_id}")
def get_tutor(
    tutor_id: int,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    result = _tutor_summary(db, tutor)
    rows = db.execute(
        select(Semester.id, Semester.name, AcademicSession.name)
        .join(AcademicSession, AcademicSession.id == Semester.session_id)
        .join(TutorSemester, TutorSemester.semester_id == Semester.id)
        .where(TutorSemester.tutor_id == tutor_id)
        .order_by(AcademicSession.name, Semester.id)
    ).all()
    result["semesters"] = [
        {"semester_id": sid, "semester": sname, "session": session_name}
        for sid, sname, session_name in rows
    ]
    result["holding"] = [
        {"transfer_id": t.id, "account_id": t.account_id}
        for t in db.scalars(
            select(AccountTransfer).where(
                AccountTransfer.holder_id == tutor_id,
                AccountTransfer.active.is_(True),
                AccountTransfer.mode == MODE_ADDITIONAL_ROLE,
            )
        ).all()
    ]
    return result


@router.patch("/tutors/{tutor_id}")
def edit_tutor(
    tutor_id: int,
    body: TutorPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    changes: list[str] = []

    if body.full_name is not None:
        name = _clean(body.full_name)
        if not name:
            _fail(status.HTTP_400_BAD_REQUEST, "Full name cannot be empty.")
        if name != tutor.full_name:
            changes.append(f"name {tutor.full_name} -> {name}")
            tutor.full_name = name  # type: ignore[assignment]
    if body.email is not None:
        email = _checked_email(db, body.email, exclude_id=tutor.id)
        if email != tutor.email:
            changes.append(f"email {tutor.email} -> {email}")
            tutor.email = email
    if body.department is not None:
        dept_obj, _ = ensure_department(db, body.department)
        tutor.department = dept_obj.name if dept_obj is not None else None
        changes.append("department")
    if body.phone is not None:
        tutor.phone = _clean(body.phone)
        changes.append("phone")
    if body.status is not None:
        wanted = body.status.strip().upper()
        if wanted not in EDITABLE_TUTOR_STATUSES:
            _fail(
                status.HTTP_400_BAD_REQUEST,
                "Status must be ACTIVE or SUSPENDED. Use the archive endpoint to archive.",
            )
        if tutor.status == "ARCHIVED":
            _fail(status.HTTP_409_CONFLICT, "This tutor is archived. Restore the account first.")
        if wanted != tutor.status:
            changes.append(f"status {tutor.status} -> {wanted}")
            tutor.status = wanted

    _audit(db, request, admin, "TUTOR_EDITED", tutor.email, "; ".join(changes) or "No change")
    db.commit()
    db.refresh(tutor)
    return _tutor_summary(db, tutor)


@router.post("/tutors/{tutor_id}/reset-password")
def reset_tutor_password(
    tutor_id: int,
    body: ResetPasswordBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    wants_generated = bool(body.generate)
    has_given = body.new_password is not None
    if wants_generated == has_given:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Give either new_password or set generate to true (not both, not neither).",
        )

    if has_given:
        new_password = body.new_password or ""
        error = validate_password_policy(new_password)
        if error is not None:
            _fail(status.HTTP_400_BAD_REQUEST, error)
    else:
        new_password = _generate_password()

    tutor.password_hash = hash_password(new_password)
    tutor.password_prompt_pending = True
    tutor.failed_attempts = 0
    tutor.locked_until = None
    _audit(
        db,
        request,
        admin,
        "TUTOR_PASSWORD_RESET",
        tutor.email,
        "Generated password" if wants_generated else "Password set by admin",
    )
    db.commit()

    result: dict = {"id": tutor.id, "email": tutor.email, "password_prompt_pending": True}
    if wants_generated:
        result["generated_password"] = new_password
    return result


@router.post("/tutors/{tutor_id}/archive")
def archive_tutor(
    tutor_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    if tutor.status != "SUSPENDED":
        _fail(status.HTTP_409_CONFLICT, "Only a SUSPENDED tutor can be archived. Suspend first.")
    tutor.status = "ARCHIVED"
    _audit(db, request, admin, "TUTOR_ARCHIVED", tutor.email)
    db.commit()
    return _tutor_summary(db, tutor)


@router.post("/tutors/{tutor_id}/restore")
def restore_tutor(
    tutor_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    if tutor.status != "ARCHIVED":
        _fail(status.HTTP_409_CONFLICT, "Only an ARCHIVED tutor can be restored.")
    tutor.status = "ACTIVE"
    _audit(db, request, admin, "TUTOR_RESTORED", tutor.email)
    db.commit()
    result = _tutor_summary(db, tutor)
    if result["transferred_to"] is not None:
        result["warning"] = (
            "This account is currently open to another tutor as an Additional Role. "
            "Both people can now work in it."
        )
    return result


@router.delete("/tutors/{tutor_id}")
def delete_tutor(
    tutor_id: int,
    request: Request,
    delete_content: bool = Query(default=False),
    confirm: str | None = Query(default=None),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    tutor = _get_tutor(db, tutor_id)
    counts = _content_counts(db, tutor.id)

    if counts["courses"] > 0:
        if not delete_content:
            _fail(
                status.HTTP_409_CONFLICT,
                f"This tutor owns {counts['courses']} course(s), {counts['students']} student "
                f"record(s) and {counts['exams']} exam(s). Transfer the account to another tutor "
                "first, or delete with delete_content=true and confirm set to the tutor's email.",
            )
        if (confirm or "").strip().lower() != tutor.email:
            _fail(
                status.HTTP_409_CONFLICT,
                "To delete the tutor together with all their content, set confirm to the tutor's email.",
            )
        db.execute(delete(Course).where(Course.tutor_id == tutor.id), execution_options=NO_SYNC)

    email = tutor.email
    db.execute(delete(User).where(User.id == tutor.id), execution_options=NO_SYNC)
    _audit(
        db,
        request,
        admin,
        "TUTOR_DELETED",
        email,
        f"Deleted with content: {counts}" if counts["courses"] > 0 else "Deleted (no content)",
    )
    db.commit()
    return {"deleted": True, "id": tutor_id, "email": email, "content_deleted": counts["courses"] > 0}


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


class TransferBody(BaseModel):
    to_tutor_id: int


def _content_counts(db: Session, tutor_id: int) -> dict:
    course_ids = select(Course.id).where(Course.tutor_id == tutor_id)
    exam_ids = select(Exam.id).where(Exam.course_id.in_(course_ids))
    return {
        "courses": int(db.scalar(select(func.count()).select_from(course_ids.subquery())) or 0),
        "students": int(
            db.scalar(
                select(func.count(func.distinct(Enrollment.student_id))).where(
                    Enrollment.course_id.in_(course_ids)
                )
            )
            or 0
        ),
        "exams": int(db.scalar(select(func.count()).select_from(exam_ids.subquery())) or 0),
        "questions": int(
            db.scalar(select(func.count(Question.id)).where(Question.exam_id.in_(exam_ids))) or 0
        ),
    }


def _has_content(db: Session, tutor_id: int) -> bool:
    """A tutor has content if they own courses or hold an active Additional Role."""
    owns = int(db.scalar(select(func.count(Course.id)).where(Course.tutor_id == tutor_id)) or 0)
    holds = int(
        db.scalar(
            select(func.count(AccountTransfer.id)).where(
                AccountTransfer.holder_id == tutor_id,
                AccountTransfer.active.is_(True),
                AccountTransfer.mode == MODE_ADDITIONAL_ROLE,
            )
        )
        or 0
    )
    return owns > 0 or holds > 0


def _check_target(db: Session, source: User, target_id: int) -> User:
    target = db.get(User, target_id)
    if target is None or target.role != "TUTOR":
        _fail(status.HTTP_404_NOT_FOUND, "The receiving tutor was not found (it must be a tutor).")
    if target.id == source.id:
        _fail(status.HTTP_400_BAD_REQUEST, "A tutor cannot be transferred to themselves.")
    if target.status != "ACTIVE":
        _fail(status.HTTP_409_CONFLICT, "The receiving tutor must be ACTIVE.")
    return target


def _transfer_dict(transfer: AccountTransfer, names: dict[int, str]) -> dict:
    return {
        "id": transfer.id,
        "account_id": transfer.account_id,
        "account_name": names.get(transfer.account_id),
        "holder_id": transfer.holder_id,
        "holder_name": names.get(transfer.holder_id),
        "mode": transfer.mode,
        "active": transfer.active,
        "created_at": _iso(transfer.created_at),
        "ended_at": _iso(transfer.ended_at),
    }


def _names(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()
    return {uid: name for uid, name in rows}


def _apply_transfer(db: Session, *, source: User, target: User, admin: User) -> AccountTransfer:
    """Apply the transfer rules from Section 4 of PROJECT_PLAN.md."""
    mode = MODE_ADDITIONAL_ROLE if _has_content(db, target.id) else MODE_MOVED
    now = utc_now()
    is_active = mode == MODE_ADDITIONAL_ROLE

    if mode == MODE_MOVED:
        needed = set(
            db.scalars(select(TutorSemester.semester_id).where(TutorSemester.tutor_id == source.id))
        ) | set(db.scalars(select(Course.semester_id).where(Course.tutor_id == source.id)))
        already = set(
            db.scalars(select(TutorSemester.semester_id).where(TutorSemester.tutor_id == target.id))
        )
        db.execute(
            update(Course).where(Course.tutor_id == source.id).values(tutor_id=target.id),
            execution_options=NO_SYNC,
        )
        for semester_id in sorted(needed - already):
            db.add(TutorSemester(tutor_id=target.id, semester_id=semester_id))

    source.status = "ARCHIVED"
    transfer = AccountTransfer(
        account_id=source.id,
        holder_id=target.id,
        mode=mode,
        created_by=admin.id,
        active=is_active,
        ended_at=None if is_active else now,
    )
    db.add(transfer)
    db.flush()
    return transfer


@router.get("/tutors/{tutor_id}/transfer-preview")
def transfer_preview(
    tutor_id: int,
    to: int = Query(...),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_tutor(db, tutor_id)
    target = _check_target(db, source, to)
    mode = MODE_ADDITIONAL_ROLE if _has_content(db, target.id) else MODE_MOVED
    return {
        "mode": mode,
        "source": {"id": source.id, "full_name": source.full_name, "email": source.email},
        "target": {"id": target.id, "full_name": target.full_name, "email": target.email},
        "content": _content_counts(db, source.id),
        "source_login_will_be_closed": True,
        "explanation": (
            "The receiving tutor will see an Additional Role box that opens this account."
            if mode == MODE_ADDITIONAL_ROLE
            else "The records will move into the receiving tutor's own account."
        ),
    }


@router.post("/tutors/{tutor_id}/transfer", status_code=status.HTTP_201_CREATED)
def transfer_tutor(
    tutor_id: int,
    body: TransferBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_tutor(db, tutor_id)
    target = _check_target(db, source, body.to_tutor_id)
    already = db.scalar(
        select(AccountTransfer.id).where(
            AccountTransfer.account_id == source.id,
            AccountTransfer.active.is_(True),
            AccountTransfer.mode == MODE_ADDITIONAL_ROLE,
        )
    )
    if already is not None:
        _fail(
            status.HTTP_409_CONFLICT,
            "This account is already transferred. Use the re-assign option instead.",
        )
    transfer = _apply_transfer(db, source=source, target=target, admin=admin)
    _audit(
        db,
        request,
        admin,
        "TUTOR_TRANSFERRED",
        source.email,
        f"To {target.email}; mode {transfer.mode}",
    )
    db.commit()
    return _transfer_dict(transfer, _names(db, {source.id, target.id}))


@router.get("/transfers")
def list_transfers(
    active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    filters = []
    if active is not None:
        filters.append(AccountTransfer.active.is_(active))
    total = int(db.scalar(select(func.count(AccountTransfer.id)).where(*filters)) or 0)
    rows = db.scalars(
        select(AccountTransfer)
        .where(*filters)
        .order_by(AccountTransfer.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    names = _names(db, {t.account_id for t in rows} | {t.holder_id for t in rows})
    return _paged([_transfer_dict(t, names) for t in rows], total, page, page_size)


@router.post("/transfers/{transfer_id}/reassign", status_code=status.HTTP_201_CREATED)
def reassign_transfer(
    transfer_id: int,
    body: TransferBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    transfer = db.get(AccountTransfer, transfer_id)
    if transfer is None:
        _fail(status.HTTP_404_NOT_FOUND, "Transfer not found.")
    if not transfer.active or transfer.mode != MODE_ADDITIONAL_ROLE:
        _fail(
            status.HTTP_409_CONFLICT,
            "Only an active Additional Role transfer can be re-assigned.",
        )
    account = db.get(User, transfer.account_id)
    if account is None:
        _fail(status.HTTP_404_NOT_FOUND, "The transferred account no longer exists.")
    target = _check_target(db, account, body.to_tutor_id)
    if target.id == transfer.holder_id:
        _fail(status.HTTP_409_CONFLICT, "That tutor already holds this account.")

    previous_holder = transfer.holder_id
    transfer.active = False
    transfer.ended_at = utc_now()
    db.flush()
    new_transfer = _apply_transfer(db, source=account, target=target, admin=admin)
    _audit(
        db,
        request,
        admin,
        "TUTOR_REASSIGNED",
        account.email,
        f"From holder_id={previous_holder} to {target.email}; mode {new_transfer.mode}",
    )
    db.commit()
    return _transfer_dict(new_transfer, _names(db, {account.id, target.id}))


# ---------------------------------------------------------------------------
# Student matric tools
# ---------------------------------------------------------------------------


class StudentPatch(BaseModel):
    matric_number: str | None = None
    surname: str | None = None
    other_names: str | None = None
    department: str | None = None
    level: int | None = None


def _normalise_matric(raw: str) -> str:
    return raw.strip().upper()


def _student_row(student: Student, enrolled: int, attempts: int) -> dict:
    return {
        "id": student.id,
        "matric_number": student.matric_number,
        "surname": student.surname,
        "other_names": student.other_names,
        "department": student.department,
        "level": student.level,
        "courses_enrolled": enrolled,
        "attempts": attempts,
    }


def _student_counts(db: Session, student_id: int) -> tuple[int, int]:
    enrolled = int(
        db.scalar(select(func.count()).select_from(Enrollment).where(Enrollment.student_id == student_id))
        or 0
    )
    attempts = int(
        db.scalar(select(func.count(ExamAttempt.id)).where(ExamAttempt.student_id == student_id)) or 0
    )
    return enrolled, attempts


@router.get("/students")
def search_students(
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    filters = []
    if q is not None and q.strip():
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Student.matric_number.ilike(term),
                Student.surname.ilike(term),
                Student.other_names.ilike(term),
            )
        )
    total = int(db.scalar(select(func.count(Student.id)).where(*filters)) or 0)
    students = db.scalars(
        select(Student)
        .where(*filters)
        .order_by(Student.matric_number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = []
    for student in students:
        enrolled, attempts = _student_counts(db, student.id)
        items.append(_student_row(student, enrolled, attempts))
    return _paged(items, total, page, page_size)


@router.patch("/students/{student_id}")
def correct_student(
    student_id: int,
    body: StudentPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    student = db.get(Student, student_id)
    if student is None:
        _fail(status.HTTP_404_NOT_FOUND, "Student not found.")
    changes: list[str] = []

    if body.matric_number is not None:
        matric = _normalise_matric(body.matric_number)
        if not matric:
            _fail(status.HTTP_400_BAD_REQUEST, "Matric number cannot be empty.")
        clash = db.scalar(
            select(Student.id).where(Student.matric_number == matric, Student.id != student.id)
        )
        if clash is not None:
            _fail(status.HTTP_409_CONFLICT, f"Matric number {matric} already belongs to another student.")
        if matric != student.matric_number:
            changes.append(f"matric {student.matric_number} -> {matric}")
            student.matric_number = matric
    if body.surname is not None:
        surname = _clean(body.surname)
        if not surname:
            _fail(status.HTTP_400_BAD_REQUEST, "Surname cannot be empty.")
        changes.append("surname")
        student.surname = surname  # type: ignore[assignment]
    if body.other_names is not None:
        other = _clean(body.other_names)
        if not other:
            _fail(status.HTTP_400_BAD_REQUEST, "Other names cannot be empty.")
        changes.append("other names")
        student.other_names = other  # type: ignore[assignment]
    if body.department is not None:
        student.department = _clean(body.department)
        changes.append("department")
    if "level" in body.model_fields_set:
        if body.level is not None and body.level not in VALID_LEVELS:
            _fail(status.HTTP_400_BAD_REQUEST, "Level must be 100, 200, 300, 400 or 500.")
        student.level = body.level
        changes.append("level")

    _audit(db, request, admin, "STUDENT_CORRECTED", student.matric_number, "; ".join(changes) or "No change")
    db.commit()
    db.refresh(student)
    enrolled, attempts = _student_counts(db, student.id)
    return _student_row(student, enrolled, attempts)


@router.delete("/students/{student_id}")
def delete_student(
    student_id: int,
    request: Request,
    force: bool = Query(default=False),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    student = db.get(Student, student_id)
    if student is None:
        _fail(status.HTTP_404_NOT_FOUND, "Student not found.")
    enrolled, attempts = _student_counts(db, student.id)
    if attempts > 0 and not force:
        _fail(
            status.HTTP_409_CONFLICT,
            f"This student has {attempts} exam attempt(s). Deleting would remove their results. "
            "Use force=true to delete anyway.",
        )
    matric = student.matric_number
    db.execute(delete(Student).where(Student.id == student.id), execution_options=NO_SYNC)
    _audit(
        db,
        request,
        admin,
        "STUDENT_DELETED",
        matric,
        f"Enrolments removed: {enrolled}; attempts removed: {attempts}",
    )
    db.commit()
    return {"deleted": True, "id": student_id, "matric_number": matric}


# ---------------------------------------------------------------------------
# Departments (v1.3 Fix 2)
# ---------------------------------------------------------------------------


class DepartmentBody(BaseModel):
    name: str


def _department_usage(db: Session, dept_name: str, dept_norm: str) -> dict[str, int]:
    """Count rows referencing this department ignoring case and outer spaces."""
    user_count = int(
        db.scalar(
            select(func.count(User.id)).where(
                User.department.is_not(None),
                func.lower(func.trim(User.department)) == dept_norm,
            )
        )
        or 0
    )
    course_count = int(
        db.scalar(
            select(func.count(Course.id)).where(
                Course.department.is_not(None),
                func.lower(func.trim(Course.department)) == dept_norm,
            )
        )
        or 0
    )
    student_count = int(
        db.scalar(
            select(func.count(Student.id)).where(
                Student.department.is_not(None),
                func.lower(func.trim(Student.department)) == dept_norm,
            )
        )
        or 0
    )
    return {
        "users": user_count,
        "courses": course_count,
        "students": student_count,
        "total": user_count + course_count + student_count,
    }


def _department_dict(db: Session, dept: Department) -> dict:
    usage = _department_usage(db, dept.name, dept.name_norm)
    return {
        "id": dept.id,
        "name": dept.name,
        "created_at": _iso(dept.created_at),
        "usage": usage,
    }


@router.get("/departments")
def list_admin_departments(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    rows = db.scalars(select(Department).order_by(Department.name_norm.asc())).all()
    return {"items": [_department_dict(db, d) for d in rows]}


@router.post("/departments", status_code=status.HTTP_201_CREATED)
def create_department(
    body: DepartmentBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    display, norm = normalize_department_name(body.name)
    if not display:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name is required.")
    if len(display) > 255:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name must be at most 255 characters.")
    existing = db.scalar(select(Department).where(Department.name_norm == norm))
    if existing is not None:
        _fail(status.HTTP_409_CONFLICT, f"Department '{existing.name}' already exists.")
    dept = Department(name=display, name_norm=norm)
    db.add(dept)
    db.flush()
    _audit(db, request, admin, "DEPARTMENT_CREATED", dept.name, f"id={dept.id}")
    db.commit()
    db.refresh(dept)
    return _department_dict(db, dept)


@router.patch("/departments/{department_id}")
def rename_department(
    department_id: int,
    body: DepartmentBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    dept = db.get(Department, department_id)
    if dept is None:
        _fail(status.HTTP_404_NOT_FOUND, "Department not found.")
    display, norm = normalize_department_name(body.name)
    if not display:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name is required.")
    if len(display) > 255:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name must be at most 255 characters.")
    clash = db.scalar(
        select(Department).where(Department.name_norm == norm, Department.id != department_id)
    )
    if clash is not None:
        _fail(status.HTTP_409_CONFLICT, f"Department '{clash.name}' already exists.")

    old_name = dept.name
    old_norm = dept.name_norm
    dept.name = display
    dept.name_norm = norm

    # Keep stored text values consistent across users, courses, and students.
    db.execute(
        update(User)
        .where(User.department.is_not(None), func.lower(func.trim(User.department)) == old_norm)
        .values(department=display),
        execution_options=NO_SYNC,
    )
    db.execute(
        update(Course)
        .where(Course.department.is_not(None), func.lower(func.trim(Course.department)) == old_norm)
        .values(department=display),
        execution_options=NO_SYNC,
    )
    db.execute(
        update(Student)
        .where(Student.department.is_not(None), func.lower(func.trim(Student.department)) == old_norm)
        .values(department=display),
        execution_options=NO_SYNC,
    )

    _audit(db, request, admin, "DEPARTMENT_RENAMED", display, f"Was '{old_name}'")
    db.commit()
    db.refresh(dept)
    return _department_dict(db, dept)


@router.delete("/departments/{department_id}")
def delete_department(
    department_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    dept = db.get(Department, department_id)
    if dept is None:
        _fail(status.HTTP_404_NOT_FOUND, "Department not found.")
    usage = _department_usage(db, dept.name, dept.name_norm)
    if usage["total"] > 0:
        parts = []
        if usage["users"]:
            parts.append(f"{usage['users']} tutor(s)/user(s)")
        if usage["courses"]:
            parts.append(f"{usage['courses']} course(s)")
        if usage["students"]:
            parts.append(f"{usage['students']} student(s)")
        _fail(
            status.HTTP_409_CONFLICT,
            f"Cannot delete '{dept.name}' because it is still used by {', '.join(parts)}.",
        )
    name = dept.name
    db.delete(dept)
    _audit(db, request, admin, "DEPARTMENT_DELETED", name, f"id={department_id}")
    db.commit()
    return {"deleted": True, "id": department_id, "name": name}


# ---------------------------------------------------------------------------
# Course Catalogue & Claiming Management (v1.3 Fix 2)
# ---------------------------------------------------------------------------


class AdminCourseCreateBody(BaseModel):
    code: str
    title: str
    department: str | None = None
    semester_id: int


class AdminCourseReassignBody(BaseModel):
    tutor_id: int


def _admin_course_row(db: Session, course: Course) -> dict:
    sem = db.get(Semester, course.semester_id)
    sess = db.get(AcademicSession, sem.session_id) if sem else None
    tutor = db.get(User, course.tutor_id) if course.tutor_id is not None else None
    student_count = int(
        db.scalar(select(func.count(Enrollment.student_id)).where(Enrollment.course_id == course.id))
        or 0
    )
    exam_count = int(
        db.scalar(select(func.count(Exam.id)).where(Exam.course_id == course.id)) or 0
    )
    return {
        "id": course.id,
        "code": course.code,
        "title": course.title,
        "department": course.department,
        "semester_id": course.semester_id,
        "semester_name": sem.name if sem else "",
        "session_id": sess.id if sess else None,
        "session_name": sess.name if sess else "",
        "tutor_id": course.tutor_id,
        "tutor_name": tutor.full_name if tutor else None,
        "tutor_email": tutor.email if tutor else None,
        "claimed": course.tutor_id is not None,
        "registration_open": bool(course.registration_open),
        "student_count": student_count,
        "exam_count": exam_count,
        "created_at": _iso(course.created_at),
    }


@router.get("/courses")
def list_admin_courses(
    session_id: int | None = Query(default=None),
    semester_id: int | None = Query(default=None),
    claim_status: str = Query(default="all"),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    query = (
        select(Course)
        .join(Semester, Semester.id == Course.semester_id)
        .join(AcademicSession, AcademicSession.id == Semester.session_id)
    )
    if semester_id is not None:
        query = query.where(Course.semester_id == semester_id)
    if session_id is not None:
        query = query.where(Semester.session_id == session_id)
    st = (claim_status or "all").strip().lower()
    if st == "claimed":
        query = query.where(Course.tutor_id.is_not(None))
    elif st == "unclaimed":
        query = query.where(Course.tutor_id.is_(None))
    query = query.order_by(AcademicSession.name.desc(), Semester.id.asc(), Course.code.asc())
    rows = db.scalars(query).all()
    return {"items": [_admin_course_row(db, c) for c in rows]}


@router.post("/courses", status_code=status.HTTP_201_CREATED)
def create_catalogue_course(
    body: AdminCourseCreateBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    sem = db.get(Semester, body.semester_id)
    if sem is None:
        _fail(status.HTTP_404_NOT_FOUND, f"{period_label(get_period_type(db))} not found.")

    code, code_norm = normalize_course_code(body.code)
    title = (body.title or "").strip()
    if not code or not code_norm:
        _fail(status.HTTP_400_BAD_REQUEST, "Course code is required.")
    if not title:
        _fail(status.HTTP_400_BAD_REQUEST, "Course title is required.")

    p_label = period_label(get_period_type(db)).lower()
    existing = db.scalar(
        select(Course).where(
            Course.semester_id == body.semester_id,
            Course.code_norm == code_norm,
        )
    )
    if existing is not None:
        _fail(
            status.HTTP_409_CONFLICT,
            f"A course with code '{existing.code}' already exists in this session and {p_label}.",
        )

    dept_obj, _ = ensure_department(db, body.department)
    course = Course(
        semester_id=body.semester_id,
        tutor_id=None,
        code=code,
        code_norm=code_norm,
        title=title,
        department=dept_obj.name if dept_obj is not None else None,
        registration_open=False,
    )
    db.add(course)
    db.flush()
    _audit(
        db,
        request,
        admin,
        "CATALOGUE_COURSE_CREATED",
        course.code,
        f"title={course.title}; semester_id={course.semester_id}; unclaimed",
    )
    db.commit()
    db.refresh(course)
    return _admin_course_row(db, course)


@router.post("/courses/{course_id}/release")
def release_course(
    course_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if course is None:
        _fail(status.HTTP_404_NOT_FOUND, "Course not found.")
    old_tutor = db.get(User, course.tutor_id) if course.tutor_id is not None else None
    course.tutor_id = None
    _audit(
        db,
        request,
        admin,
        "COURSE_RELEASED",
        course.code,
        f"Released from {old_tutor.email if old_tutor else 'unclaimed'}",
    )
    db.commit()
    db.refresh(course)
    return _admin_course_row(db, course)


@router.post("/courses/{course_id}/reassign")
def reassign_course(
    course_id: int,
    body: AdminCourseReassignBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if course is None:
        _fail(status.HTTP_404_NOT_FOUND, "Course not found.")
    target = _get_tutor(db, body.tutor_id)
    if target.status == "ARCHIVED":
        _fail(status.HTTP_409_CONFLICT, "Cannot assign a course to an archived tutor.")

    # Ensure target tutor is assigned to that semester/term so they can see the course.
    link = db.get(TutorSemester, (target.id, course.semester_id))
    if link is None:
        db.add(TutorSemester(tutor_id=target.id, semester_id=course.semester_id))

    old_tutor = db.get(User, course.tutor_id) if course.tutor_id is not None else None
    course.tutor_id = target.id
    _audit(
        db,
        request,
        admin,
        "COURSE_REASSIGNED",
        course.code,
        f"From {old_tutor.email if old_tutor else 'unclaimed'} to {target.email}",
    )
    db.commit()
    db.refresh(course)
    return _admin_course_row(db, course)
