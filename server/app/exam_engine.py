"""Server-authoritative exam engine: shuffle, heartbeats, timer, sessions, and grading."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import random
import secrets
from threading import Lock
import time
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from server.app.click_to_place import (
    CLICK_TO_PLACE_TYPE,
    get_pool_items_by_id,
    get_shuffled_pool_ids,
    is_click_to_place_correct,
    parse_config as parse_ctp_config,
    parse_placed_ids,
)
from server.app.hot_area import (
    HOT_AREA_TYPE,
    get_correct_box_ids,
    is_hot_area_correct,
    parse_config as parse_ha_config,
    parse_selected_ids,
    serialize_boxes_for_student,
)
from server.app.models import (
    Answer,
    DEFAULT_GRADE_SCALE,
    Exam,
    ExamAttempt,
    InstitutionSettings,
    Question,
    Violation,
    utc_now,
)


logger = logging.getLogger("cbt.engine")

HEARTBEAT_INTERVAL_SECONDS = 5
HEARTBEAT_TIMEOUT_SECONDS = 15.0
FLUSH_INTERVAL_SECONDS = 10.0
MAX_VIOLATIONS = 3
FINAL_STATUSES = {"SUBMITTED", "AUTO_SUBMITTED"}
DISPLAY_LABELS = ("A", "B", "C", "D")


def commit_with_retry(db: Session, max_attempts: int = 8) -> None:
    """Commit a SQLAlchemy session with short jittered retries on SQLite lock contention."""
    for attempt in range(max_attempts):
        try:
            db.commit()
            return
        except OperationalError as exc:
            db.rollback()
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < max_attempts - 1:
                time.sleep(0.02 * (2 ** min(attempt, 5)) + random.uniform(0.0, 0.03))
                continue
            raise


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
        if q.type == CLICK_TO_PLACE_TYPE:
            cfg = parse_ctp_config(q.config_json)
            keys = get_shuffled_pool_ids(cfg, rng)
        elif q.type == HOT_AREA_TYPE:
            keys = []
        elif q.type == "TRUE_FALSE":
            keys = ["A", "B"]
        else:
            keys = [
                k
                for k, text_val, img_val in (
                    ("A", q.option_a, q.option_a_image),
                    ("B", q.option_b, q.option_b_image),
                    ("C", q.option_c, q.option_c_image),
                    ("D", q.option_d, q.option_d_image),
                )
                if (text_val is not None and str(text_val).strip() != "") or bool(img_val)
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
    saved_placed_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Serialize a question for a student client without ever exposing correct answers or order."""
    from server.app.question_images import image_url_for

    if question.type == CLICK_TO_PLACE_TYPE:
        cfg = parse_ctp_config(question.config_json)
        pool_map = get_pool_items_by_id(cfg)
        pool = [pool_map[bid] for bid in option_keys if bid in pool_map]
        # Include any newly added IDs? No, only IDs in the attempt's frozen shuffled order.
        if not pool and pool_map:
            rng = secrets.SystemRandom()
            fallback_ids = list(pool_map.keys())
            rng.shuffle(fallback_ids)
            pool = [pool_map[bid] for bid in fallback_ids]
        return {
            "number": display_number,
            "id": question.id,
            "type": question.type,
            "text": question.text,
            "image_url": image_url_for(question.id, "question", question.image_path),
            "marks": question.marks,
            "mode": cfg["mode"],
            "slot_count": len(cfg.get("items", [])),
            "pool": pool,
            "placed_ids": list(saved_placed_ids or []),
            "options": [],
            "selected_option": None,
        }

    if question.type == HOT_AREA_TYPE:
        cfg = parse_ha_config(question.config_json)
        correct_count = len(get_correct_box_ids(cfg))
        return {
            "number": display_number,
            "id": question.id,
            "type": question.type,
            "text": question.text,
            "image_url": image_url_for(question.id, "question", question.image_path),
            "marks": question.marks,
            "show_outlines": bool(cfg.get("show_outlines", True)),
            "choose_count": correct_count if correct_count > 1 else None,
            "boxes": serialize_boxes_for_student(cfg),
            "selected_ids": list(saved_placed_ids or []),
            "options": [],
            "selected_option": None,
        }

    text_by_key = {
        "A": question.option_a,
        "B": question.option_b,
        "C": question.option_c or "",
        "D": question.option_d or "",
    }
    image_by_key = {
        "A": question.option_a_image,
        "B": question.option_b_image,
        "C": question.option_c_image,
        "D": question.option_d_image,
    }
    options = []
    for idx, orig_key in enumerate(option_keys):
        label = DISPLAY_LABELS[idx] if idx < len(DISPLAY_LABELS) else orig_key
        options.append(
            {
                "label": label,
                "key": orig_key,
                "text": text_by_key.get(orig_key, ""),
                "image_url": image_url_for(
                    question.id, orig_key.lower(), image_by_key.get(orig_key)
                ),
            }
        )
    return {
        "number": display_number,
        "id": question.id,
        "type": question.type,
        "text": question.text,
        "image_url": image_url_for(question.id, "question", question.image_path),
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
    ans_by_qid = {a.question_id: a for a in answers}

    earned = 0.0
    for qid in question_ids:
        q = q_by_id.get(qid)
        if q is None:
            continue
        ans = ans_by_qid.get(qid)
        if ans is None:
            continue
        if q.type == CLICK_TO_PLACE_TYPE:
            cfg = parse_ctp_config(q.config_json)
            placed = parse_placed_ids(ans.answer_json)
            if is_click_to_place_correct(cfg, placed):
                earned += float(q.marks or 0.0)
        elif q.type == HOT_AREA_TYPE:
            cfg = parse_ha_config(q.config_json)
            sel_ids = parse_selected_ids(ans.answer_json)
            if is_hot_area_correct(cfg, sel_ids):
                earned += float(q.marks or 0.0)
        else:
            selected = (ans.selected_option or "").strip().upper()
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
    commit_with_retry(db)
    db.refresh(attempt)
    return attempt


def record_violation(
    attempt: ExamAttempt,
    exam: Exam,
    kind: str,
    db: Session,
    manager: "ExamSessionManager | None" = None,
) -> dict[str, Any]:
    """Record a violation with timestamp and auto-submit on the 3rd violation."""
    if attempt.status in FINAL_STATUSES:
        return {
            "attempt_id": attempt.id,
            "violation_count": int(attempt.violation_count or 0),
            "max_violations": MAX_VIOLATIONS,
            "status": attempt.status,
            "auto_submitted": attempt.status == "AUTO_SUBMITTED",
        }

    cleaned_kind = (kind or "FOCUS_LOST").strip().upper()[:64] or "FOCUS_LOST"
    db.add(Violation(attempt_id=attempt.id, kind=cleaned_kind, at=utc_now()))
    attempt.violation_count = int(attempt.violation_count or 0) + 1
    commit_with_retry(db)
    db.refresh(attempt)

    auto_submitted = False
    if attempt.violation_count >= MAX_VIOLATIONS:
        if manager is not None:
            manager.flush_attempt(attempt.id, db)
            db.refresh(attempt)
        finalize_attempt(attempt, exam, db, auto_submitted=True)
        if manager is not None:
            manager.clear_attempt(attempt.id)
        auto_submitted = True

    return {
        "attempt_id": attempt.id,
        "violation_count": int(attempt.violation_count),
        "max_violations": MAX_VIOLATIONS,
        "status": attempt.status,
        "auto_submitted": auto_submitted,
    }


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
    manual_paused: bool = False
    version: int = 0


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

    def is_student_online(self, student_id: int) -> bool:
        """Return True if student has a live session within heartbeat_timeout."""
        now = self.now_mono()
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is None:
                return False
            return (now - existing.last_seen_mono) < self.heartbeat_timeout

    def get_session_info(self, student_id: int) -> dict[str, Any] | None:
        """Return session metadata if a student has a live session."""
        now = self.now_mono()
        with self._lock:
            existing = self._sessions.get(student_id)
            if existing is None:
                return None
            return {
                "online": (now - existing.last_seen_mono) < self.heartbeat_timeout,
                "ip_address": existing.ip_address,
                "computer_name": existing.computer_name,
            }

    def sync_attempt_start(self, attempt: ExamAttempt) -> None:
        """Initialize or resume in-memory tracking for an attempt without deducting downtime."""
        now = self.now_mono()
        with self._lock:
            state = self._attempts.get(attempt.id)
            if state is None:
                self._attempts[attempt.id] = AttemptRuntimeState(
                    attempt_id=attempt.id,
                    remaining_seconds=float(attempt.remaining_seconds),
                    status="PAUSED" if attempt.status == "PAUSED" else "IN_PROGRESS",
                    last_heartbeat_mono=now,
                    last_heartbeat_at=utc_now(),
                    last_flush_mono=now,
                    dirty=False,
                    manual_paused=False,
                    version=1,
                )
            else:
                # Resuming: never deduct time accumulated while paused or offline.
                if not state.manual_paused:
                    state.status = "IN_PROGRESS"
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_now()
                state.dirty = True
                state.version += 1

    def get_live_state(self, attempt: ExamAttempt) -> tuple[int, str, bool]:
        """Read-only snapshot: (remaining_seconds, effective_status, is_online)."""
        if attempt.status in FINAL_STATUSES:
            return max(0, int(attempt.remaining_seconds)), attempt.status, False

        now = self.now_mono()
        with self._lock:
            session = self._sessions.get(attempt.student_id)
            online = session is not None and (now - session.last_seen_mono) < self.heartbeat_timeout
            state = self._attempts.get(attempt.id)
            if state is None:
                return max(0, int(attempt.remaining_seconds)), attempt.status, online

            if state.manual_paused or state.status == "PAUSED":
                return max(0, int(round(state.remaining_seconds))), "PAUSED", online

            if state.status == "IN_PROGRESS" and state.last_heartbeat_mono is not None:
                elapsed = max(0.0, now - state.last_heartbeat_mono)
                if elapsed >= self.heartbeat_timeout:
                    return max(0, int(round(state.remaining_seconds))), "PAUSED", online
                return max(0, int(round(state.remaining_seconds - elapsed))), "IN_PROGRESS", online

            return max(0, int(round(state.remaining_seconds))), state.status, online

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
        """Process a 5-second client heartbeat purely in memory (batched DB flush every ~10s)."""
        if attempt.status in FINAL_STATUSES:
            return {
                "status": attempt.status,
                "remaining_seconds": max(0, int(attempt.remaining_seconds)),
                "auto_submitted": attempt.status == "AUTO_SUBMITTED",
                "flushed": False,
            }

        now = self.now_mono()
        utc_ts = utc_now()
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
                    last_flush_mono=now,
                    dirty=True,
                    manual_paused=False,
                    version=1,
                )
                self._attempts[attempt.id] = state
            elif state.manual_paused:
                # Tutor paused this student: keep session alive, freeze clock, keep PAUSED.
                state.status = "PAUSED"
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_ts
                state.dirty = True
                state.version += 1
            else:
                if state.status == "IN_PROGRESS" and state.last_heartbeat_mono is not None:
                    elapsed = max(0.0, now - state.last_heartbeat_mono)
                    if elapsed < self.heartbeat_timeout:
                        state.remaining_seconds = max(0.0, state.remaining_seconds - elapsed)
                    # Else silence exceeded timeout: downtime does not consume exam time.

                state.status = "IN_PROGRESS"
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_ts
                state.dirty = True
                state.version += 1

                if state.remaining_seconds <= 0:
                    state.remaining_seconds = 0.0
                    auto_submit = True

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

        return {
            "status": status_out,
            "remaining_seconds": rem_out,
            "auto_submitted": False,
            "flushed": False,
        }

    def pause_attempt(self, attempt_id: int, db: Session | None = None) -> None:
        """Pause an attempt in memory (e.g. student logout) and optionally flush immediately to DB."""
        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is not None and state.status == "IN_PROGRESS":
                state.status = "PAUSED"
                state.dirty = True
                state.version += 1
        if db is not None:
            self.flush_attempt(attempt_id, db)

    def tutor_pause_attempt(self, attempt_id: int, db: Session) -> int:
        """Tutor-initiated pause: freezes clock even if heartbeats continue."""
        now = self.now_mono()
        attempt = db.get(ExamAttempt, attempt_id)
        if attempt is None or attempt.status in FINAL_STATUSES:
            return 0 if attempt is None else max(0, int(attempt.remaining_seconds))

        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is None:
                rem_val = float(attempt.remaining_seconds)
                state = AttemptRuntimeState(
                    attempt_id=attempt_id,
                    remaining_seconds=rem_val,
                    status="PAUSED",
                    last_heartbeat_mono=now,
                    last_heartbeat_at=attempt.last_heartbeat_at or utc_now(),
                    last_flush_mono=now,
                    dirty=False,
                    manual_paused=True,
                    version=1,
                )
                self._attempts[attempt_id] = state
            else:
                if state.status == "IN_PROGRESS" and not state.manual_paused and state.last_heartbeat_mono is not None:
                    elapsed = max(0.0, now - state.last_heartbeat_mono)
                    if elapsed < self.heartbeat_timeout:
                        state.remaining_seconds = max(0.0, state.remaining_seconds - elapsed)
                state.status = "PAUSED"
                state.manual_paused = True
                state.last_heartbeat_mono = now
                state.dirty = False
                state.version += 1
            rem_int = max(0, int(round(state.remaining_seconds)))

        attempt.remaining_seconds = rem_int
        attempt.status = "PAUSED"
        commit_with_retry(db)
        return rem_int

    def tutor_resume_attempt(self, attempt_id: int, db: Session) -> int:
        """Tutor-initiated resume: clears manual pause and restarts the clock."""
        now = self.now_mono()
        attempt = db.get(ExamAttempt, attempt_id)
        if attempt is None or attempt.status in FINAL_STATUSES:
            return 0 if attempt is None else max(0, int(attempt.remaining_seconds))

        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is None:
                rem_val = float(attempt.remaining_seconds)
                state = AttemptRuntimeState(
                    attempt_id=attempt_id,
                    remaining_seconds=rem_val,
                    status="IN_PROGRESS",
                    last_heartbeat_mono=now,
                    last_heartbeat_at=utc_now(),
                    last_flush_mono=now,
                    dirty=False,
                    manual_paused=False,
                    version=1,
                )
                self._attempts[attempt_id] = state
            else:
                state.status = "IN_PROGRESS"
                state.manual_paused = False
                state.last_heartbeat_mono = now
                state.last_heartbeat_at = utc_now()
                state.dirty = False
                state.version += 1
            rem_int = max(0, int(round(state.remaining_seconds)))

        attempt.remaining_seconds = rem_int
        attempt.status = "IN_PROGRESS"
        commit_with_retry(db)
        return rem_int

    def extend_attempt_time(self, attempt_id: int, minutes: int, db: Session) -> int:
        """Add extra minutes to an active or paused attempt in both memory and DB."""
        add_seconds = int(minutes) * 60
        attempt = db.get(ExamAttempt, attempt_id)
        if attempt is None or attempt.status in FINAL_STATUSES:
            return 0 if attempt is None else max(0, int(attempt.remaining_seconds))

        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is not None:
                state.remaining_seconds = max(0.0, state.remaining_seconds + add_seconds)
                state.version += 1
                state.dirty = False
                new_rem = max(0, int(round(state.remaining_seconds)))
            else:
                new_rem = max(0, int(attempt.remaining_seconds) + add_seconds)

        attempt.remaining_seconds = new_rem
        commit_with_retry(db)
        return new_rem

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
            snap_version = state.version

        attempt = db.get(ExamAttempt, attempt_id)
        if attempt is None or attempt.status in FINAL_STATUSES:
            self.clear_attempt(attempt_id)
            return False

        attempt.remaining_seconds = rem
        attempt.status = status_val
        attempt.last_heartbeat_at = hb_at
        commit_with_retry(db)

        with self._lock:
            state = self._attempts.get(attempt_id)
            if state is not None:
                state.last_flush_mono = now
                if state.version == snap_version:
                    state.dirty = False
        return True

    def clear_attempt(self, attempt_id: int) -> None:
        """Remove an attempt from in-memory tracking (e.g. after submission)."""
        with self._lock:
            self._attempts.pop(attempt_id, None)

    def flush_all(self, session_factory: sessionmaker[Session]) -> int:
        """Batch-flush all dirty in-memory attempt states in one DB transaction."""
        now = self.now_mono()
        with self._lock:
            snapshots = [
                (
                    st.attempt_id,
                    max(0, int(round(st.remaining_seconds))),
                    st.status,
                    st.last_heartbeat_at,
                    st.version,
                )
                for st in self._attempts.values()
                if st.dirty
            ]
        if not snapshots:
            return 0

        attempt_ids = [s[0] for s in snapshots]
        flushed_versions: dict[int, int] = {}
        stale_ids: list[int] = []

        with session_factory() as db:
            rows = list(
                db.execute(
                    select(ExamAttempt).where(ExamAttempt.id.in_(attempt_ids))
                ).scalars().all()
            )
            by_id = {row.id: row for row in rows}
            for aid, rem, status_val, hb_at, snap_ver in snapshots:
                attempt = by_id.get(aid)
                if attempt is None or attempt.status in FINAL_STATUSES:
                    stale_ids.append(aid)
                    continue
                attempt.remaining_seconds = rem
                attempt.status = status_val
                attempt.last_heartbeat_at = hb_at
                flushed_versions[aid] = snap_ver
            commit_with_retry(db)

        with self._lock:
            for aid in stale_ids:
                self._attempts.pop(aid, None)
            for aid, snap_ver in flushed_versions.items():
                st = self._attempts.get(aid)
                if st is not None:
                    st.last_flush_mono = now
                    if st.version == snap_ver:
                        st.dirty = False

        return len(flushed_versions)
