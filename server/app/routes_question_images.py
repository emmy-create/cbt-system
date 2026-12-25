"""Authorised serving of question and answer-option images (v1.4).

Access rules:
- Unauthenticated: 401
- ADMIN: 403 (Admin must never see questions or question images)
- TUTOR: only if the tutor (or an active Additional Role transfer) owns the exam's course
- STUDENT: only if the student has an active (IN_PROGRESS / PAUSED) attempt on that exam
  AND this question is included in their attempt's question_order_json
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.deps import get_db, get_settings_dep
from server.app.models import (
    AccountTransfer,
    Course,
    Exam,
    ExamAttempt,
    Question,
    Student,
    User,
)
from server.app.question_images import (
    SLOT_TO_COLUMN,
    media_type_for_filename,
    normalize_slot,
    resolve_question_image_path,
)
from server.app.security import decode_access_token


router = APIRouter(tags=["question-images"])
_bearer_scheme = HTTPBearer(auto_error=False)
ACTIVE_ATTEMPT_STATUSES = {"IN_PROGRESS", "PAUSED"}


def _tutor_owns_course(db: Session, tutor_id: int, course: Course) -> bool:
    if course.tutor_id is None:
        return False
    if course.tutor_id == tutor_id:
        return True
    transfer = db.execute(
        select(AccountTransfer).where(
            AccountTransfer.account_id == course.tutor_id,
            AccountTransfer.holder_id == tutor_id,
            AccountTransfer.mode == "ADDITIONAL_ROLE",
            AccountTransfer.active.is_(True),
        )
    ).scalars().first()
    return transfer is not None


@router.get("/api/questions/{question_id}/images/{slot}")
def get_question_image(
    question_id: int,
    slot: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> FileResponse:
    """Serve a question or option image only to authorised Tutor or active Student."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    try:
        payload = decode_access_token(credentials.credentials, request.app.state.jwt_secret)
        role = str(payload.get("role", "")).upper()
        subject_id = int(payload["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )

    if role == "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins cannot view exam questions or images.",
        )

    norm_slot = normalize_slot(slot)
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found.",
        )

    if role == "TUTOR":
        user = db.get(User, subject_id)
        if user is None or user.role != "TUTOR" or user.status != "ACTIVE":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        exam = db.get(Exam, question.exam_id)
        course = db.get(Course, exam.course_id) if exam else None
        if exam is None or course is None or not _tutor_owns_course(db, user.id, course):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to view this image.",
            )
    elif role == "STUDENT":
        sid = str(payload.get("sid", ""))
        manager = request.app.state.exam_manager
        if not sid or not manager.is_session_valid(subject_id, sid):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired or opened on another computer.",
            )
        student = db.get(Student, subject_id)
        if student is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        attempt = db.execute(
            select(ExamAttempt).where(
                ExamAttempt.exam_id == question.exam_id,
                ExamAttempt.student_id == student.id,
            )
        ).scalars().first()
        if attempt is None or attempt.status not in ACTIVE_ATTEMPT_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not currently taking this exam.",
            )
        try:
            q_order = [int(x) for x in json.loads(attempt.question_order_json or "[]")]
        except (ValueError, TypeError):
            q_order = []
        if question.id not in q_order:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This question is not part of your current exam.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        )

    column_name = SLOT_TO_COLUMN[norm_slot]
    filename = getattr(question, column_name, None)
    file_path = resolve_question_image_path(settings, filename)
    if file_path is None or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found.",
        )

    return FileResponse(
        path=str(file_path),
        media_type=media_type_for_filename(filename),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
