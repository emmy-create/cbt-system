"""Server-authoritative exam engine: shuffle, heartbeats, timer, sessions, and grading."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import secrets
from threading import Lock
import time
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from server.app.models import (
    Answer,
    DEFAULT_GRADE_SCALE,
    Exam,
    ExamAttempt,
    InstitutionSettings,
    Question,
    utc_now,
)


HEARTBEAT_INTERVAL_SECONDS = 5
HEARTBEAT_TIMEOUT_SECONDS = 15.0
FLUSH_INTERVAL_SECONDS = 10.0
FINAL_STATUSES = {"SUBMITTED", "AUTO_SUBMITTED"}
DISPLAY_LABELS = ("A", "B", "C", "D")


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_matric(matric: str) -> str:
    """Normalise a matric number by trimming whitespace and upper-casing. Any format allowed."""
    return (matric or "").strip().upper()


def is_exam_active(exam: Exam, now: datetime | None = None) -> bool:
    """Evaluate whether an exam is currently active (schedule overrides manual status)."""
    current = _as_utc(now) or utc_now()
    start_at = _as_utc(exam.start_at)
    end_at = _as_utc(exam.end_at)
    if start_at is not None or end_at is not None:
        if start_at is not None and current < start_at:
            return False
        if end_at is not None and current > end_at:
            return False
        return True
    return exam.status == "ACTIVE"


def load_grade_scale(db: Session) -> list[dict[str, Any]]:
    """Return institution grade scale sorted highest min_percentage first."""
    settings = db.execute(select(InstitutionSettings)).scalars().first()
    raw_scale = DEFAULT_GRADE_SCALE
    if settings and settings.grade_scale_json:
        try:
            parsed = json.loads(settings.grade_scale_json)
            if isinstance(parsed, list) and parsed:
                raw_scale = parsed
        except (ValueError, TypeError):
            raw_scale = DEFAULT_GRADE_SCALE
    return sorted(
        raw_scale,
        key=lambda item: float(item.get("min_percentage", 0)),
        reverse=True,
    )


def compute_grade(percentage: float, grade_scale: list[dict[str, Any]]) -> str:
    """Map a percentage score to a letter grade using the configured scale."""
    for entry in grade_scale:
        if percentage >= float(entry.get("min_percentage", 0)):
            return str(entry.get("grade", "F"))
    return "F"


def grade_message(grade: str, passed: bool) -> str:
    """Return a short encouraging message for the result screen."""
    if not passed:
        return "Better Luck Next Time"
    if grade == "A":
        return "Excellent Performance!"
    if grade == "B":
        return "Very Good Result!"
    if grade == "C":
        return "Good Effort!"
    return "You Passed!"


def build_attempt_orders(
    exam: Exam,
    questions: list[Question],
) -> tuple[list[int], dict[str, list[str]]]:
    """Build per-student question order (respecting show_count) and option order."""
    rng = secrets.SystemRandom()
    selected = list(questions)
    if exam.shuffle_questions:
        rng.shuffle(selected)
    if exam.show_count is not None and 0 < exam.show_count < len(selected):
        selected = selected[: exam.show_count]

    question_order = [q.id for q in selected]
    option_order: dict[str, list[str]] = {}
    for q in selected:
        if q.type == "TRUE_FALSE":
            keys = ["A", "B"]
        else:
            keys = [
                k
                for k, val in (
                    ("A", q.option_a),
                    ("B", q.option_b),
                    ("C", q.option_c),
                    ("D", q.option_d),
                )
                if val is not None and str(val).strip() != ""
            ]
            if exam.shuffle_options and len(keys) > 1:
                rng.shuffle(keys)
        option_order[str(q.id)] = keys

    return question_order, option_order


def serialize_question_for_student(
    question: Question,
    option_keys: list[str],
    display_number: int,
    saved_option: str | None = None,
) -> dict[str, Any]:
    """Serialize a question for a student client without ever exposing correct_option."""
    text_by_key = {
        "A": question.option_a,
        "B": question.option_b,
        "C": question.option_c or "",
        "D": question.option_d or "",
    }
    options = []
    for idx, orig_key in enumerate(option_keys):
        label = DISPLAY_LABELS[idx] if idx < len(DISPLAY_LABELS) else orig_key
        options.append(
            {
                "label": label,
                "key": orig_key,
                "text": text_by_key.get(orig_key, ""),
            }
        )
    return {
        "number": display_number,
        "id": question.id,
        "type": question.type,
        "text": question.text,
        "marks": question.marks,
        "options": options,
        "selected_option": saved_option,
    }


def finalize_attempt(
    attempt: ExamAttempt,
    exam: Exam,
    db: Session,
    *,
    auto_submitted: bool = False,
) -> ExamAttempt:
    """Grade and finalize an exam attempt. Idempotent if already submitted."""
    if attempt.status in FINAL_STATUSES:
        return attempt

    question_ids: list[int] = json.loads(attempt.question_order_json or "[]")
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
    ans_by_qid = {a.question_id: a.selected_option.strip().upper() for a in answers}

    earned = 0.0
    for qid in question_ids:
        q = q_by_id.get(qid)
        if q is None:
            continue
        selected = ans_by_qid.get(qid)
        if selected and selected == (q.correct_option or "").strip().upper():
            earned += float(q.marks or 0.0)

    total_marks = float(exam.total_marks) if exam.total_marks and exam.total_marks > 0 else sum(
        float(q.marks or 0.0) for q in questions
    )
    if total_marks <= 0:
        total_marks = 1.0

    score = round(earned, 2)
    percentage = round((score / total_marks) * 100.0, 2)
    grade_scale = load_grade_scale(db)
    grade = compute_grade(percentage, grade_scale)

    attempt.score = score
    attempt.percentage = percentage
    attempt.grade = grade
    attempt.submitted_at = utc_now()
    attempt.status = "AUTO_SUBMITTED" if auto_submitted else "SUBMITTED"
    attempt.remaining_seconds = 0 if auto_submitted else max(0, int(attempt.remaining_seconds))
    db.commit()
    db.refresh(attempt)
    return attempt


@dataclass
class ActiveStudentSession:
    """In-memory active login session for a student."""

    sid: str
    last_seen_mono: float
    ip_address: str | None
    computer_name: str | None


@dataclass
class AttemptRuntimeState:
    """In-memory heartbeat and timer state for an active exam attempt."""

    attempt_id: int
    remaining_seconds: float
    status: str
    last_heartbeat_mono: float | None
    last_heartbeat_at: datetime | None
    last_flush_mono: float | None
    dirty: bool = False


class ExamSessionManager:
    """Thread-safe in-memory manager for single student sessions and buffered heartbeats."""

    def __init__(
        self,
        *,
        heartbeat_timeout: float = HEARTBEAT_TIMEOUT_SECONDS,
        flush_interval: float = FLUSH_INTERVAL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.heartbeat_timeout = heartbeat_timeout
        self.flush_interval = flush_interval
        self._clock = clock or time.monotonic
        self._lock = Lock()
        self._sessions: dict[int, ActiveStudentSession] = {}
        self._attempts: dict[int, AttemptRuntimeState] = {}

    def now_mono(self) -> float:
        return self._clock()

    def acquire_session(
        self,
        student_id: int,
        ip_address: str | None,
        computer_name: str | None,
    ) -> str | None:
        """Issue a new session ID if no live session exists; return None if blocked."""
        now = self.now_mono()
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is not None and (now - existing.last_seen_mono) < self.heartbeat_timeout:
                return None
            sid = secrets.token_urlsafe(24)
            self._sessions[student_id] = ActiveStudentSession(
                sid=sid,
                last_seen_mono=now,
                ip_address=ip_address,
                computer_name=computer_name,
            )
            return sid

    def is_session_valid(self, student_id: int, sid: str) -> bool:
        """Return True if sid matches the student's current active session."""
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is None or existing.sid != sid:
                return False
            return True

    def touch_session(self, student_id: int, sid: str) -> None:
        """Refresh last_seen_mono for an active student session."""
        now = self.now_mono()
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is not None and existing.sid == sid:
                existing.last_seen_mono = now

    def release_session(self, student_id: int, sid: str | None = None) -> None:
        """Release a student's active session (on logout or tutor release)."""
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is not None and (sid is None or existing.sid == sid):
                del self._sessions[student_id]

    def sync_attempt_start(self, attempt: ExamAttempt) -> None:
        """Initialize or resume in-memory tracking for an attempt without deducting downtime."""
        now = self.now_mono()
        with self._lock:
            state = self._attempts.get(attempt.id)
            if state is None:
                self._attempts[attempt.id] = AttemptRuntimeState(
                    attempt_id=attempt.id,
                    remaining_seconds=float(attempt.remaining_seconds),
                    status="IN_PROGRESS",
                    last_heartbeat_mono=now,
                    last_heartbeat_at=utc_now(),
                    last_flush_mono=now,
                    dirty=False,
                )
            else:
                # Resuming: never deduct time accumulated while paused or offline.
                state.status = "IN_PROGRESS"
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_now()
                state.dirty = True

    def get_attempt_remaining(self, attempt: ExamAttempt, db: Session) -> tuple[int, str]:
        """Return authoritative (remaining_seconds, status), pausing if heartbeats stopped."""
        if attempt.status in FINAL_STATUSES:
            return max(0, int(attempt.remaining_seconds)), attempt.status

        now = self.now_mono()
        should_flush = False
        remaining = int(attempt.remaining_seconds)
        status = attempt.status

        with self._lock:
            state = self._attempts.get(attempt.id)
            if state is None:
                # After server restart, DB remaining_seconds is preserved untouched.
                return max(0, int(attempt.remaining_seconds)), attempt.status

            if state.status == "IN_PROGRESS" and state.last_heartbeat_mono is not None:
                elapsed = now - state.last_heartbeat_mono
                if elapsed >= self.heartbeat_timeout:
                    state.status = "PAUSED"
                    state.dirty = True
                    should_flush = True
                elif elapsed > 0:
                    remaining = max(0, int(round(state.remaining_seconds - elapsed)))
                    status = state.status
                    return remaining, status
            remaining = max(0, int(round(state.remaining_seconds)))
            status = state.status

        if should_flush:
            self.flush_attempt(attempt.id, db)

        return remaining, status

    def record_heartbeat(
        self,
        attempt: ExamAttempt,
        exam: Exam,
        db: Session,
        *,
        student_id: int,
        sid: str,
    ) -> dict[str, Any]:
        """Process a 5-second client heartbeat in memory; flush to DB every ~10 seconds."""
        if attempt.status in FINAL_STATUSES:
            return {
                "status": attempt.status,
                "remaining_seconds": max(0, int(attempt.remaining_seconds)),
                "auto_submitted": attempt.status == "AUTO_SUBMITTED",
                "flushed": False,
            }

        now = self.now_mono()
        utc_ts = utc_now()
        should_flush = False
        auto_submit = False

        with self._lock:
            existing_session = self._sessions.get(student_id)
            if existing_session is not None and existing_session.sid == sid:
                existing_session.last_seen_mono = now

            state = self._attempts.get(attempt.id)
            if state is None:
                state = AttemptRuntimeState(
                    attempt_id=attempt.id,
                    remaining_seconds=float(attempt.remaining_seconds),
                    status="IN_PROGRESS",
                    last_heartbeat_mono=now,
                    last_heartbeat_at=utc_ts,
                    last_flush_mono=None,
                    dirty=True,
                )
                self._attempts[attempt.id] = state
                should_flush = True
            else:
                if state.status == "IN_PROGRESS" and state.last_heartbeat_mono is not None:
                    elapsed = max(0.0, now - state.last_heartbeat_mono)
                    if elapsed < self.heartbeat_timeout:
                        state.remaining_seconds = max(0.0, state.remaining_seconds - elapsed)
                    else:
                        # Silence exceeded timeout: downtime does not consume exam time.
                        should_flush = True
                elif state.status == "PAUSED":
                    should_flush = True

                state.status = "IN_PROGRESS"
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_ts
                state.dirty = True

                if state.remaining_seconds <= 0:
                    state.remaining_seconds = 0.0
                    auto_submit = True
                elif (
                    state.last_flush_mono is None
                    or (now - state.last_flush_mono) >= self.flush_interval
                ):
                    should_flush = True

            rem_out = max(0, int(round(state.remaining_seconds)))
            status_out = state.status

        if auto_submit:
            attempt.remaining_seconds = 0
            attempt.last_heartbeat_at = utc_ts
            finalize_attempt(attempt, exam, db, auto_submitted=True)
            self.clear_attempt(attempt.id)
            return {
                "status": attempt.status,
                "remaining_seconds": 0,
                "auto_submitted": True,
                "flushed": True,
            }

        flushed = False
        if should_flush:
            flushed = self.flush_attempt(attempt.id, db)

        return {
            "status": status_out,
            "remaining_seconds": rem_out,
            "auto_submitted": False,
            "flushed": flushed,
        }

    def pause_attempt(self, attempt_id: int, db: Session | None = None) -> None:
        """Pause an attempt in memory and optionally flush immediately to DB."""
        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is not None and state.status == "IN_PROGRESS":
                state.status = "PAUSED"
                state.dirty = True
        if db is not None:
            self.flush_attempt(attempt_id, db)

    def flush_attempt(self, attempt_id: int, db: Session) -> bool:
        """Persist one attempt's buffered heartbeat/timer state to the database."""
        now = self.now_mono()
        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is None or not state.dirty:
                return False
            rem = max(0, int(round(state.remaining_seconds)))
            status_val = state.status
            hb_at = state.last_heartbeat_at

        attempt = db.get(ExamAttempt, attempt_id)
        if attempt is None or attempt.status in FINAL_STATUSES:
            self.clear_attempt(attempt_id)
            return False

        attempt.remaining_seconds = rem
        attempt.status = status_val
        attempt.last_heartbeat_at = hb_at
        db.commit()

        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is not None:
                state.last_flush_mono = now
                state.dirty = False
        return True

    def clear_attempt(self, attempt_id: int) -> None:
        """Remove an attempt from in-memory tracking (e.g. after submission)."""
        with self._lock:
            self._attempts.pop(attempt_id, None)

    def flush_all(self, session_factory: sessionmaker[Session]) -> int:
        """Flush all dirty in-memory attempt states to the database."""
        with self._lock:
            dirty_ids = [aid for aid, st in self._attempts.items() if st.dirty]
        if not dirty_ids:
            return 0
        flushed = 0
        with session_factory() as db:
            for aid in dirty_ids:
                if self.flush_attempt(aid, db):
                    flushed += 1
        return flushed
