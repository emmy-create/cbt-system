"""Tutor portal API routes under /api/tutor (Phase 3A)."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
import re
from threading import Lock
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from openpyxl import Workbook, load_workbook
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from server.app.audit import record_audit
from server.app.catalog_helpers import (
    ensure_department,
    get_period_type,
    normalize_course_code,
    normalize_department_name,
    period_label,
)
from server.app.licensing import ensure_licence_allows_write, ensure_student_limit
from server.app.deps import get_client_ip, get_db, get_settings_dep, require_tutor
from server.app.click_to_place import (
    CLICK_TO_PLACE_TYPE,
    parse_config as parse_ctp_config,
    validate_and_build_config as validate_ctp_config,
)
from server.app.hot_area import (
    HOT_AREA_TYPE,
    detect_boxes as detect_hot_area_boxes,
    parse_config as parse_ha_config,
    validate_and_build_config as validate_ha_config,
)
from server.app.question_images import (
    MAX_QUESTION_IMAGE_BYTES,
    SLOT_TO_COLUMN,
    collect_question_image_names,
    delete_question_image_file,
    detect_image_format,
    image_url_for,
    normalize_slot,
    read_and_save_question_image,
)
from server.app.models import (
    AcademicSession,
    AccountTransfer,
    Course,
    Department,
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
from server.app.exam_engine import load_grade_scale
from server.app.results_export import (
    ExportExamBlock,
    ExportStudentRow,
    build_content_disposition,
    build_export_filename,
    compute_grade,
    export_course_all_exams_xlsx,
    export_single_exam_xlsx,
    format_local_datetime,
    order_rows_absentees_last,
)
from server.app.security import (
    hash_password,
    normalize_email,
    validate_email,
    validate_password_policy,
    verify_password,
)


router = APIRouter(prefix="/api/tutor", tags=["tutor"])

SUBMITTED_STATES = ("SUBMITTED", "AUTO_SUBMITTED")
IN_SESSION_STATES = ("IN_PROGRESS", "PAUSED")
VALID_EXAM_TYPES = {
    "CA": "CA",
    "QUIZ": "Quiz",
    "ASSIGNMENT": "Assignment",
    "EXAM": "Exam",
}
VALID_QUESTION_TYPES = {"MULTIPLE_CHOICE", "TRUE_FALSE", CLICK_TO_PLACE_TYPE, HOT_AREA_TYPE}
VALID_MC_OPTIONS = {"A", "B", "C", "D"}
VALID_TF_OPTIONS = {"A", "B"}
VALID_LEVELS = {100, 200, 300, 400, 500}
MAX_EXCEL_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_TXT_UPLOAD_BYTES = 2 * 1024 * 1024

_LAST_SEMESTER_CHOICE: dict[tuple[int, int], int] = {}
_LAST_SEMESTER_LOCK = Lock()


# ---------------------------------------------------------------------------
# Helpers: errors, audit, scope, semesters, normalisation
# ---------------------------------------------------------------------------


def _fail(code: int, message: str) -> None:
    raise HTTPException(status_code=code, detail=message)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def normalize_matric(raw: str) -> str:
    """Normalize a matric number by trimming whitespace and uppercasing."""
    return raw.strip().upper()


def _split_full_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in full_name.strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _full_name(student: Student) -> str:
    return f"{student.surname} {student.other_names}".strip()


def _audit(
    db: Session,
    *,
    actor: User,
    effective_account: User,
    is_additional_role: bool,
    action: str,
    target: str | None,
    detail: str | None,
    request: Request,
) -> None:
    full_detail = detail or ""
    if is_additional_role:
        prefix = f"[Additional Role: {effective_account.full_name} ({effective_account.email})]"
        full_detail = f"{prefix} {full_detail}".strip()
    record_audit(
        db,
        user_id=actor.id,
        action=action,
        target=target,
        detail=full_detail or None,
        ip=get_client_ip(request),
    )


def _resolve_tutor_account(
    db: Session,
    current_user: User,
    account_id: int | None,
) -> tuple[User, bool]:
    """Return (effective_account, is_additional_role) or raise 403."""
    if account_id is None or account_id == current_user.id:
        return current_user, False

    transfer = db.scalar(
        select(AccountTransfer).where(
            AccountTransfer.account_id == account_id,
            AccountTransfer.holder_id == current_user.id,
            AccountTransfer.mode == "ADDITIONAL_ROLE",
            AccountTransfer.active.is_(True),
        )
    )
    if transfer is None:
        _fail(status.HTTP_403_FORBIDDEN, "You do not have access to that tutor account.")

    target = db.get(User, account_id)
    if target is None or target.role != "TUTOR":
        _fail(status.HTTP_404_NOT_FOUND, "Transferred tutor account not found.")
    return target, True


def _get_assigned_semesters(db: Session, tutor_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Semester, AcademicSession)
        .join(TutorSemester, TutorSemester.semester_id == Semester.id)
        .join(AcademicSession, AcademicSession.id == Semester.session_id)
        .where(TutorSemester.tutor_id == tutor_id)
        .order_by(AcademicSession.created_at.desc(), Semester.id.asc())
    ).all()
    return [
        {
            "semester_id": sem.id,
            "semester_name": sem.name,
            "session_id": sess.id,
            "session_name": sess.name,
            "label": f"{sess.name} - {sem.name}",
        }
        for sem, sess in rows
    ]


def _ensure_assigned_semester(db: Session, tutor_id: int, semester_id: int) -> dict[str, Any]:
    assigned = _get_assigned_semesters(db, tutor_id)
    for item in assigned:
        if item["semester_id"] == semester_id:
            return item
    _fail(
        status.HTTP_403_FORBIDDEN,
        "You are not assigned to the selected session and semester.",
    )
    raise AssertionError("unreachable")


def _get_last_semester(actor_id: int, account_id: int) -> int | None:
    with _LAST_SEMESTER_LOCK:
        return _LAST_SEMESTER_CHOICE.get((actor_id, account_id))


def _set_last_semester(actor_id: int, account_id: int, semester_id: int) -> None:
    with _LAST_SEMESTER_LOCK:
        _LAST_SEMESTER_CHOICE[(actor_id, account_id)] = semester_id


def _get_owned_course(
    db: Session,
    course_id: int,
    effective_account: User,
    semester_id: int | None = None,
) -> Course:
    course = db.get(Course, course_id)
    if course is None or course.tutor_id != effective_account.id:
        _fail(status.HTTP_404_NOT_FOUND, "Course not found.")
    assert course is not None
    if semester_id is not None and course.semester_id != semester_id:
        _fail(status.HTTP_404_NOT_FOUND, "Course does not belong to the selected semester.")
    return course


def _get_owned_exam(
    db: Session,
    exam_id: int,
    effective_account: User,
    semester_id: int | None = None,
) -> Exam:
    exam = db.get(Exam, exam_id)
    if exam is None:
        _fail(status.HTTP_404_NOT_FOUND, "Exam not found.")
    assert exam is not None
    course = db.get(Course, exam.course_id)
    if course is None or course.tutor_id != effective_account.id:
        _fail(status.HTTP_404_NOT_FOUND, "Exam not found.")
    assert course is not None
    if semester_id is not None and course.semester_id != semester_id:
        _fail(status.HTTP_404_NOT_FOUND, "Exam does not belong to the selected semester.")
    return exam


def _get_owned_question(
    db: Session,
    question_id: int,
    effective_account: User,
) -> Question:
    question = db.get(Question, question_id)
    if question is None:
        _fail(status.HTTP_404_NOT_FOUND, "Question not found.")
    assert question is not None
    _get_owned_exam(db, question.exam_id, effective_account)
    return question


def _institution_name(db: Session) -> str:
    inst = db.scalar(select(InstitutionSettings).limit(1))
    return inst.name if inst and inst.name else "NEW HORIZONS"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class CourseCreateRequest(BaseModel):
    code: str
    title: str
    department: str | None = None
    semester_id: int
    registration_open: bool = False


class CourseRegistrationToggleRequest(BaseModel):
    registration_open: bool | None = None


class ExamPayload(BaseModel):
    course_id: int
    title: str
    type: str
    duration_minutes: int
    total_marks: float
    pass_mark: float
    instructions: str | None = None
    show_count: int | None = None
    shuffle_questions: bool = True
    shuffle_options: bool = True
    allow_review: bool = False
    start_at: datetime | None = None
    end_at: datetime | None = None


class ExamUpdatePayload(BaseModel):
    title: str
    type: str
    duration_minutes: int
    total_marks: float
    pass_mark: float
    instructions: str | None = None
    show_count: int | None = None
    shuffle_questions: bool = True
    shuffle_options: bool = True
    allow_review: bool = False
    start_at: datetime | None = None
    end_at: datetime | None = None


class QuestionPayload(BaseModel):
    type: str
    text: str
    option_a: str | None = None
    option_b: str | None = None
    option_c: str | None = None
    option_d: str | None = None
    correct_option: str = ""
    marks: float = 1.0
    mode: str | None = None
    items: list[Any] | None = None
    distractors: list[Any] | None = None
    boxes: list[Any] | None = None
    show_outlines: bool = True


class BulkQuestionTextRequest(BaseModel):
    text: str


class StudentUpdateRequest(BaseModel):
    matric_number: str
    surname: str | None = None
    other_names: str | None = None
    full_name: str | None = None
    department: str | None = None
    level: int | None = None


class BulkDeleteStudentsRequest(BaseModel):
    student_ids: list[int]


class ProfileUpdateRequest(BaseModel):
    full_name: str
    phone: str | None = None
    # Accepted for backwards compatibility but strictly ignored by the server:
    email: str | None = None
    department: str | None = None
    role: str | None = None


class TutorChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


# ---------------------------------------------------------------------------
# 1. Dashboard & Additional Roles
# ---------------------------------------------------------------------------


def _course_card(db: Session, course: Course) -> dict[str, Any]:
    sem = db.get(Semester, course.semester_id)
    sess = db.get(AcademicSession, sem.session_id) if sem else None
    student_count = int(
        db.scalar(
            select(func.count(Enrollment.student_id)).where(Enrollment.course_id == course.id)
        )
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
        "registration_open": bool(course.registration_open),
        "student_count": student_count,
        "exam_count": exam_count,
        "created_at": _iso(course.created_at),
    }


@router.get("/dashboard")
def tutor_dashboard(
    semester_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return tutor dashboard: assigned semesters, counts, course cards, and Additional Roles."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    assigned_semesters = _get_assigned_semesters(db, effective_account.id)
    assigned_ids = {s["semester_id"] for s in assigned_semesters}

    selected_semester_id: int | None = None
    if semester_id is not None:
        if semester_id not in assigned_ids:
            _fail(
                status.HTTP_403_FORBIDDEN,
                "You are not assigned to the selected session and semester.",
            )
        selected_semester_id = semester_id
        _set_last_semester(current_user.id, effective_account.id, semester_id)
    elif assigned_semesters:
        remembered = _get_last_semester(current_user.id, effective_account.id)
        if remembered in assigned_ids:
            selected_semester_id = remembered
        else:
            selected_semester_id = assigned_semesters[0]["semester_id"]
            _set_last_semester(current_user.id, effective_account.id, selected_semester_id)

    course_cards: list[dict[str, Any]] = []
    total_courses = 0
    students_enrolled = 0
    students_took_exam = 0
    total_exams = 0
    active_exams = 0

    if selected_semester_id is not None:
        courses = list(
            db.scalars(
                select(Course)
                .where(
                    Course.tutor_id == effective_account.id,
                    Course.semester_id == selected_semester_id,
                )
                .order_by(Course.code.asc(), Course.id.asc())
            ).all()
        )
        total_courses = len(courses)
        course_ids = [c.id for c in courses]
        course_cards = [_course_card(db, c) for c in courses]

        if course_ids:
            students_enrolled = int(
                db.scalar(
                    select(func.count(func.distinct(Enrollment.student_id))).where(
                        Enrollment.course_id.in_(course_ids)
                    )
                )
                or 0
            )
            exam_ids_q = select(Exam.id).where(Exam.course_id.in_(course_ids))
            students_took_exam = int(
                db.scalar(
                    select(func.count(func.distinct(ExamAttempt.student_id))).where(
                        ExamAttempt.exam_id.in_(exam_ids_q),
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
            total_exams = int(sum(exam_counts.values()))

    transfer_rows = db.execute(
        select(AccountTransfer, User)
        .join(User, User.id == AccountTransfer.account_id)
        .where(
            AccountTransfer.holder_id == current_user.id,
            AccountTransfer.mode == "ADDITIONAL_ROLE",
            AccountTransfer.active.is_(True),
        )
        .order_by(AccountTransfer.created_at.asc())
    ).all()
    additional_roles = [
        {
            "account_id": acct.id,
            "full_name": acct.full_name,
            "email": acct.email,
            "department": acct.department,
            "label": f"Additional Role: {acct.full_name}",
        }
        for _tr, acct in transfer_rows
    ]

    return {
        "working_as": {
            "account_id": effective_account.id,
            "full_name": effective_account.full_name,
            "email": effective_account.email,
            "is_additional_role": is_additional_role,
        },
        "assigned_semesters": assigned_semesters,
        "selected_semester_id": selected_semester_id,
        "counts": {
            "total_courses": total_courses,
            "students_enrolled": students_enrolled,
            "students_took_exams": students_took_exam,
            "not_taken": max(students_enrolled - students_took_exam, 0),
            "total_exams": total_exams,
            "active_exams": active_exams,
        },
        "courses": course_cards,
        "additional_roles": additional_roles,
    }


@router.post("/dismiss-password-prompt")
def dismiss_password_prompt(
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dismiss the optional first-login password change prompt."""
    current_user.password_prompt_pending = False
    db.commit()
    return {"password_prompt_pending": False}


# ---------------------------------------------------------------------------
# 2. Courses
# ---------------------------------------------------------------------------


@router.get("/courses")
def list_courses(
    semester_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List courses for the tutor in the given (or remembered) semester."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    assigned = _get_assigned_semesters(db, effective_account.id)
    assigned_ids = {s["semester_id"] for s in assigned}

    target_sem_id = semester_id
    if target_sem_id is None:
        remembered = _get_last_semester(current_user.id, effective_account.id)
        if remembered in assigned_ids:
            target_sem_id = remembered
        elif assigned:
            target_sem_id = assigned[0]["semester_id"]

    if target_sem_id is None:
        return {"semester_id": None, "items": []}

    if target_sem_id not in assigned_ids:
        _fail(
            status.HTTP_403_FORBIDDEN,
            "You are not assigned to the selected session and semester.",
        )

    _set_last_semester(current_user.id, effective_account.id, target_sem_id)
    courses = list(
        db.scalars(
            select(Course)
            .where(
                Course.tutor_id == effective_account.id,
                Course.semester_id == target_sem_id,
            )
            .order_by(Course.code.asc(), Course.id.asc())
        ).all()
    )
    return {
        "semester_id": target_sem_id,
        "items": [_course_card(db, c) for c in courses],
    }


class DepartmentQuickAddRequest(BaseModel):
    name: str


class CourseClaimRequest(BaseModel):
    course_id: int


@router.post("/departments", status_code=status.HTTP_201_CREATED)
def tutor_add_department(
    payload: DepartmentQuickAddRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Allow tutors to add a new department from the 'Add new department...' dropdown option."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    display, norm = normalize_department_name(payload.name)
    if not display:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name is required.")
    if len(display) > 255:
        _fail(status.HTTP_400_BAD_REQUEST, "Department name must be at most 255 characters.")
    existing = db.scalar(select(Department).where(Department.name_norm == norm))
    if existing is not None:
        _fail(
            status.HTTP_409_CONFLICT,
            f"Department '{existing.name}' already exists.",
        )
    dept = Department(name=display, name_norm=norm)
    db.add(dept)
    db.flush()
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="DEPARTMENT_CREATED",
        target=f"department:{dept.id}",
        detail=f"Tutor added department '{dept.name}'",
        request=request,
    )
    db.commit()
    return {"id": dept.id, "name": dept.name}


@router.get("/catalogue")
def list_unclaimed_catalogue(
    semester_id: int = Query(..., ge=1),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return unclaimed catalogue courses for the selected session and period."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    _ensure_assigned_semester(db, effective_account.id, semester_id)
    courses = list(
        db.scalars(
            select(Course)
            .where(Course.semester_id == semester_id, Course.tutor_id.is_(None))
            .order_by(Course.code.asc(), Course.id.asc())
        ).all()
    )
    return {
        "semester_id": semester_id,
        "items": [
            {
                "id": c.id,
                "code": c.code,
                "title": c.title,
                "department": c.department,
                "semester_id": c.semester_id,
            }
            for c in courses
        ],
    }


@router.post("/courses/claim", status_code=status.HTTP_200_OK)
def claim_catalogue_course(
    payload: CourseClaimRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Claim an unclaimed catalogue course for the current tutor in that session and period."""
    ensure_licence_allows_write(request, "claim a course")
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = db.get(Course, payload.course_id)
    if course is None:
        _fail(status.HTTP_404_NOT_FOUND, "Course not found.")
    assert course is not None
    _ensure_assigned_semester(db, effective_account.id, course.semester_id)

    if course.tutor_id is not None:
        _fail(
            status.HTTP_409_CONFLICT,
            f"Course '{course.code}' has already been claimed by another tutor.",
        )

    course.tutor_id = effective_account.id
    _set_last_semester(current_user.id, effective_account.id, course.semester_id)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="COURSE_CLAIMED",
        target=f"course:{course.id}",
        detail=f"Claimed catalogue course {course.code} ({course.title})",
        request=request,
    )
    db.commit()
    db.refresh(course)
    return _course_card(db, course)


@router.post("/courses", status_code=status.HTTP_201_CREATED)
def create_course(
    payload: CourseCreateRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a course within an assigned semester/term."""
    ensure_licence_allows_write(request, "create a new course")
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    _ensure_assigned_semester(db, effective_account.id, payload.semester_id)

    code, code_norm = normalize_course_code(payload.code)
    title = payload.title.strip()
    if not code or not code_norm:
        _fail(status.HTTP_400_BAD_REQUEST, "Course code is required.")
    if not title:
        _fail(status.HTTP_400_BAD_REQUEST, "Course title is required.")

    p_label = period_label(get_period_type(db)).lower()
    existing = db.scalar(
        select(Course).where(
            Course.semester_id == payload.semester_id,
            Course.code_norm == code_norm,
        )
    )
    if existing is not None:
        _fail(
            status.HTTP_409_CONFLICT,
            f"A course with code '{existing.code}' already exists in this session and {p_label}.",
        )

    dept_obj, _ = ensure_department(db, payload.department)
    course = Course(
        semester_id=payload.semester_id,
        tutor_id=effective_account.id,
        code=code,
        code_norm=code_norm,
        title=title,
        department=dept_obj.name if dept_obj is not None else None,
        registration_open=bool(payload.registration_open),
    )
    db.add(course)
    db.flush()
    _set_last_semester(current_user.id, effective_account.id, payload.semester_id)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_CREATE_COURSE",
        target=f"course:{course.id}",
        detail=f"{course.code} - {course.title} (semester_id={course.semester_id})",
        request=request,
    )
    db.commit()
    db.refresh(course)
    return _course_card(db, course)


@router.patch("/courses/{course_id}/registration")
def toggle_course_registration(
    course_id: int,
    request: Request,
    payload: CourseRegistrationToggleRequest | None = None,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Toggle or set the Registration Open flag for a course."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    if payload is not None and payload.registration_open is not None:
        course.registration_open = bool(payload.registration_open)
    else:
        course.registration_open = not bool(course.registration_open)

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_TOGGLE_REGISTRATION",
        target=f"course:{course.id}",
        detail=f"registration_open={course.registration_open}",
        request=request,
    )
    db.commit()
    return _course_card(db, course)


@router.delete("/courses/{course_id}")
def delete_course(
    course_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete a course owned by the tutor."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    code = course.code
    db.delete(course)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_DELETE_COURSE",
        target=f"course:{course_id}",
        detail=f"Deleted course {code}",
        request=request,
    )
    db.commit()
    return {"deleted": True, "course_id": course_id}


# ---------------------------------------------------------------------------
# 3. Exams
# ---------------------------------------------------------------------------


def _normalize_exam_type(raw: str) -> str:
    cleaned = raw.strip().upper()
    if cleaned not in VALID_EXAM_TYPES:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Exam type must be one of: CA, Quiz, Assignment, Exam.",
        )
    return VALID_EXAM_TYPES[cleaned]


def _validate_exam_fields(
    *,
    title: str,
    exam_type: str,
    duration_minutes: int,
    total_marks: float,
    pass_mark: float,
    show_count: int | None,
    start_at: datetime | None,
    end_at: datetime | None,
) -> tuple[str, str]:
    clean_title = title.strip()
    if not clean_title:
        _fail(status.HTTP_400_BAD_REQUEST, "Exam title is required.")
    canonical_type = _normalize_exam_type(exam_type)
    if duration_minutes <= 0:
        _fail(status.HTTP_400_BAD_REQUEST, "Duration must be greater than 0 minutes.")
    if total_marks <= 0:
        _fail(status.HTTP_400_BAD_REQUEST, "Total marks must be greater than 0.")
    if pass_mark < 0 or pass_mark > total_marks:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Pass mark must be between 0 and total marks.",
        )
    if show_count is not None and show_count <= 0:
        _fail(status.HTTP_400_BAD_REQUEST, "Questions to show must be greater than 0.")
    if start_at is not None and end_at is not None and end_at <= start_at:
        _fail(status.HTTP_400_BAD_REQUEST, "End time must be after start time.")
    return clean_title, canonical_type


def _exam_card(db: Session, exam: Exam, course: Course) -> dict[str, Any]:
    pool_size = int(
        db.scalar(select(func.count(Question.id)).where(Question.exam_id == exam.id)) or 0
    )
    total_q_marks = float(
        db.scalar(select(func.coalesce(func.sum(Question.marks), 0.0)).where(Question.exam_id == exam.id))
        or 0.0
    )
    in_session = int(
        db.scalar(
            select(func.count(ExamAttempt.id)).where(
                ExamAttempt.exam_id == exam.id,
                ExamAttempt.status.in_(IN_SESSION_STATES),
            )
        )
        or 0
    )
    return {
        "id": exam.id,
        "course_id": exam.course_id,
        "course_code": course.code,
        "course_title": course.title,
        "semester_id": course.semester_id,
        "title": exam.title,
        "type": exam.type,
        "duration_minutes": exam.duration_minutes,
        "total_marks": exam.total_marks,
        "pass_mark": exam.pass_mark,
        "instructions": exam.instructions,
        "show_count": exam.show_count,
        "pool_size": pool_size,
        "total_question_marks": total_q_marks,
        "shuffle_questions": bool(exam.shuffle_questions),
        "shuffle_options": bool(exam.shuffle_options),
        "allow_review": bool(exam.allow_review),
        "start_at": _iso(exam.start_at),
        "end_at": _iso(exam.end_at),
        "status": exam.status,
        "in_session_count": in_session,
    }


@router.get("/exams")
def list_exams(
    course_id: int | None = Query(default=None),
    semester_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List exams for a course or across the tutor's courses in a semester."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)

    if course_id is not None:
        course = _get_owned_course(db, course_id, effective_account, semester_id=semester_id)
        exams = list(
            db.scalars(select(Exam).where(Exam.course_id == course.id).order_by(Exam.id.asc())).all()
        )
        return {"items": [_exam_card(db, e, course) for e in exams]}

    assigned = _get_assigned_semesters(db, effective_account.id)
    assigned_ids = {s["semester_id"] for s in assigned}
    target_sem_id = semester_id
    if target_sem_id is None:
        remembered = _get_last_semester(current_user.id, effective_account.id)
        if remembered in assigned_ids:
            target_sem_id = remembered
        elif assigned:
            target_sem_id = assigned[0]["semester_id"]

    if target_sem_id is None:
        return {"items": []}
    if target_sem_id not in assigned_ids:
        _fail(
            status.HTTP_403_FORBIDDEN,
            "You are not assigned to the selected session and semester.",
        )

    rows = db.execute(
        select(Exam, Course)
        .join(Course, Course.id == Exam.course_id)
        .where(
            Course.tutor_id == effective_account.id,
            Course.semester_id == target_sem_id,
        )
        .order_by(Course.code.asc(), Exam.id.asc())
    ).all()
    return {"items": [_exam_card(db, e, c) for e, c in rows]}


@router.post("/exams", status_code=status.HTTP_201_CREATED)
def create_exam(
    payload: ExamPayload,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a new exam under a tutor-owned course."""
    ensure_licence_allows_write(request, "create a new exam")
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, payload.course_id, effective_account)

    clean_title, canonical_type = _validate_exam_fields(
        title=payload.title,
        exam_type=payload.type,
        duration_minutes=payload.duration_minutes,
        total_marks=payload.total_marks,
        pass_mark=payload.pass_mark,
        show_count=payload.show_count,
        start_at=payload.start_at,
        end_at=payload.end_at,
    )

    exam = Exam(
        course_id=course.id,
        title=clean_title,
        type=canonical_type,
        duration_minutes=payload.duration_minutes,
        total_marks=payload.total_marks,
        pass_mark=payload.pass_mark,
        instructions=_clean(payload.instructions),
        show_count=payload.show_count,
        shuffle_questions=bool(payload.shuffle_questions),
        shuffle_options=bool(payload.shuffle_options),
        allow_review=bool(payload.allow_review),
        start_at=payload.start_at,
        end_at=payload.end_at,
        status="INACTIVE",
    )
    db.add(exam)
    db.flush()
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_CREATE_EXAM",
        target=f"exam:{exam.id}",
        detail=f"{exam.title} ({exam.type}) in {course.code}",
        request=request,
    )
    db.commit()
    db.refresh(exam)
    return _exam_card(db, exam, course)


@router.put("/exams/{exam_id}")
def update_exam(
    exam_id: int,
    payload: ExamUpdatePayload,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Edit an exam. Blocked while any student attempt is in session."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    assert course is not None

    in_session_count = int(
        db.scalar(
            select(func.count(ExamAttempt.id)).where(
                ExamAttempt.exam_id == exam.id,
                ExamAttempt.status.in_(IN_SESSION_STATES),
            )
        )
        or 0
    )
    if in_session_count > 0:
        _fail(
            status.HTTP_409_CONFLICT,
            "This exam cannot be edited while students are currently in session.",
        )

    clean_title, canonical_type = _validate_exam_fields(
        title=payload.title,
        exam_type=payload.type,
        duration_minutes=payload.duration_minutes,
        total_marks=payload.total_marks,
        pass_mark=payload.pass_mark,
        show_count=payload.show_count,
        start_at=payload.start_at,
        end_at=payload.end_at,
    )

    exam.title = clean_title
    exam.type = canonical_type
    exam.duration_minutes = payload.duration_minutes
    exam.total_marks = payload.total_marks
    exam.pass_mark = payload.pass_mark
    exam.instructions = _clean(payload.instructions)
    exam.show_count = payload.show_count
    exam.shuffle_questions = bool(payload.shuffle_questions)
    exam.shuffle_options = bool(payload.shuffle_options)
    exam.allow_review = bool(payload.allow_review)
    exam.start_at = payload.start_at
    exam.end_at = payload.end_at

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPDATE_EXAM",
        target=f"exam:{exam.id}",
        detail=f"Updated {exam.title}",
        request=request,
    )
    db.commit()
    db.refresh(exam)
    return _exam_card(db, exam, course)


@router.post("/exams/{exam_id}/activate")
def activate_exam(
    exam_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Activate an exam."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    assert course is not None

    exam.status = "ACTIVE"
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_ACTIVATE_EXAM",
        target=f"exam:{exam.id}",
        detail=f"Activated {exam.title}",
        request=request,
    )
    db.commit()
    return _exam_card(db, exam, course)


@router.post("/exams/{exam_id}/deactivate")
def deactivate_exam(
    exam_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Deactivate an exam."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    assert course is not None

    exam.status = "INACTIVE"
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_DEACTIVATE_EXAM",
        target=f"exam:{exam.id}",
        detail=f"Deactivated {exam.title}",
        request=request,
    )
    db.commit()
    return _exam_card(db, exam, course)


@router.delete("/exams/{exam_id}")
def delete_exam(
    exam_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete an exam and clean up any stored question images."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    title = exam.title
    questions = list(db.scalars(select(Question).where(Question.exam_id == exam.id)).all())
    image_names: list[str] = []
    for q in questions:
        image_names.extend(collect_question_image_names(q))
    db.delete(exam)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_DELETE_EXAM",
        target=f"exam:{exam_id}",
        detail=f"Deleted exam {title}",
        request=request,
    )
    db.commit()
    settings = request.app.state.settings
    for fname in image_names:
        delete_question_image_file(settings, fname)
    return {"deleted": True, "exam_id": exam_id}


# ---------------------------------------------------------------------------
# 4. Questions (CRUD, Excel template/upload, TXT upload, Bulk Create)
# ---------------------------------------------------------------------------


def _validate_question_data(
    *,
    q_type: str,
    text: str,
    option_a: str | None,
    option_b: str | None,
    option_c: str | None,
    option_d: str | None,
    correct_option: str,
    marks: float,
    mode: str | None = None,
    items: list[Any] | None = None,
    distractors: list[Any] | None = None,
    boxes: list[Any] | None = None,
    show_outlines: bool = True,
    existing_images: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    import json as _json

    norm_type = q_type.strip().upper().replace(" ", "_").replace("-", "_")
    if norm_type not in VALID_QUESTION_TYPES:
        raise ValueError(
            "Question type must be MULTIPLE_CHOICE, TRUE_FALSE, CLICK_TO_PLACE, or HOT_AREA."
        )
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Question text is required.")

    if marks <= 0:
        raise ValueError("Marks must be greater than 0.")

    if norm_type == CLICK_TO_PLACE_TYPE:
        cfg = validate_ctp_config(mode=mode, items=items, distractors=distractors)
        return {
            "type": CLICK_TO_PLACE_TYPE,
            "text": clean_text,
            "option_a": "",
            "option_b": "",
            "option_c": None,
            "option_d": None,
            "correct_option": "",
            "config_json": _json.dumps(cfg),
            "marks": float(marks),
        }

    if norm_type == HOT_AREA_TYPE:
        cfg = validate_ha_config(boxes=boxes, show_outlines=show_outlines)
        return {
            "type": HOT_AREA_TYPE,
            "text": clean_text,
            "option_a": "",
            "option_b": "",
            "option_c": None,
            "option_d": None,
            "correct_option": "",
            "config_json": _json.dumps(cfg),
            "marks": float(marks),
        }

    img = existing_images or {}
    opt_a = _clean(option_a)
    opt_b = _clean(option_b)
    opt_c = _clean(option_c)
    opt_d = _clean(option_d)

    has_a = bool(opt_a) or bool(img.get("a"))
    has_b = bool(opt_b) or bool(img.get("b"))
    has_c = bool(opt_c) or bool(img.get("c"))
    has_d = bool(opt_d) or bool(img.get("d"))

    if norm_type == "TRUE_FALSE":
        opt_a = opt_a or ("True" if not img.get("a") else "")
        opt_b = opt_b or ("False" if not img.get("b") else "")
        opt_c = None
        opt_d = None
        valid_opts = VALID_TF_OPTIONS
    else:
        if not has_a or not has_b:
            raise ValueError("Option A and Option B are required (text or image).")
        opt_a = opt_a or ""
        opt_b = opt_b or ""
        valid_opts = VALID_MC_OPTIONS

    corr = correct_option.strip().upper()
    if corr not in valid_opts:
        raise ValueError(
            f"Correct option must be one of {', '.join(sorted(valid_opts))} for {norm_type}."
        )
    if norm_type == "MULTIPLE_CHOICE":
        if corr == "C" and not has_c:
            raise ValueError("Correct option is C, but Option C is empty.")
        if corr == "D" and not has_d:
            raise ValueError("Correct option is D, but Option D is empty.")

    return {
        "type": norm_type,
        "text": clean_text,
        "option_a": opt_a,
        "option_b": opt_b,
        "option_c": opt_c,
        "option_d": opt_d,
        "correct_option": corr,
        "config_json": None,
        "marks": float(marks),
    }


def _question_dict(q: Question) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": q.id,
        "exam_id": q.exam_id,
        "type": q.type,
        "text": q.text,
        "option_a": q.option_a,
        "option_b": q.option_b,
        "option_c": q.option_c,
        "option_d": q.option_d,
        "image_url": image_url_for(q.id, "question", q.image_path),
        "option_a_image_url": image_url_for(q.id, "a", q.option_a_image),
        "option_b_image_url": image_url_for(q.id, "b", q.option_b_image),
        "option_c_image_url": image_url_for(q.id, "c", q.option_c_image),
        "option_d_image_url": image_url_for(q.id, "d", q.option_d_image),
        "correct_option": q.correct_option,
        "marks": q.marks,
    }
    if q.type == CLICK_TO_PLACE_TYPE:
        cfg = parse_ctp_config(q.config_json)
        data["mode"] = cfg["mode"]
        data["items"] = cfg["items"]
        data["distractors"] = cfg["distractors"]
    elif q.type == HOT_AREA_TYPE:
        cfg = parse_ha_config(q.config_json)
        data["show_outlines"] = cfg["show_outlines"]
        data["boxes"] = cfg["boxes"]
    return data


def _parse_txt_question_blocks(raw_text: str) -> list[dict[str, Any]]:
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise ValueError("Question text is empty.")

    blocks = [b.strip() for b in re.split(r"\n\s*\n", normalized) if b.strip()]
    parsed: list[dict[str, Any]] = []
    for idx, block in enumerate(blocks, start=1):
        fields: dict[str, str] = {}
        current_key: str | None = None
        for line in block.split("\n"):
            m = re.match(r"^(TYPE|QUESTION|A|B|C|D|ANSWER|MARKS)\s*:\s*(.*)$", line, re.IGNORECASE)
            if m:
                current_key = m.group(1).upper()
                fields[current_key] = m.group(2).strip()
            elif current_key is not None:
                fields[current_key] = f"{fields[current_key]}\n{line.strip()}".strip()
            else:
                raise ValueError(f"Block {idx}: invalid line '{line}'.")

        marks_val = 1.0
        if "MARKS" in fields and fields["MARKS"]:
            try:
                marks_val = float(fields["MARKS"])
            except ValueError as exc:
                raise ValueError(f"Block {idx}: invalid MARKS value '{fields['MARKS']}'.") from exc

        try:
            validated = _validate_question_data(
                q_type=fields.get("TYPE", ""),
                text=fields.get("QUESTION", ""),
                option_a=fields.get("A"),
                option_b=fields.get("B"),
                option_c=fields.get("C"),
                option_d=fields.get("D"),
                correct_option=fields.get("ANSWER", ""),
                marks=marks_val,
            )
        except ValueError as exc:
            raise ValueError(f"Block {idx}: {exc}") from exc

        parsed.append(validated)
    return parsed


@router.get("/exams/{exam_id}/questions")
def list_questions(
    exam_id: int,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List questions for an exam along with totals."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    items = list(
        db.scalars(select(Question).where(Question.exam_id == exam.id).order_by(Question.id.asc())).all()
    )
    total_marks = round(sum(q.marks for q in items), 2)
    return {
        "exam_id": exam.id,
        "total_questions": len(items),
        "total_marks": total_marks,
        "items": [_question_dict(q) for q in items],
    }


@router.post("/exams/{exam_id}/questions", status_code=status.HTTP_201_CREATED)
def add_question(
    exam_id: int,
    payload: QuestionPayload,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Add a single question to an exam."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)

    try:
        data = _validate_question_data(
            q_type=payload.type,
            text=payload.text,
            option_a=payload.option_a,
            option_b=payload.option_b,
            option_c=payload.option_c,
            option_d=payload.option_d,
            correct_option=payload.correct_option,
            marks=payload.marks,
            mode=payload.mode,
            items=payload.items,
            distractors=payload.distractors,
            boxes=payload.boxes,
            show_outlines=payload.show_outlines,
        )
    except ValueError as exc:
        _fail(status.HTTP_400_BAD_REQUEST, str(exc))

    q = Question(exam_id=exam.id, **data)
    db.add(q)
    db.flush()
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_ADD_QUESTION",
        target=f"question:{q.id}",
        detail=f"Added question to exam {exam.id}",
        request=request,
    )
    db.commit()
    db.refresh(q)
    return _question_dict(q)


@router.put("/questions/{question_id}")
def update_question(
    question_id: int,
    payload: QuestionPayload,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Edit an existing question."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    q = _get_owned_question(db, question_id, effective_account)

    try:
        data = _validate_question_data(
            q_type=payload.type,
            text=payload.text,
            option_a=payload.option_a,
            option_b=payload.option_b,
            option_c=payload.option_c,
            option_d=payload.option_d,
            correct_option=payload.correct_option,
            marks=payload.marks,
            mode=payload.mode,
            items=payload.items,
            distractors=payload.distractors,
            boxes=payload.boxes,
            show_outlines=payload.show_outlines,
            existing_images={
                "a": q.option_a_image,
                "b": q.option_b_image,
                "c": q.option_c_image,
                "d": q.option_d_image,
            },
        )
    except ValueError as exc:
        _fail(status.HTTP_400_BAD_REQUEST, str(exc))

    for k, v in data.items():
        setattr(q, k, v)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPDATE_QUESTION",
        target=f"question:{q.id}",
        detail=f"Updated question {q.id}",
        request=request,
    )
    db.commit()
    db.refresh(q)
    return _question_dict(q)


@router.delete("/questions/{question_id}")
def delete_question(
    question_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete a question and clean up any stored images."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    q = _get_owned_question(db, question_id, effective_account)
    exam_id = q.exam_id
    image_names = collect_question_image_names(q)
    db.delete(q)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_DELETE_QUESTION",
        target=f"question:{question_id}",
        detail=f"Deleted question from exam {exam_id}",
        request=request,
    )
    db.commit()
    settings = request.app.state.settings
    for fname in image_names:
        delete_question_image_file(settings, fname)
    return {"deleted": True, "question_id": question_id}


@router.post("/questions/{question_id}/images/{slot}")
async def upload_question_image(
    question_id: int,
    slot: str,
    request: Request,
    file: UploadFile = File(...),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Upload or replace a PNG/JPG image (max 2 MB) on a question or option A-D."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    q = _get_owned_question(db, question_id, effective_account)
    norm_slot = normalize_slot(slot)
    if q.type == "TRUE_FALSE" and norm_slot in {"c", "d"}:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Options C and D are not used for TRUE_FALSE questions.",
        )
    if q.type == CLICK_TO_PLACE_TYPE and norm_slot != "question":
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Only a question image is supported for Click-to-Place questions.",
        )
    if q.type == HOT_AREA_TYPE and norm_slot != "question":
        _fail(
            status.HTTP_400_BAD_REQUEST,
            "Only a question screenshot is supported for Hot Area questions.",
        )

    settings = request.app.state.settings
    new_filename = await read_and_save_question_image(file, settings)
    col_name = SLOT_TO_COLUMN[norm_slot]
    old_filename = getattr(q, col_name, None)
    setattr(q, col_name, new_filename)

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPLOAD_QUESTION_IMAGE",
        target=f"question:{q.id}:{norm_slot}",
        detail=f"{'Replaced' if old_filename else 'Uploaded'} image for question {q.id} ({norm_slot})",
        request=request,
    )
    db.commit()
    db.refresh(q)
    if old_filename and old_filename != new_filename:
        delete_question_image_file(settings, old_filename)
    return _question_dict(q)


@router.delete("/questions/{question_id}/images/{slot}")
def remove_question_image(
    question_id: int,
    slot: str,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Remove an image from a question or option A-D (refuse if it leaves a required option empty)."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    q = _get_owned_question(db, question_id, effective_account)
    norm_slot = normalize_slot(slot)
    col_name = SLOT_TO_COLUMN[norm_slot]
    old_filename = getattr(q, col_name, None)

    if not old_filename:
        return _question_dict(q)

    # Prevent leaving required options or the correct option completely empty.
    if norm_slot in {"a", "b", "c", "d"}:
        opt_text = (getattr(q, f"option_{norm_slot}", None) or "").strip()
        if not opt_text:
            if norm_slot in {"a", "b"}:
                _fail(
                    status.HTTP_400_BAD_REQUEST,
                    f"Option {norm_slot.upper()} has no text. Add text before removing its image.",
                )
            if (q.correct_option or "").strip().upper() == norm_slot.upper():
                _fail(
                    status.HTTP_400_BAD_REQUEST,
                    f"Option {norm_slot.upper()} is the correct answer and has no text. Add text or change the correct answer first.",
                )

    setattr(q, col_name, None)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_REMOVE_QUESTION_IMAGE",
        target=f"question:{q.id}:{norm_slot}",
        detail=f"Removed image for question {q.id} ({norm_slot})",
        request=request,
    )
    db.commit()
    db.refresh(q)
    delete_question_image_file(request.app.state.settings, old_filename)
    return _question_dict(q)


@router.post("/questions/hot-area/detect")
async def detect_hot_area_endpoint(
    file: UploadFile = File(...),
    _current_user: User = Depends(require_tutor),
) -> dict[str, Any]:
    """Offline detect clickable icon/button boxes on an uploaded PNG/JPG screenshot."""
    data = await file.read(MAX_QUESTION_IMAGE_BYTES + 1)
    if len(data) == 0:
        _fail(status.HTTP_400_BAD_REQUEST, "Uploaded image file is empty.")
    if len(data) > MAX_QUESTION_IMAGE_BYTES:
        _fail(status.HTTP_400_BAD_REQUEST, "Image file exceeds the 2 MB maximum size.")
    detect_image_format(data)
    try:
        boxes = detect_hot_area_boxes(data)
    except Exception as exc:
        _fail(status.HTTP_400_BAD_REQUEST, f"Could not analyze screenshot: {exc}")
    return {"boxes": boxes}


@router.get("/questions/template.xlsx")
def download_questions_template(
    _current_user: User = Depends(require_tutor),
) -> Response:
    """Download Excel template for question uploads."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Questions"
    ws.append(
        [
            "Question Text",
            "Type",
            "Option A",
            "Option B",
            "Option C",
            "Option D",
            "Correct Answer",
            "Marks",
        ]
    )
    ws.append(
        [
            "What is 2 + 2?",
            "MULTIPLE_CHOICE",
            "3",
            "4",
            "5",
            "6",
            "B",
            1,
        ]
    )
    ws.append(
        [
            "Python is a programming language.",
            "TRUE_FALSE",
            "True",
            "False",
            "",
            "",
            "A",
            1,
        ]
    )
    buf = BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="questions_template.xlsx"'},
    )


@router.post("/exams/{exam_id}/questions/upload-excel")
async def upload_questions_excel(
    exam_id: int,
    request: Request,
    file: UploadFile = File(...),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Upload questions from an Excel (.xlsx) file."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)

    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        _fail(status.HTTP_400_BAD_REQUEST, "Only .xlsx files are supported.")
    raw = await file.read()
    if len(raw) > MAX_EXCEL_UPLOAD_BYTES:
        _fail(status.HTTP_400_BAD_REQUEST, "Excel file is too large (max 5 MB).")

    try:
        wb = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        _fail(status.HTTP_400_BAD_REQUEST, "Could not read Excel file.")

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        _fail(status.HTTP_400_BAD_REQUEST, "Excel file is empty.")

    header_map = {
        str(col).strip().lower(): idx
        for idx, col in enumerate(rows[0])
        if col is not None and str(col).strip()
    }
    required_cols = [
        "question text",
        "type",
        "option a",
        "option b",
        "option c",
        "option d",
        "correct answer",
        "marks",
    ]
    missing = [c for c in required_cols if c not in header_map]
    if missing:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            f"Missing required columns: {', '.join(missing)}",
        )

    created_items: list[dict[str, Any]] = []
    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        def _cell(name: str) -> str:
            idx = header_map[name]
            val = row[idx] if idx < len(row) else None
            return "" if val is None else str(val).strip()

        marks_str = _cell("marks") or "1"
        try:
            marks_val = float(marks_str)
        except ValueError:
            _fail(status.HTTP_400_BAD_REQUEST, f"Row {row_num}: invalid Marks '{marks_str}'.")

        try:
            data = _validate_question_data(
                q_type=_cell("type"),
                text=_cell("question text"),
                option_a=_cell("option a"),
                option_b=_cell("option b"),
                option_c=_cell("option c"),
                option_d=_cell("option d"),
                correct_option=_cell("correct answer"),
                marks=marks_val,
            )
        except ValueError as exc:
            _fail(status.HTTP_400_BAD_REQUEST, f"Row {row_num}: {exc}")

        q = Question(exam_id=exam.id, **data)
        db.add(q)
        db.flush()
        created_items.append(_question_dict(q))

    if not created_items:
        _fail(status.HTTP_400_BAD_REQUEST, "No question rows found in Excel file.")

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPLOAD_QUESTIONS_EXCEL",
        target=f"exam:{exam.id}",
        detail=f"Uploaded {len(created_items)} questions from Excel",
        request=request,
    )
    db.commit()
    return {"created": len(created_items), "items": created_items}


def _insert_txt_questions(
    db: Session,
    *,
    exam: Exam,
    raw_text: str,
    actor: User,
    effective_account: User,
    is_additional_role: bool,
    action: str,
    request: Request,
) -> dict[str, Any]:
    try:
        parsed = _parse_txt_question_blocks(raw_text)
    except ValueError as exc:
        _fail(status.HTTP_400_BAD_REQUEST, str(exc))

    created_items: list[dict[str, Any]] = []
    for data in parsed:
        q = Question(exam_id=exam.id, **data)
        db.add(q)
        db.flush()
        created_items.append(_question_dict(q))

    _audit(
        db,
        actor=actor,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action=action,
        target=f"exam:{exam.id}",
        detail=f"Created {len(created_items)} questions",
        request=request,
    )
    db.commit()
    return {"created": len(created_items), "items": created_items}


@router.post("/exams/{exam_id}/questions/upload-txt")
async def upload_questions_txt(
    exam_id: int,
    request: Request,
    file: UploadFile = File(...),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Upload questions from a .txt file in block format."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)

    filename = (file.filename or "").lower()
    if not filename.endswith(".txt"):
        _fail(status.HTTP_400_BAD_REQUEST, "Only .txt files are supported.")
    raw = await file.read()
    if len(raw) > MAX_TXT_UPLOAD_BYTES:
        _fail(status.HTTP_400_BAD_REQUEST, "TXT file is too large (max 2 MB).")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        _fail(status.HTTP_400_BAD_REQUEST, "TXT file must be UTF-8 encoded.")

    return _insert_txt_questions(
        db,
        exam=exam,
        raw_text=text,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPLOAD_QUESTIONS_TXT",
        request=request,
    )


@router.post("/exams/{exam_id}/questions/bulk")
def bulk_create_questions(
    exam_id: int,
    payload: BulkQuestionTextRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Bulk-create questions from pasted TXT block format."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    return _insert_txt_questions(
        db,
        exam=exam,
        raw_text=payload.text,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_BULK_CREATE_QUESTIONS",
        request=request,
    )


# ---------------------------------------------------------------------------
# 5. Students (list, template, Excel upload, edit, delete, bulk/all delete)
# ---------------------------------------------------------------------------


def _student_dict(s: Student) -> dict[str, Any]:
    return {
        "id": s.id,
        "matric_number": s.matric_number,
        "surname": s.surname,
        "other_names": s.other_names,
        "full_name": _full_name(s),
        "department": s.department,
        "level": s.level,
    }


@router.get("/courses/{course_id}/students")
def list_course_students(
    course_id: int,
    search: str | None = Query(default=None),
    level: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List enrolled students in a course with search, level filter, and counters."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    all_students = list(
        db.scalars(
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.course_id == course.id)
            .order_by(Student.matric_number.asc())
        ).all()
    )

    level_counts = {str(lvl): 0 for lvl in sorted(VALID_LEVELS)}
    for s in all_students:
        if s.level is not None and str(s.level) in level_counts:
            level_counts[str(s.level)] += 1

    filtered = all_students
    if level is not None:
        filtered = [s for s in filtered if s.level == level]
    if search and search.strip():
        needle = search.strip().lower()
        filtered = [
            s
            for s in filtered
            if needle in s.matric_number.lower()
            or needle in _full_name(s).lower()
            or (s.department and needle in s.department.lower())
        ]

    return {
        "course_id": course.id,
        "registration_open": bool(course.registration_open),
        "total_count": len(all_students),
        "filtered_count": len(filtered),
        "level_counts": level_counts,
        "items": [_student_dict(s) for s in filtered],
    }


@router.get("/students/template.xlsx")
def download_students_template(
    _current_user: User = Depends(require_tutor),
) -> Response:
    """Download Excel template with Students sheet (3 sample rows) and Instructions sheet."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(["Matric Number", "Full Name", "Department", "Level"])
    ws.append(["CSC/2025/001", "Adaobi Okafor", "Computer Science", 200])
    ws.append(["CSC/2025/002", "Tunde Balogun", "Computer Science", 200])
    ws.append(["ENG/2025/014", "Zainab Musa", "Software Engineering", 300])

    inst = wb.create_sheet(title="Instructions")
    inst.append(["CBT Student Upload Instructions"])
    inst.append(["1. Keep the header row in the 'Students' sheet unchanged: Matric Number, Full Name, Department, Level."])
    inst.append(["2. Matric Number accepts any format and will be trimmed and upper-cased automatically."])
    inst.append(["3. Full Name should contain Surname followed by Other Names."])
    inst.append(["4. Level is optional; if provided, use 100, 200, 300, 400, or 500."])
    inst.append(["5. Remove the 3 sample rows before uploading your real class list."])

    buf = BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="students_template.xlsx"'},
    )


@router.post("/courses/{course_id}/students/upload-excel")
async def upload_students_excel(
    course_id: int,
    request: Request,
    file: UploadFile = File(...),
    skip_duplicates: bool = Form(True),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Upload students to a course from Excel with optional duplicate-matric skipping."""
    ensure_licence_allows_write(request, "upload students")
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        _fail(status.HTTP_400_BAD_REQUEST, "Only .xlsx files are supported.")
    raw = await file.read()
    if len(raw) > MAX_EXCEL_UPLOAD_BYTES:
        _fail(status.HTTP_400_BAD_REQUEST, "Excel file is too large (max 5 MB).")

    try:
        wb = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        _fail(status.HTTP_400_BAD_REQUEST, "Could not read Excel file.")

    ws = wb["Students"] if "Students" in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        _fail(status.HTTP_400_BAD_REQUEST, "Excel file is empty.")

    header_map = {
        str(col).strip().lower(): idx
        for idx, col in enumerate(rows[0])
        if col is not None and str(col).strip()
    }
    required_cols = ["matric number", "full name", "department", "level"]
    missing = [c for c in required_cols if c not in header_map]
    if missing:
        _fail(
            status.HTTP_400_BAD_REQUEST,
            f"Missing required columns: {', '.join(missing)}",
        )

    added = 0
    skipped = 0
    seen_in_file: set[str] = set()
    departments_added: list[str] = []

    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        def _cell(name: str) -> str:
            idx = header_map[name]
            val = row[idx] if idx < len(row) else None
            return "" if val is None else str(val).strip()

        raw_matric = _cell("matric number")
        matric = normalize_matric(raw_matric)
        if not matric:
            _fail(status.HTTP_400_BAD_REQUEST, f"Row {row_num}: Matric Number is required.")

        full_name = _cell("full name")
        if not full_name:
            _fail(status.HTTP_400_BAD_REQUEST, f"Row {row_num}: Full Name is required.")
        surname, other_names = _split_full_name(full_name)
        raw_dept = _clean(_cell("department"))
        dept_obj, dept_created = ensure_department(db, raw_dept)
        if dept_created and dept_obj is not None:
            departments_added.append(dept_obj.name)
        department = dept_obj.name if dept_obj is not None else None

        level_raw = _cell("level")
        level_val: int | None = None
        if level_raw:
            try:
                level_val = int(float(level_raw))
            except ValueError:
                _fail(status.HTTP_400_BAD_REQUEST, f"Row {row_num}: invalid Level '{level_raw}'.")
            if level_val not in VALID_LEVELS:
                _fail(
                    status.HTTP_400_BAD_REQUEST,
                    f"Row {row_num}: Level must be 100, 200, 300, 400, or 500.",
                )

        if matric in seen_in_file:
            if skip_duplicates:
                skipped += 1
                continue
            _fail(
                status.HTTP_409_CONFLICT,
                f"Row {row_num}: Duplicate matric number '{matric}' in upload.",
            )
        seen_in_file.add(matric)

        student = db.scalar(select(Student).where(Student.matric_number == matric))
        if student is None:
            ensure_student_limit(request, db, adding=1)
            student = Student(
                matric_number=matric,
                surname=surname,
                other_names=other_names,
                department=department,
                level=level_val,
            )
            db.add(student)
            db.flush()

        already_enrolled = db.scalar(
            select(Enrollment).where(
                Enrollment.student_id == student.id,
                Enrollment.course_id == course.id,
            )
        )
        if already_enrolled is not None:
            if skip_duplicates:
                skipped += 1
                continue
            _fail(
                status.HTTP_409_CONFLICT,
                f"Row {row_num}: Matric number '{matric}' is already enrolled in this course.",
            )

        db.add(Enrollment(student_id=student.id, course_id=course.id))
        added += 1

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_UPLOAD_STUDENTS",
        target=f"course:{course.id}",
        detail=f"Uploaded students: added={added}, skipped={skipped}, departments_added={len(departments_added)}",
        request=request,
    )
    db.commit()
    return {"added": added, "skipped": skipped, "departments_added": departments_added}


@router.put("/courses/{course_id}/students/{student_id}")
def edit_course_student(
    course_id: int,
    student_id: int,
    payload: StudentUpdateRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Edit an enrolled student's details."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    enrollment = db.scalar(
        select(Enrollment).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == student_id,
        )
    )
    if enrollment is None:
        _fail(status.HTTP_404_NOT_FOUND, "Student is not enrolled in this course.")

    student = db.get(Student, student_id)
    assert student is not None

    matric = normalize_matric(payload.matric_number)
    if not matric:
        _fail(status.HTTP_400_BAD_REQUEST, "Matric number is required.")

    conflict = db.scalar(
        select(Student).where(
            Student.matric_number == matric,
            Student.id != student.id,
        )
    )
    if conflict is not None:
        _fail(status.HTTP_409_CONFLICT, f"Matric number '{matric}' already exists.")

    if payload.full_name is not None and payload.full_name.strip():
        surname, other_names = _split_full_name(payload.full_name)
    else:
        surname = (payload.surname or "").strip()
        other_names = (payload.other_names or "").strip()
        if not surname:
            _fail(status.HTTP_400_BAD_REQUEST, "Student name is required.")

    if payload.level is not None and payload.level not in VALID_LEVELS:
        _fail(status.HTTP_400_BAD_REQUEST, "Level must be 100, 200, 300, 400, or 500.")

    student.matric_number = matric
    student.surname = surname
    student.other_names = other_names
    student.department = _clean(payload.department)
    student.level = payload.level

    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_EDIT_STUDENT",
        target=f"student:{student.id}",
        detail=f"Updated {student.matric_number} in course {course.id}",
        request=request,
    )
    db.commit()
    db.refresh(student)
    return _student_dict(student)


@router.delete("/courses/{course_id}/students/{student_id}")
def remove_course_student(
    course_id: int,
    student_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Remove a student's enrollment from a course (keeps global student record)."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    enrollment = db.scalar(
        select(Enrollment).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == student_id,
        )
    )
    if enrollment is None:
        _fail(status.HTTP_404_NOT_FOUND, "Student is not enrolled in this course.")

    db.delete(enrollment)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_REMOVE_STUDENT",
        target=f"course:{course.id}",
        detail=f"Removed student_id={student_id} from {course.code}",
        request=request,
    )
    db.commit()
    return {"removed": True, "student_id": student_id}


@router.post("/courses/{course_id}/students/bulk-delete")
def bulk_remove_course_students(
    course_id: int,
    payload: BulkDeleteStudentsRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Remove selected students from a course."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    if not payload.student_ids:
        return {"removed": 0}

    result = db.execute(
        delete(Enrollment).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id.in_(payload.student_ids),
        )
    )
    removed = int(result.rowcount or 0)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_BULK_REMOVE_STUDENTS",
        target=f"course:{course.id}",
        detail=f"Removed {removed} students from {course.code}",
        request=request,
    )
    db.commit()
    return {"removed": removed}


@router.delete("/courses/{course_id}/students")
def delete_all_course_students(
    course_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delete all student enrollments in a course."""
    effective_account, is_additional_role = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)

    result = db.execute(delete(Enrollment).where(Enrollment.course_id == course.id))
    removed = int(result.rowcount or 0)
    _audit(
        db,
        actor=current_user,
        effective_account=effective_account,
        is_additional_role=is_additional_role,
        action="TUTOR_DELETE_ALL_STUDENTS",
        target=f"course:{course.id}",
        detail=f"Removed all {removed} enrollments from {course.code}",
        request=request,
    )
    db.commit()
    return {"removed": removed}


# ---------------------------------------------------------------------------
# 6. Results & Export
# ---------------------------------------------------------------------------


def _build_exam_result_rows(
    db: Session,
    exam: Exam,
    student_ids_filter: set[int] | None = None,
) -> list[ExportStudentRow]:
    students = list(
        db.scalars(
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.course_id == exam.course_id)
            .order_by(Student.matric_number.asc())
        ).all()
    )
    if student_ids_filter is not None:
        students = [s for s in students if s.id in student_ids_filter]

    attempts_by_student = {
        a.student_id: a
        for a in db.scalars(select(ExamAttempt).where(ExamAttempt.exam_id == exam.id)).all()
    }
    grade_scale = load_grade_scale(db)

    rows: list[ExportStudentRow] = []
    for s in students:
        attempt = attempts_by_student.get(s.id)
        wrote = attempt is not None and attempt.status in SUBMITTED_STATES
        if wrote:
            assert attempt is not None
            score_val = float(attempt.score or 0.0)
            pct_val = (
                float(attempt.percentage)
                if attempt.percentage is not None
                else round((score_val / exam.total_marks) * 100.0, 2)
                if exam.total_marks > 0
                else 0.0
            )
            grade_val = attempt.grade or compute_grade(pct_val, grade_scale)
            result_status = "PASSED" if score_val >= exam.pass_mark else "FAILED"
            rows.append(
                ExportStudentRow(
                    matric_number=s.matric_number,
                    full_name=_full_name(s),
                    department=s.department,
                    level=s.level,
                    wrote_exam=True,
                    score=score_val,
                    percentage=pct_val,
                    grade=grade_val,
                    result_status=result_status,
                    submitted_at=format_local_datetime(attempt.submitted_at),
                    attempt_status=(attempt.status or "SUBMITTED").lower(),
                    submitted_sort_key=_iso(attempt.submitted_at) or "",
                )
            )
        elif attempt is not None:
            rows.append(
                ExportStudentRow(
                    matric_number=s.matric_number,
                    full_name=_full_name(s),
                    department=s.department,
                    level=s.level,
                    wrote_exam=False,
                    score=None,
                    percentage=None,
                    grade=None,
                    result_status=(attempt.status or "IN_PROGRESS").upper(),
                    submitted_at=None,
                    attempt_status=(attempt.status or "IN_PROGRESS").lower(),
                    submitted_sort_key="",
                )
            )
        else:
            rows.append(
                ExportStudentRow(
                    matric_number=s.matric_number,
                    full_name=_full_name(s),
                    department=s.department,
                    level=s.level,
                    wrote_exam=False,
                    score=None,
                    percentage=None,
                    grade=None,
                    result_status="ABSENT",
                    submitted_at=None,
                    attempt_status="ABSENT",
                    submitted_sort_key="",
                )
            )
    return order_rows_absentees_last(rows)


def _semester_label(db: Session, semester_id: int) -> str:
    sem = db.get(Semester, semester_id)
    if sem is None:
        return ""
    sess = db.get(AcademicSession, sem.session_id)
    p_name = sem.name or ""
    p_lower = p_name.lower()
    if "semester" not in p_lower and "term" not in p_lower:
        p_name = f"{p_name} {period_label(get_period_type(db))}".strip()
    return f"{sess.name} - {p_name}" if sess else p_name


@router.get("/exams/{exam_id}/results")
def get_exam_results(
    exam_id: int,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return summary cards and ordered results table (absentees last as ABSENT)."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    assert course is not None

    rows = _build_exam_result_rows(db, exam)
    students_by_matric = {
        s.matric_number: s.id
        for s in db.scalars(
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.course_id == course.id)
        ).all()
    }

    wrote_rows = [r for r in rows if r.wrote_exam]
    passed = sum(1 for r in wrote_rows if r.result_status == "PASSED")
    failed = sum(1 for r in wrote_rows if r.result_status == "FAILED")
    took_count = len(wrote_rows)
    total_students = len(rows)
    avg_score = (
        round(sum(r.score or 0.0 for r in wrote_rows) / took_count, 2)
        if took_count > 0
        else 0.0
    )
    pass_rate = round((passed / took_count) * 100.0, 2) if took_count > 0 else 0.0

    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "course_id": course.id,
        "course_code": course.code,
        "total_marks": exam.total_marks,
        "pass_mark": exam.pass_mark,
        "summary": {
            "total_students": total_students,
            "passed": passed,
            "failed": failed,
            "average_score": avg_score,
            "pass_rate": pass_rate,
            "took_exam": took_count,
            "did_not_take_exam": total_students - took_count,
        },
        "items": [
            {
                "student_id": students_by_matric.get(r.matric_number),
                "matric_number": r.matric_number,
                "full_name": r.full_name,
                "department": r.department,
                "level": r.level,
                "wrote_exam": r.wrote_exam,
                "score": r.score,
                "percentage": r.percentage,
                "grade": r.grade,
                "result": r.result_status,
                "submitted_at": r.submitted_at,
            }
            for r in rows
        ],
    }


@router.get("/exams/{exam_id}/results/export")
def export_exam_results(
    exam_id: int,
    student_ids: list[int] | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> Response:
    """Export results for one exam (or selected students) as .xlsx with absentees last."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    assert course is not None

    filter_ids = set(student_ids) if student_ids else None
    rows = _build_exam_result_rows(db, exam, student_ids_filter=filter_ids)
    block = ExportExamBlock(
        exam_id=exam.id,
        title=exam.title,
        exam_type=exam.type,
        total_marks=exam.total_marks,
        pass_mark=exam.pass_mark,
        rows=rows,
    )
    data = export_single_exam_xlsx(
        institution_name=_institution_name(db),
        course_code=course.code,
        course_title=course.title,
        semester_label=_semester_label(db, course.semester_id),
        exam=block,
    )
    filename = build_export_filename(course.code, course.title, [exam.type])
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": build_content_disposition(filename)},
    )


@router.get("/courses/{course_id}/results/export")
def export_course_results(
    course_id: int,
    student_ids: list[int] | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> Response:
    """Export all exams in a course into one .xlsx file with absentees last."""
    effective_account, _ = _resolve_tutor_account(db, current_user, account_id)
    course = _get_owned_course(db, course_id, effective_account)
    exams = list(
        db.scalars(select(Exam).where(Exam.course_id == course.id).order_by(Exam.id.asc())).all()
    )
    if not exams:
        _fail(status.HTTP_404_NOT_FOUND, "No exams found in this course.")

    filter_ids = set(student_ids) if student_ids else None
    blocks = [
        ExportExamBlock(
            exam_id=e.id,
            title=e.title,
            exam_type=e.type,
            total_marks=e.total_marks,
            pass_mark=e.pass_mark,
            rows=_build_exam_result_rows(db, e, student_ids_filter=filter_ids),
        )
        for e in exams
    ]
    grade_scale = load_grade_scale(db)
    data = export_course_all_exams_xlsx(
        institution_name=_institution_name(db),
        course_code=course.code,
        course_title=course.title,
        semester_label=_semester_label(db, course.semester_id),
        exams=blocks,
        grade_scale=grade_scale,
    )
    filename = build_export_filename(course.code, course.title, [e.type for e in exams])
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": build_content_disposition(filename)},
    )


# ---------------------------------------------------------------------------
# 7. My Profile & Change Password
# ---------------------------------------------------------------------------


@router.get("/profile")
def get_profile(
    current_user: User = Depends(require_tutor),
) -> dict[str, Any]:
    """Return the logged-in tutor's own profile."""
    return {
        "id": current_user.id,
        "role": current_user.role,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "department": current_user.department,
        "phone": current_user.phone,
        "status": current_user.status,
        "password_prompt_pending": bool(current_user.password_prompt_pending),
    }


@router.put("/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Update the logged-in tutor's own profile (only full_name and phone)."""
    full_name = payload.full_name.strip()
    if not full_name:
        _fail(status.HTTP_400_BAD_REQUEST, "Full name is required.")

    # Tutors may only change Full Name and Phone; email, department, and role are ignored.
    current_user.full_name = full_name
    current_user.phone = _clean(payload.phone)

    record_audit(
        db,
        user_id=current_user.id,
        action="TUTOR_UPDATE_PROFILE",
        target=f"user:{current_user.id}",
        detail=f"Updated profile ({current_user.email})",
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(current_user)
    return get_profile(current_user)


@router.post("/change-password")
def tutor_change_password(
    payload: TutorChangePasswordRequest,
    request: Request,
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Change the logged-in tutor's password (minimum 9 characters)."""
    if not verify_password(payload.current_password, current_user.password_hash):
        _fail(status.HTTP_400_BAD_REQUEST, "Current password is incorrect.")
    if payload.new_password != payload.confirm_password:
        _fail(status.HTTP_400_BAD_REQUEST, "New password and confirmation do not match.")

    pw_err = validate_password_policy(payload.new_password)
    if pw_err is not None:
        _fail(status.HTTP_400_BAD_REQUEST, pw_err)

    current_user.password_hash = hash_password(payload.new_password)
    current_user.password_prompt_pending = False

    record_audit(
        db,
        user_id=current_user.id,
        action="TUTOR_CHANGE_PASSWORD",
        target=f"user:{current_user.id}",
        detail="Tutor changed own password",
        ip=get_client_ip(request),
    )
    db.commit()
    return {"changed": True, "password_prompt_pending": False}
