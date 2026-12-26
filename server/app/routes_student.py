"""Student authentication and server-authoritative exam routes."""

from __future__ import annotations

import json
import socket
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.deps import get_client_ip, get_db, get_settings_dep, require_student
from server.app.exam_engine import (
    ExamSessionManager,
    FINAL_STATUSES,
    HEARTBEAT_INTERVAL_SECONDS,
    build_attempt_orders,
    commit_with_retry,
    finalize_attempt,
    grade_message,
    is_exam_active,
    normalize_matric,
    record_violation,
    serialize_question_for_student,
)
from server.app.click_to_place import (
    CLICK_TO_PLACE_TYPE,
    is_click_to_place_correct,
    parse_config as parse_ctp_config,
    parse_placed_ids,
    validate_student_placed_ids,
)
from server.app.hot_area import (
    HOT_AREA_TYPE,
    is_hot_area_correct,
    parse_config as parse_ha_config,
    parse_selected_ids,
    validate_student_selected_ids,
)
from server.app.models import Answer, Course, Enrollment, Exam, ExamAttempt, Question, Student, utc_now
from server.app.security import create_access_token, verify_client_token


CLIENT_TOKEN_HEADER = "X-CBT-Client-Token"


router = APIRouter(tags=["student"])


class StudentLoginRequest(BaseModel):
    matric_number: str
    computer_name: str | None = None


class StartExamRequest(BaseModel):
    computer_name: str | None = None


class SaveAnswerRequest(BaseModel):
    question_id: int
    selected_option: str = ""
    placed_ids: list[str] | None = None
    selected_ids: list[str] | None = None


class ReportViolationRequest(BaseModel):
    kind: str = "FOCUS_LOST"


def _student_full_name(student: Student) -> str:
    return f"{student.surname} {student.other_names}".strip()


def _resolve_computer_name(provided: str | None, ip_address: str) -> str:
    cleaned = (provided or "").strip()
    if cleaned:
        return cleaned[:128]
    if ip_address in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return socket.gethostname()[:128]
    return f"PC-{ip_address}"[:128]


def _get_manager(request: Request) -> ExamSessionManager:
    return request.app.state.exam_manager


def _get_owned_attempt(db: Session, attempt_id: int, student_id: int) -> tuple[ExamAttempt, Exam]:
    attempt = db.get(ExamAttempt, attempt_id)
    if attempt is None or attempt.student_id != student_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam attempt not found.",
        )
    exam = db.get(Exam, attempt.exam_id)
    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )
    return attempt, exam


def _build_attempt_payload(
    attempt: ExamAttempt,
    exam: Exam,
    course: Course | None,
    student: Student,
    db: Session,
    manager: ExamSessionManager,
) -> dict[str, Any]:
    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
    option_order: dict[str, list[str]] = json.loads(attempt.option_order_json or "{}")

    if question_ids:
        questions = list(
            db.execute(select(Question).where(Question.id.in_(question_ids))).scalars().all()
        )
    else:
        questions = []
    q_by_id = {q.id: q for q in questions}

    answers = list(
        db.execute(select(Answer).where(Answer.attempt_id == attempt.id)).scalars().all()
    )
    ans_by_qid = {a.question_id: a for a in answers}

    serialized_questions = []
    answers_map: dict[str, Any] = {}
    for idx, qid in enumerate(question_ids, start=1):
        q = q_by_id.get(qid)
        if q is None:
            continue
        ans = ans_by_qid.get(qid)
        if q.type == CLICK_TO_PLACE_TYPE:
            keys = option_order.get(str(qid)) or []
            placed = parse_placed_ids(ans.answer_json) if ans else []
            if placed:
                answers_map[str(qid)] = placed
            serialized_questions.append(
                serialize_question_for_student(q, keys, idx, saved_placed_ids=placed)
            )
        elif q.type == HOT_AREA_TYPE:
            sel_ids = parse_selected_ids(ans.answer_json) if ans else []
            if sel_ids:
                answers_map[str(qid)] = sel_ids
            serialized_questions.append(
                serialize_question_for_student(q, [], idx, saved_placed_ids=sel_ids)
            )
        else:
            keys = option_order.get(str(qid)) or ["A", "B", "C", "D"]
            sel = ans.selected_option if ans else None
            if sel:
                answers_map[str(qid)] = sel
            serialized_questions.append(
                serialize_question_for_student(q, keys, idx, saved_option=sel)
            )

    remaining_seconds, effective_status = manager.get_attempt_remaining(attempt, db)

    return {
        "attempt_id": attempt.id,
        "exam_id": exam.id,
        "exam_title": exam.title,
        "exam_type": exam.type,
        "course_code": course.code if course else "",
        "course_title": course.title if course else "",
        "duration_minutes": exam.duration_minutes,
        "total_marks": exam.total_marks,
        "pass_mark": exam.pass_mark,
        "instructions": exam.instructions or "",
        "allow_review": bool(exam.allow_review),
        "status": effective_status,
        "remaining_seconds": remaining_seconds,
        "heartbeat_interval_seconds": HEARTBEAT_INTERVAL_SECONDS,
        "student_name": _student_full_name(student),
        "matric_number": student.matric_number,
        "total_questions": len(serialized_questions),
        "answered_count": len(answers_map),
        "answers": answers_map,
        "questions": serialized_questions,
    }


@router.post("/api/auth/student-login")
def student_login(
    payload: StudentLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Authenticate a student by matric number only (browser allowed in dev mode only)."""
    if not settings.dev:
        client_token = request.headers.get(CLIENT_TOKEN_HEADER)
        if not verify_client_token(
            client_token,
            secret=request.app.state.jwt_secret,
            server_id=request.app.state.server_id,
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Please use the exam app.",
            )

    ip = get_client_ip(request)
    fail_limiter = getattr(request.app.state, "student_fail_rate_limiter", request.app.state.login_rate_limiter)
    limit_key = f"student_fail:{ip}"
    if fail_limiter.is_limited(limit_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed matric login attempts. Please wait a minute and try again.",
        )

    matric = normalize_matric(payload.matric_number)
    if not matric:
        fail_limiter.record_failure(limit_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter your matric number.",
        )

    student = db.execute(
        select(Student).where(Student.matric_number == matric)
    ).scalars().first()
    if student is None:
        fail_limiter.record_failure(limit_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No student found with that matric number.",
        )

    course_ids = list(
        db.execute(
            select(Enrollment.course_id).where(Enrollment.student_id == student.id)
        ).scalars().all()
    )
    if not course_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active exams are available for your matric number.",
        )

    exams = list(
        db.execute(select(Exam).where(Exam.course_id.in_(course_ids))).scalars().all()
    )
    has_active_exam = any(is_exam_active(e) for e in exams)
    if not has_active_exam:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active exams are available for your matric number.",
        )

    computer_name = _resolve_computer_name(payload.computer_name, ip)
    manager = _get_manager(request)
    sid = manager.acquire_session(student.id, ip, computer_name)
    if sid is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This matric number is already logged in on another computer.",
        )

    token = create_access_token(
        user_id=student.id,
        role="STUDENT",
        secret=request.app.state.jwt_secret,
        extra_claims={"sid": sid},
    )

    return {
        "access_token": token,
        "token_type": "bearer",
        "role": "STUDENT",
        "student_id": student.id,
        "matric_number": student.matric_number,
        "full_name": _student_full_name(student),
        "department": student.department or "",
        "level": student.level,
    }


@router.post("/api/student/logout")
def student_logout(
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Pause active attempts, flush timer state, and release the student session."""
    student, sid = ctx
    manager = _get_manager(request)
    attempts = list(
        db.execute(
            select(ExamAttempt).where(
                ExamAttempt.student_id == student.id,
                ExamAttempt.status.in_(["IN_PROGRESS", "PAUSED"]),
            )
        ).scalars().all()
    )
    for attempt in attempts:
        manager.pause_attempt(attempt.id, db)
    manager.release_session(student.id, sid)
    return {"ok": True}


@router.get("/api/student/dashboard")
def student_dashboard(
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return student profile info and active exams for enrolled courses."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)

    enrollments = list(
        db.execute(
            select(Course)
            .join(Enrollment, Enrollment.course_id == Course.id)
            .where(Enrollment.student_id == student.id)
        ).scalars().all()
    )
    course_by_id = {c.id: c for c in enrollments}
    course_ids = list(course_by_id.keys())

    exam_items: list[dict[str, Any]] = []
    if course_ids:
        exams = list(
            db.execute(
                select(Exam)
                .where(Exam.course_id.in_(course_ids))
                .order_by(Exam.id.asc())
            ).scalars().all()
        )
        attempts = list(
            db.execute(
                select(ExamAttempt).where(ExamAttempt.student_id == student.id)
            ).scalars().all()
        )
        attempt_by_exam = {a.exam_id: a for a in attempts}

        q_counts = dict(
            db.execute(
                select(Question.exam_id, func.count(Question.id))
                .where(Question.exam_id.in_([e.id for e in exams]))
                .group_by(Question.exam_id)
            ).all()
        ) if exams else {}

        for exam in exams:
            if not is_exam_active(exam):
                continue
            course = course_by_id.get(exam.course_id)
            attempt = attempt_by_exam.get(exam.id)
            pool_count = int(q_counts.get(exam.id, 0))
            display_q_count = (
                min(exam.show_count, pool_count)
                if exam.show_count is not None and exam.show_count > 0
                else pool_count
            )
            attempt_status = attempt.status if attempt else "NONE"
            exam_items.append(
                {
                    "id": exam.id,
                    "title": exam.title,
                    "type": exam.type,
                    "course_code": course.code if course else "",
                    "course_title": course.title if course else "",
                    "duration_minutes": exam.duration_minutes,
                    "total_marks": exam.total_marks,
                    "pass_mark": exam.pass_mark,
                    "question_count": display_q_count,
                    "instructions": exam.instructions or "",
                    "allow_review": bool(exam.allow_review),
                    "attempt_id": attempt.id if attempt else None,
                    "attempt_status": attempt_status,
                    "is_submitted": attempt_status in FINAL_STATUSES,
                }
            )

    return {
        "student": {
            "id": student.id,
            "full_name": _student_full_name(student),
            "matric_number": student.matric_number,
            "department": student.department or "",
            "level": student.level,
        },
        "exam_count": len(exam_items),
        "exams": exam_items,
    }


@router.post("/api/student/exams/{exam_id}/start")
def start_or_resume_exam(
    exam_id: int,
    request: Request,
    payload: StartExamRequest | None = None,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Start a new shuffled attempt or resume an existing IN_PROGRESS/PAUSED attempt."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)

    exam = db.get(Exam, exam_id)
    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )

    enrollment = db.execute(
        select(Enrollment).where(
            Enrollment.student_id == student.id,
            Enrollment.course_id == exam.course_id,
        )
    ).scalars().first()
    if enrollment is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not registered for this course.",
        )

    ip = get_client_ip(request)
    computer_name = _resolve_computer_name(payload.computer_name if payload else None, ip)
    course = db.get(Course, exam.course_id)

    attempt = db.execute(
        select(ExamAttempt).where(
            ExamAttempt.exam_id == exam.id,
            ExamAttempt.student_id == student.id,
        )
    ).scalars().first()

    if attempt is not None:
        if attempt.status in FINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You have already submitted this exam.",
            )
        if not is_exam_active(exam):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This exam is no longer active.",
            )
        attempt.ip_address = ip
        attempt.computer_name = computer_name
        attempt.status = "IN_PROGRESS"
        attempt.last_heartbeat_at = utc_now()
        commit_with_retry(db)
        db.refresh(attempt)
        manager.sync_attempt_start(attempt)
        return _build_attempt_payload(attempt, exam, course, student, db, manager)

    if not is_exam_active(exam):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This exam is not currently active.",
        )

    questions = list(
        db.execute(
            select(Question).where(Question.exam_id == exam.id).order_by(Question.id.asc())
        ).scalars().all()
    )
    if not questions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This exam has no questions yet.",
        )

    question_order, option_order = build_attempt_orders(exam, questions)
    attempt = ExamAttempt(
        exam_id=exam.id,
        student_id=student.id,
        status="IN_PROGRESS",
        started_at=utc_now(),
        remaining_seconds=int(exam.duration_minutes) * 60,
        last_heartbeat_at=utc_now(),
        ip_address=ip,
        computer_name=computer_name,
        question_order_json=json.dumps(question_order),
        option_order_json=json.dumps(option_order),
    )
    db.add(attempt)
    commit_with_retry(db)
    db.refresh(attempt)
    manager.sync_attempt_start(attempt)
    return _build_attempt_payload(attempt, exam, course, student, db, manager)


@router.get("/api/student/attempts/{attempt_id}")
def get_attempt_state(
    attempt_id: int,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return full shuffled question list (no answers), saved answers, and remaining time."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)
    course = db.get(Course, exam.course_id)
    return _build_attempt_payload(attempt, exam, course, student, db, manager)


@router.put("/api/student/attempts/{attempt_id}/answers")
def save_answer(
    attempt_id: int,
    payload: SaveAnswerRequest,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Immediately persist one student answer against its original option key."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)

    if attempt.status in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This exam has already been submitted.",
        )

    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
    if payload.question_id not in question_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Question is not part of this exam attempt.",
        )

    question = db.get(Question, payload.question_id)
    if question is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Question not found.",
        )

    existing = db.execute(
        select(Answer).where(
            Answer.attempt_id == attempt.id,
            Answer.question_id == payload.question_id,
        )
    ).scalars().first()

    if question.type == CLICK_TO_PLACE_TYPE:
        cfg = parse_ctp_config(question.config_json)
        try:
            cleaned_placed = validate_student_placed_ids(cfg, payload.placed_ids or [])
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        if not cleaned_placed:
            if existing is not None:
                db.delete(existing)
        elif existing is None:
            db.add(
                Answer(
                    attempt_id=attempt.id,
                    question_id=payload.question_id,
                    selected_option="",
                    answer_json=json.dumps(cleaned_placed),
                    saved_at=utc_now(),
                )
            )
        else:
            existing.selected_option = ""
            existing.answer_json = json.dumps(cleaned_placed)
            existing.saved_at = utc_now()
        commit_with_retry(db)

        answered_count = int(
            db.execute(
                select(func.count(Answer.question_id)).where(Answer.attempt_id == attempt.id)
            ).scalar_one()
        )
        return {
            "saved": True,
            "attempt_id": attempt.id,
            "question_id": payload.question_id,
            "placed_ids": cleaned_placed,
            "answered_count": answered_count,
        }

    if question.type == HOT_AREA_TYPE:
        cfg = parse_ha_config(question.config_json)
        raw_ids = payload.selected_ids if payload.selected_ids is not None else (payload.placed_ids or [])
        try:
            cleaned_selected = validate_student_selected_ids(cfg, raw_ids)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        if not cleaned_selected:
            if existing is not None:
                db.delete(existing)
        elif existing is None:
            db.add(
                Answer(
                    attempt_id=attempt.id,
                    question_id=payload.question_id,
                    selected_option="",
                    answer_json=json.dumps(cleaned_selected),
                    saved_at=utc_now(),
                )
            )
        else:
            existing.selected_option = ""
            existing.answer_json = json.dumps(cleaned_selected)
            existing.saved_at = utc_now()
        commit_with_retry(db)

        answered_count = int(
            db.execute(
                select(func.count(Answer.question_id)).where(Answer.attempt_id == attempt.id)
            ).scalar_one()
        )
        return {
            "saved": True,
            "attempt_id": attempt.id,
            "question_id": payload.question_id,
            "selected_ids": cleaned_selected,
            "answered_count": answered_count,
        }

    selected = (payload.selected_option or "").strip().upper()
    option_order: dict[str, list[str]] = json.loads(attempt.option_order_json or "{}")
    valid_keys = [k.upper() for k in option_order.get(str(payload.question_id), ["A", "B", "C", "D"])]
    if selected not in valid_keys:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid option key.",
        )

    if existing is None:
        db.add(
            Answer(
                attempt_id=attempt.id,
                question_id=payload.question_id,
                selected_option=selected,
                answer_json=None,
                saved_at=utc_now(),
            )
        )
    else:
        existing.selected_option = selected
        existing.answer_json = None
        existing.saved_at = utc_now()
    commit_with_retry(db)

    answered_count = int(
        db.execute(
            select(func.count(Answer.question_id)).where(Answer.attempt_id == attempt.id)
        ).scalar_one()
    )
    return {
        "saved": True,
        "attempt_id": attempt.id,
        "question_id": payload.question_id,
        "selected_option": selected,
        "answered_count": answered_count,
    }


@router.post("/api/student/attempts/{attempt_id}/heartbeat")
def attempt_heartbeat(
    attempt_id: int,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Receive a 5-second heartbeat in memory and flush to DB roughly every 10 seconds."""
    student, sid = ctx
    manager = _get_manager(request)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)

    if attempt.status not in FINAL_STATUSES and not is_exam_active(exam):
        finalize_attempt(attempt, exam, db, auto_submitted=True)
        manager.clear_attempt(attempt.id)
        return {
            "status": attempt.status,
            "remaining_seconds": 0,
            "auto_submitted": True,
            "flushed": True,
            "server_time": utc_now().isoformat(),
        }

    result = manager.record_heartbeat(attempt, exam, db, student_id=student.id, sid=sid)
    result["server_time"] = utc_now().isoformat()
    return result


@router.post("/api/student/attempts/{attempt_id}/violations")
def report_attempt_violation(
    attempt_id: int,
    payload: ReportViolationRequest,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record a client-reported violation (e.g. focus lost). Auto-submits on the 3rd."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)
    result = record_violation(attempt, exam, payload.kind, db, manager=manager)
    result["server_time"] = utc_now().isoformat()
    return result


@router.get("/api/student/attempts/{attempt_id}/summary")
def attempt_summary(
    attempt_id: int,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return server-confirmed answer counts before showing/confirming Submit."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, _exam = _get_owned_attempt(db, attempt_id, student.id)

    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
    total_questions = len(question_ids)
    answered_count = int(
        db.execute(
            select(func.count(Answer.question_id)).where(Answer.attempt_id == attempt.id)
        ).scalar_one()
    )
    return {
        "attempt_id": attempt.id,
        "status": attempt.status,
        "total_questions": total_questions,
        "answered_count": answered_count,
        "unanswered_count": max(0, total_questions - answered_count),
    }


@router.post("/api/student/attempts/{attempt_id}/submit")
def submit_attempt(
    attempt_id: int,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Finalize an exam attempt, calculate and store score/percentage/grade."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)

    already_submitted = attempt.status in FINAL_STATUSES
    if not already_submitted:
        manager.flush_attempt(attempt.id, db)
        db.refresh(attempt)
        finalize_attempt(attempt, exam, db, auto_submitted=False)
        manager.clear_attempt(attempt.id)

    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
    total_questions = len(question_ids)
    answered_count = int(
        db.execute(
            select(func.count(Answer.question_id)).where(Answer.attempt_id == attempt.id)
        ).scalar_one()
    )
    return {
        "attempt_id": attempt.id,
        "status": attempt.status,
        "already_submitted": already_submitted,
        "allow_review": bool(exam.allow_review),
        "total_questions": total_questions,
        "answered_count": answered_count,
        "unanswered_count": max(0, total_questions - answered_count),
        "submitted_at": attempt.submitted_at.isoformat() if attempt.submitted_at else None,
    }


@router.get("/api/student/attempts/{attempt_id}/result")
def attempt_result(
    attempt_id: int,
    request: Request,
    ctx: tuple[Student, str] = Depends(require_student),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return full exam result if Allow Review is ON, else only a submission confirmation."""
    student, sid = ctx
    manager = _get_manager(request)
    manager.touch_session(student.id, sid)
    attempt, exam = _get_owned_attempt(db, attempt_id, student.id)

    if attempt.status not in FINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Exam has not been submitted yet.",
        )

    if not exam.allow_review:
        return {
            "attempt_id": attempt.id,
            "submitted": True,
            "allow_review": False,
            "exam_title": exam.title,
            "message": "Exam submitted",
        }

    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
    total_questions = len(question_ids)
    answers = list(
        db.execute(select(Answer).where(Answer.attempt_id == attempt.id)).scalars().all()
    )
    ans_by_qid = {a.question_id: a for a in answers}
    answered_count = len(ans_by_qid)

    questions = list(
        db.execute(select(Question).where(Question.id.in_(question_ids))).scalars().all()
    ) if question_ids else []
    q_by_id = {q.id: q for q in questions}
    correct_count = 0
    for qid in question_ids:
        ans = ans_by_qid.get(qid)
        q = q_by_id.get(qid)
        if ans is None or q is None:
            continue
        if q.type == CLICK_TO_PLACE_TYPE:
            cfg = parse_ctp_config(q.config_json)
            if is_click_to_place_correct(cfg, parse_placed_ids(ans.answer_json)):
                correct_count += 1
        elif q.type == HOT_AREA_TYPE:
            cfg = parse_ha_config(q.config_json)
            if is_hot_area_correct(cfg, parse_selected_ids(ans.answer_json)):
                correct_count += 1
        elif (ans.selected_option or "").strip().upper() == (q.correct_option or "").strip().upper():
            correct_count += 1

    score = float(attempt.score or 0.0)
    percentage = float(attempt.percentage or 0.0)
    grade = attempt.grade or "F"
    passed = score >= float(exam.pass_mark)

    return {
        "attempt_id": attempt.id,
        "submitted": True,
        "allow_review": True,
        "exam_title": exam.title,
        "status": attempt.status,
        "grade": grade,
        "message": grade_message(grade, passed),
        "passed": passed,
        "result_label": "PASSED" if passed else "FAILED",
        "score": score,
        "total_marks": float(exam.total_marks),
        "pass_mark": float(exam.pass_mark),
        "percentage": percentage,
        "total_questions": total_questions,
        "answered_count": answered_count,
        "unanswered_count": max(0, total_questions - answered_count),
        "correct_count": correct_count,
        "submitted_at": attempt.submitted_at.isoformat() if attempt.submitted_at else None,
    }
