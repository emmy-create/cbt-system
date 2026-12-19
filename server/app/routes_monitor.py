"""Tutor live monitor and invigilator action routes under /api/tutor."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.app.deps import get_db, require_tutor
from server.app.exam_engine import (
    ExamSessionManager,
    FINAL_STATUSES,
    is_exam_active,
)
from server.app.models import (
    Answer,
    Course,
    Enrollment,
    Exam,
    ExamAttempt,
    Question,
    Student,
    User,
)
from server.app.routes_tutor import (
    _audit,
    _full_name,
    _get_owned_exam,
    _resolve_tutor_account,
)


router = APIRouter(prefix="/api/tutor", tags=["tutor-monitor"])


class ExtendTimeRequest(BaseModel):
    minutes: int = Field(..., ge=1, le=240)


def _get_manager(request: Request) -> ExamSessionManager:
    return request.app.state.exam_manager


def _get_owned_attempt(
    db: Session,
    attempt_id: int,
    effective_account: User,
) -> tuple[ExamAttempt, Exam, Course, Student]:
    attempt = db.get(ExamAttempt, attempt_id)
    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attempt not found.",
        )
    exam = _get_owned_exam(db, attempt.exam_id, effective_account)
    course = db.get(Course, exam.course_id)
    student = db.get(Student, attempt.student_id)
    if course is None or student is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attempt not found.",
        )
    return attempt, exam, course, student


@router.get("/monitor/exams")
def list_monitor_exams(
    semester_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List exams owned by this tutor (active first) for the Live Monitor selector."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)

    stmt = (
        select(Exam, Course)
        .join(Course, Course.id == Exam.course_id)
        .where(Course.tutor_id == effective.id)
    )
    if semester_id is not None:
        stmt = stmt.where(Course.semester_id == semester_id)
    stmt = stmt.order_by(Exam.id.desc())

    rows = db.execute(stmt).all()
    items = []
    for exam, course in rows:
        if not is_exam_active(exam):
            continue
        items.append(
            {
                "id": exam.id,
                "title": exam.title,
                "type": exam.type,
                "course_id": course.id,
                "course_code": course.code,
                "course_title": course.title,
                "duration_minutes": exam.duration_minutes,
                "status": exam.status,
            }
        )

    return {
        "working_as": {
            "id": effective.id,
            "full_name": effective.full_name,
            "email": effective.email,
            "is_additional_role": is_additional,
        },
        "exams": items,
    }


@router.get("/exams/{exam_id}/monitor")
def get_exam_monitor(
    exam_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return summary counts and live status rows for all enrolled students in an exam."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)
    exam = _get_owned_exam(db, exam_id, effective)
    course = db.get(Course, exam.course_id)
    manager = _get_manager(request)

    enrolled_students = list(
        db.execute(
            select(Student)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.course_id == exam.course_id)
            .order_by(Student.surname.asc(), Student.other_names.asc(), Student.matric_number.asc())
        ).scalars().all()
    )

    attempts = list(
        db.execute(select(ExamAttempt).where(ExamAttempt.exam_id == exam.id)).scalars().all()
    )
    attempt_by_student = {a.student_id: a for a in attempts}

    attempt_ids = [a.id for a in attempts]
    answered_counts: dict[int, int] = {}
    if attempt_ids:
        answered_counts = dict(
            db.execute(
                select(Answer.attempt_id, func.count(Answer.question_id))
                .where(Answer.attempt_id.in_(attempt_ids))
                .group_by(Answer.attempt_id)
            ).all()
        )

    pool_count = int(
        db.execute(
            select(func.count(Question.id)).where(Question.exam_id == exam.id)
        ).scalar_one()
    )
    default_total_q = (
        min(exam.show_count, pool_count)
        if exam.show_count is not None and exam.show_count > 0
        else pool_count
    )

    summary = {"online": 0, "paused": 0, "submitted": 0, "not_started": 0}
    rows: list[dict[str, Any]] = []

    for student in enrolled_students:
        attempt = attempt_by_student.get(student.id)
        session_info = manager.get_session_info(student.id)
        if attempt is None:
            summary["not_started"] += 1
            rows.append(
                {
                    "student_id": student.id,
                    "attempt_id": None,
                    "full_name": _full_name(student),
                    "matric_number": student.matric_number,
                    "status": "NOT_STARTED",
                    "status_label": "Not started",
                    "answered_count": 0,
                    "total_questions": default_total_q,
                    "remaining_seconds": int(exam.duration_minutes) * 60,
                    "violation_count": 0,
                    "ip_address": (session_info or {}).get("ip_address") or "",
                    "computer_name": (session_info or {}).get("computer_name") or "",
                    "has_session": session_info is not None,
                    "can_release": session_info is not None,
                    "can_extend": False,
                    "can_pause": False,
                    "can_resume": False,
                }
            )
            continue

        remaining_sec, eff_status, is_online = manager.get_live_state(attempt)
        q_order = json.loads(attempt.question_order_json or "[]")
        total_q = len(q_order) if q_order else default_total_q
        answered = int(answered_counts.get(attempt.id, 0))

        if eff_status in FINAL_STATUSES:
            ui_status = "SUBMITTED"
            ui_label = "Auto-submitted" if eff_status == "AUTO_SUBMITTED" else "Submitted"
            summary["submitted"] += 1
        elif eff_status == "PAUSED":
            ui_status = "PAUSED"
            ui_label = "Paused"
            summary["paused"] += 1
        elif is_online or eff_status == "IN_PROGRESS":
            ui_status = "ONLINE"
            ui_label = "Online"
            summary["online"] += 1
        else:
            ui_status = "PAUSED"
            ui_label = "Paused"
            summary["paused"] += 1

        is_final = eff_status in FINAL_STATUSES
        rows.append(
            {
                "student_id": student.id,
                "attempt_id": attempt.id,
                "full_name": _full_name(student),
                "matric_number": student.matric_number,
                "status": ui_status,
                "raw_status": eff_status,
                "status_label": ui_label,
                "answered_count": answered,
                "total_questions": total_q,
                "remaining_seconds": remaining_sec,
                "violation_count": int(attempt.violation_count or 0),
                "ip_address": attempt.ip_address or (session_info or {}).get("ip_address") or "",
                "computer_name": attempt.computer_name or (session_info or {}).get("computer_name") or "",
                "has_session": session_info is not None,
                "can_release": not is_final and session_info is not None,
                "can_extend": not is_final,
                "can_pause": not is_final and ui_status == "ONLINE",
                "can_resume": not is_final and ui_status == "PAUSED",
            }
        )

    return {
        "working_as": {
            "id": effective.id,
            "full_name": effective.full_name,
            "email": effective.email,
            "is_additional_role": is_additional,
        },
        "exam": {
            "id": exam.id,
            "title": exam.title,
            "type": exam.type,
            "course_code": course.code if course else "",
            "course_title": course.title if course else "",
            "duration_minutes": exam.duration_minutes,
            "status": exam.status,
            "is_active": is_exam_active(exam),
        },
        "summary": summary,
        "students": rows,
    }


@router.post("/attempts/{attempt_id}/release-login")
def release_student_login(
    attempt_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Release a stuck student session so they can log in again and resume saved state."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)
    attempt, exam, _course, student = _get_owned_attempt(db, attempt_id, effective)
    manager = _get_manager(request)

    if attempt.status in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot release login for a submitted attempt.",
        )

    manager.pause_attempt(attempt.id, db)
    manager.release_session(student.id)

    _audit(
        db,
        actor=current_user,
        effective_account=effective,
        is_additional_role=is_additional,
        action="RELEASE_LOGIN",
        target=f"attempt:{attempt.id} student:{student.matric_number}",
        detail=f"Released login session for exam '{exam.title}' (id={exam.id})",
        request=request,
    )
    db.commit()

    return {
        "ok": True,
        "attempt_id": attempt.id,
        "student_id": student.id,
        "matric_number": student.matric_number,
        "message": f"Login released for {student.matric_number}.",
    }


@router.post("/attempts/{attempt_id}/extend-time")
def extend_student_time(
    attempt_id: int,
    payload: ExtendTimeRequest,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Add extra minutes to a single student's active or paused exam attempt."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)
    attempt, exam, _course, student = _get_owned_attempt(db, attempt_id, effective)
    manager = _get_manager(request)

    if attempt.status in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot extend time for a submitted attempt.",
        )

    new_remaining = manager.extend_attempt_time(attempt.id, payload.minutes, db)

    _audit(
        db,
        actor=current_user,
        effective_account=effective,
        is_additional_role=is_additional,
        action="EXTEND_TIME",
        target=f"attempt:{attempt.id} student:{student.matric_number}",
        detail=f"Extended exam '{exam.title}' (id={exam.id}) by {payload.minutes} min (remaining={new_remaining}s)",
        request=request,
    )
    db.commit()

    return {
        "ok": True,
        "attempt_id": attempt.id,
        "added_minutes": payload.minutes,
        "remaining_seconds": new_remaining,
    }


@router.post("/attempts/{attempt_id}/pause")
def pause_student_attempt(
    attempt_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Manually pause one student's attempt and freeze their timer."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)
    attempt, exam, _course, student = _get_owned_attempt(db, attempt_id, effective)
    manager = _get_manager(request)

    if attempt.status in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot pause a submitted attempt.",
        )

    remaining = manager.tutor_pause_attempt(attempt.id, db)

    _audit(
        db,
        actor=current_user,
        effective_account=effective,
        is_additional_role=is_additional,
        action="PAUSE_ATTEMPT",
        target=f"attempt:{attempt.id} student:{student.matric_number}",
        detail=f"Paused attempt in exam '{exam.title}' (id={exam.id}, remaining={remaining}s)",
        request=request,
    )
    db.commit()

    return {
        "ok": True,
        "attempt_id": attempt.id,
        "status": "PAUSED",
        "remaining_seconds": remaining,
    }


@router.post("/attempts/{attempt_id}/resume")
def resume_student_attempt(
    attempt_id: int,
    request: Request,
    account_id: int | None = Query(default=None),
    current_user: User = Depends(require_tutor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Resume a manually paused student attempt and restart their timer."""
    effective, is_additional = _resolve_tutor_account(db, current_user, account_id)
    attempt, exam, _course, student = _get_owned_attempt(db, attempt_id, effective)
    manager = _get_manager(request)

    if attempt.status in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot resume a submitted attempt.",
        )

    remaining = manager.tutor_resume_attempt(attempt.id, db)

    _audit(
        db,
        actor=current_user,
        effective_account=effective,
        is_additional_role=is_additional,
        action="RESUME_ATTEMPT",
        target=f"attempt:{attempt.id} student:{student.matric_number}",
        detail=f"Resumed attempt in exam '{exam.title}' (id={exam.id}, remaining={remaining}s)",
        request=request,
    )
    db.commit()

    return {
        "ok": True,
        "attempt_id": attempt.id,
        "status": "IN_PROGRESS",
        "remaining_seconds": remaining,
    }
