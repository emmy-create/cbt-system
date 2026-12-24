"""Admin Reports API routes under /api/admin/reports (v1.3 Fix 3).

Strict rules:
- Admin-only (require_admin).
- Never exposes exam questions.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.app.catalog_helpers import get_period_type, period_label
from server.app.deps import get_db, require_admin
from server.app.models import (
    AcademicSession,
    Course,
    Enrollment,
    Exam,
    ExamAttempt,
    InstitutionSettings,
    Semester,
    Student,
    User,
)
from server.app.results_export import (
    build_content_disposition,
    export_admin_report_xlsx,
)


router = APIRouter(prefix="/api/admin/reports", tags=["admin-reports"])

SUBMITTED_STATES = ("SUBMITTED", "AUTO_SUBMITTED")


def _full_name(student: Student) -> str:
    return f"{student.surname} {student.other_names}".strip()


def _institution_name(db: Session) -> str:
    row = db.execute(select(InstitutionSettings)).scalars().first()
    return row.name if row and row.name else "NEW HORIZONS"


def _format_semester_name(name: str, p_label: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return p_label
    low = raw.lower()
    if "semester" in low or "term" in low:
        return raw
    return f"{raw} {p_label}"


def _build_report_payload(
    db: Session,
    *,
    session_id: int | None = None,
    semester_id: int | None = None,
) -> dict[str, Any]:
    p_type = get_period_type(db)
    p_label = period_label(p_type)

    all_sessions = list(
        db.scalars(select(AcademicSession).order_by(AcademicSession.id.desc())).all()
    )
    all_semesters = list(
        db.scalars(select(Semester).order_by(Semester.session_id.desc(), Semester.id.asc())).all()
    )
    semesters_by_session: dict[int, list[dict[str, Any]]] = {}
    semester_map: dict[int, Semester] = {}
    for sem in all_semesters:
        semester_map[sem.id] = sem
        semesters_by_session.setdefault(sem.session_id, []).append(
            {
                "id": sem.id,
                "name": sem.name,
                "display_name": _format_semester_name(sem.name, p_label),
            }
        )
    session_map = {s.id: s for s in all_sessions}

    sessions_out = [
        {
            "id": s.id,
            "name": s.name,
            "semesters": semesters_by_session.get(s.id, []),
        }
        for s in all_sessions
    ]

    # Query exams joined to courses and semesters matching filters
    stmt = (
        select(Exam, Course, Semester, AcademicSession, User)
        .join(Course, Course.id == Exam.course_id)
        .join(Semester, Semester.id == Course.semester_id)
        .join(AcademicSession, AcademicSession.id == Semester.session_id)
        .outerjoin(User, User.id == Course.tutor_id)
    )
    if session_id is not None:
        stmt = stmt.where(AcademicSession.id == session_id)
    if semester_id is not None:
        stmt = stmt.where(Semester.id == semester_id)

    stmt = stmt.order_by(
        AcademicSession.name.desc(),
        Semester.id.asc(),
        Course.code.asc(),
        Exam.id.asc(),
    )
    rows = db.execute(stmt).all()

    course_ids = {course.id for _, course, _, _, _ in rows}
    exam_ids = {exam.id for exam, _, _, _, _ in rows}

    enrolled_counts: dict[int, int] = {}
    if course_ids:
        enrolled_counts = {
            cid: int(cnt)
            for cid, cnt in db.execute(
                select(Enrollment.course_id, func.count(Enrollment.student_id))
                .where(Enrollment.course_id.in_(course_ids))
                .group_by(Enrollment.course_id)
            ).all()
        }

    total_attempt_counts: dict[int, int] = {}
    submitted_counts: dict[int, int] = {}
    if exam_ids:
        total_attempt_counts = {
            eid: int(cnt)
            for eid, cnt in db.execute(
                select(ExamAttempt.exam_id, func.count(ExamAttempt.id))
                .where(ExamAttempt.exam_id.in_(exam_ids))
                .group_by(ExamAttempt.exam_id)
            ).all()
        }
        submitted_counts = {
            eid: int(cnt)
            for eid, cnt in db.execute(
                select(ExamAttempt.exam_id, func.count(func.distinct(ExamAttempt.student_id)))
                .join(
                    Enrollment,
                    (Enrollment.student_id == ExamAttempt.student_id)
                    & (Enrollment.course_id == Exam.course_id),
                )
                .join(Exam, Exam.id == ExamAttempt.exam_id)
                .where(
                    ExamAttempt.exam_id.in_(exam_ids),
                    ExamAttempt.status.in_(SUBMITTED_STATES),
                )
                .group_by(ExamAttempt.exam_id)
            ).all()
        }

    items: list[dict[str, Any]] = []
    tot_enrolled = 0
    tot_took = 0
    tot_absent = 0
    held_count = 0
    not_held_count = 0

    for exam, course, sem, sess, tutor in rows:
        enrolled = enrolled_counts.get(course.id, 0)
        attempt_total = total_attempt_counts.get(exam.id, 0)
        not_yet_held = attempt_total == 0
        took = submitted_counts.get(exam.id, 0) if not not_yet_held else 0
        absent = max(enrolled - took, 0)

        if not_yet_held:
            not_held_count += 1
        else:
            held_count += 1
            tot_enrolled += enrolled
            tot_took += took
            tot_absent += absent

        tutor_name = tutor.full_name if tutor is not None else "Unclaimed"
        items.append(
            {
                "exam_id": exam.id,
                "course_id": course.id,
                "course_code": course.code,
                "course_title": course.title,
                "department": course.department,
                "session_id": sess.id,
                "session_name": sess.name,
                "semester_id": sem.id,
                "semester_name": _format_semester_name(sem.name, p_label),
                "tutor_id": tutor.id if tutor is not None else None,
                "tutor_name": tutor_name,
                "exam_title": exam.title,
                "exam_type": exam.type,
                "exam_status": exam.status,
                "enrolled": enrolled,
                "took_count": took,
                "did_not_take_count": absent,
                "not_yet_held": not_yet_held,
                "status_label": "Not yet held" if not_yet_held else "Held",
            }
        )

    # Human-readable filter label for Excel header
    if semester_id is not None and semester_id in semester_map:
        sem_obj = semester_map[semester_id]
        sess_obj = session_map.get(sem_obj.session_id)
        sess_name = sess_obj.name if sess_obj else ""
        filter_summary = f"{sess_name} - {_format_semester_name(sem_obj.name, p_label)}".strip(" -")
    elif session_id is not None and session_id in session_map:
        filter_summary = f"{session_map[session_id].name} - All {p_label}s"
    else:
        filter_summary = f"All Sessions & {p_label}s"

    return {
        "period_type": p_type,
        "period_label": p_label,
        "filter_summary": filter_summary,
        "sessions": sessions_out,
        "items": items,
        "totals": {
            "assessments_held": held_count,
            "assessments_not_held": not_held_count,
            "enrolled": tot_enrolled,
            "took_count": tot_took,
            "did_not_take_count": tot_absent,
        },
    }


@router.get("")
def get_admin_reports(
    session_id: int | None = Query(default=None),
    semester_id: int | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return participation report across courses and assessments (no questions)."""
    return _build_report_payload(db, session_id=session_id, semester_id=semester_id)


@router.get("/absent/{exam_id}")
def get_absent_students(
    exam_id: int,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return students who did not take/submit the selected assessment (no questions)."""
    exam = db.get(Exam, exam_id)
    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assessment not found.",
        )
    course = db.get(Course, exam.course_id)
    if course is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Course not found.",
        )

    students = list(
        db.scalars(
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.course_id == course.id)
            .order_by(Student.matric_number.asc())
        ).all()
    )
    attempts_by_student = {
        a.student_id: a
        for a in db.scalars(select(ExamAttempt).where(ExamAttempt.exam_id == exam.id)).all()
    }

    absent_students: list[dict[str, Any]] = []
    for s in students:
        attempt = attempts_by_student.get(s.id)
        if attempt is not None and attempt.status in SUBMITTED_STATES:
            continue
        absent_students.append(
            {
                "student_id": s.id,
                "matric_number": s.matric_number,
                "full_name": _full_name(s),
                "department": s.department or "",
                "level": s.level,
                "status": attempt.status.lower() if attempt is not None else "ABSENT",
            }
        )

    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "exam_type": exam.type,
        "course_code": course.code,
        "course_title": course.title,
        "count": len(absent_students),
        "students": absent_students,
    }


@router.get("/export")
def export_admin_reports(
    session_id: int | None = Query(default=None),
    semester_id: int | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    """Download the filtered Admin Reports table as an Excel (.xlsx) workbook."""
    payload = _build_report_payload(db, session_id=session_id, semester_id=semester_id)
    data = export_admin_report_xlsx(
        institution_name=_institution_name(db),
        period_label=payload["period_label"],
        filter_summary=payload["filter_summary"],
        items=payload["items"],
        totals=payload["totals"],
    )
    safe_summary = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", payload["filter_summary"])
    safe_summary = re.sub(r"\s+", " ", safe_summary).strip() or "All"
    filename = f"Admin Report - {safe_summary}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": build_content_disposition(filename)},
    )
