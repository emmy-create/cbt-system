"""Load test: simulate 500 concurrent students logging in, answering, and heartbeating.

Usage:
    .venv\\Scripts\\python.exe tools\\load_test.py
    .venv\\Scripts\\python.exe tools\\load_test.py --students 500 --duration 60 --answers 10
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
import os
from pathlib import Path
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any

import httpx
from sqlalchemy import select, func

# Ensure repository root is importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.app.config import Settings
from server.app.db import create_db_engine, init_db
from server.app.models import (
    AcademicSession,
    Answer,
    Course,
    Enrollment,
    Exam,
    InstitutionSettings,
    Question,
    Semester,
    Student,
    TutorSemester,
    User,
)
from server.app.security import hash_password


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_load_db(db_path: Path, logs_dir: Path, num_students: int, num_questions: int) -> dict[str, Any]:
    cfg = Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=ROOT,
        data_dir=db_path.parent,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{db_path}",
        web_dir=ROOT / "web",
    )
    engine = create_db_engine(cfg)
    init_db(engine)

    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    with factory() as db:
        db.add(
            InstitutionSettings(
                name="LOAD TEST CBT",
                primary_colour="#1e3a8a",
                accent_colour="#2563eb",
                setup_complete=True,
                release_secret="load-test-secret",
            )
        )
        tutor = User(
            role="TUTOR",
            email="load.tutor@example.test",
            full_name="Load Test Tutor",
            department="CS",
            password_hash=hash_password("LoadTutor123!"),
            status="ACTIVE",
        )
        db.add(tutor)
        db.flush()

        sess = AcademicSession(name="2025/2026")
        db.add(sess)
        db.flush()
        sem = Semester(session_id=sess.id, name="First")
        db.add(sem)
        db.flush()
        db.add(TutorSemester(tutor_id=tutor.id, semester_id=sem.id))

        course = Course(
            semester_id=sem.id,
            tutor_id=tutor.id,
            code="LOAD101",
            title="Load Test Course",
            department="CS",
            registration_open=False,
        )
        db.add(course)
        db.flush()

        exam = Exam(
            course_id=course.id,
            title="500-Student Load Exam",
            type="Final",
            duration_minutes=60,
            total_marks=float(num_questions),
            pass_mark=float(max(1, num_questions // 2)),
            shuffle_questions=True,
            shuffle_options=True,
            allow_review=False,
            status="ACTIVE",
        )
        db.add(exam)
        db.flush()

        for i in range(num_questions):
            db.add(
                Question(
                    exam_id=exam.id,
                    type="MULTIPLE_CHOICE",
                    text=f"Load question {i + 1}: pick an option.",
                    option_a="Alpha",
                    option_b="Beta",
                    option_c="Gamma",
                    option_d="Delta",
                    correct_option="B",
                    marks=1.0,
                )
            )

        students = []
        for i in range(1, num_students + 1):
            students.append(
                Student(
                    matric_number=f"00/LOAD00/{i:03d}",
                    surname=f"Load{i:03d}",
                    other_names="Student",
                    department="CS",
                    level=200,
                )
            )
        db.add_all(students)
        db.flush()

        db.add_all([Enrollment(student_id=s.id, course_id=course.id) for s in students])
        db.commit()
        matrics = [s.matric_number for s in students]
        exam_id = exam.id

    engine.dispose()
    return {"exam_id": exam_id, "matrics": matrics}


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


class Metrics:
    def __init__(self) -> None:
        self.latencies: dict[str, list[float]] = defaultdict(list)
        self.errors: Counter[str] = Counter()
        self.answers_sent = 0
        self.answers_confirmed = 0
        self.heartbeats_sent = 0
        self.heartbeats_ok = 0
        self.logins_ok = 0
        self.starts_ok = 0
        self.expected_answers: dict[tuple[int, int], str] = {}

    def record(self, endpoint: str, elapsed_ms: float) -> None:
        self.latencies[endpoint].append(elapsed_ms)

    def error(self, label: str) -> None:
        self.errors[label] += 1


async def _run_student(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    metrics: Metrics,
    matric: str,
    exam_id: int,
    duration_seconds: float,
    answers_per_student: int,
    idx: int,
) -> None:
    rng = random.Random(1000 + idx)
    # Slight jitter so 500 logins burst realistically without a single TCP spike.
    await asyncio.sleep(rng.uniform(0.0, 2.0))

    async def req(label: str, method: str, url: str, **kwargs):
        async with sem:
            t0 = time.perf_counter()
            try:
                resp = await client.request(method, url, **kwargs)
                metrics.record(label, (time.perf_counter() - t0) * 1000.0)
                return resp
            except Exception as exc:
                metrics.record(label, (time.perf_counter() - t0) * 1000.0)
                metrics.error(f"{label}:{type(exc).__name__}")
                return None

    r_login = await req(
        "login",
        "POST",
        "/api/auth/student-login",
        json={"matric_number": matric, "computer_name": f"LOAD-PC-{idx:03d}"},
    )
    if r_login is None or r_login.status_code != 200:
        if r_login is not None:
            metrics.error(f"login:HTTP_{r_login.status_code}")
        return
    token = r_login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    metrics.logins_ok += 1

    r_start = await req(
        "start",
        "POST",
        f"/api/student/exams/{exam_id}/start",
        json={"computer_name": f"LOAD-PC-{idx:03d}"},
        headers=headers,
    )
    if r_start is None or r_start.status_code != 200:
        if r_start is not None:
            metrics.error(f"start:HTTP_{r_start.status_code}")
        return
    start_body = r_start.json()
    attempt_id = int(start_body["attempt_id"])
    questions = start_body["questions"]
    metrics.starts_ok += 1

    q_picks = questions[: min(answers_per_student, len(questions))]
    end_time = time.monotonic() + duration_seconds
    next_hb = time.monotonic() + rng.uniform(0.5, 5.0)
    ans_idx = 0

    while time.monotonic() < end_time or ans_idx < len(q_picks):
        now = time.monotonic()

        if now >= next_hb:
            metrics.heartbeats_sent += 1
            r_hb = await req(
                "heartbeat",
                "POST",
                f"/api/student/attempts/{attempt_id}/heartbeat",
                headers=headers,
            )
            if r_hb is not None and r_hb.status_code == 200:
                metrics.heartbeats_ok += 1
            elif r_hb is not None:
                metrics.error(f"heartbeat:HTTP_{r_hb.status_code}")
            next_hb = now + 5.0

        if ans_idx < len(q_picks):
            q = q_picks[ans_idx]
            chosen = q["options"][rng.randrange(len(q["options"]))]["key"]
            ans_idx += 1
            metrics.answers_sent += 1
            r_ans = await req(
                "answer",
                "PUT",
                f"/api/student/attempts/{attempt_id}/answers",
                json={"question_id": q["id"], "selected_option": chosen},
                headers=headers,
            )
            if r_ans is not None and r_ans.status_code == 200 and r_ans.json().get("saved") is True:
                metrics.answers_confirmed += 1
                metrics.expected_answers[(attempt_id, int(q["id"]))] = chosen
            elif r_ans is not None:
                metrics.error(f"answer:HTTP_{r_ans.status_code}")

        sleep_for = 0.25 if ans_idx < len(q_picks) else max(0.1, min(1.0, next_hb - time.monotonic()))
        await asyncio.sleep(sleep_for)


async def _wait_for_server(base_url: str, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    async with httpx.AsyncClient(base_url=base_url, timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                r = await client.get("/health")
                if r.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.25)
    raise RuntimeError("Server did not start in time.")


def _verify_db_answers(db_path: Path, expected: dict[tuple[int, int], str]) -> tuple[int, int]:
    cfg = Settings(
        host="127.0.0.1",
        port=8000,
        dev=True,
        base_dir=ROOT,
        data_dir=db_path.parent,
        logs_dir=db_path.parent,
        database_url=f"sqlite:///{db_path}",
        web_dir=ROOT / "web",
    )
    engine = create_db_engine(cfg)
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    with factory() as db:
        rows = db.execute(select(Answer.attempt_id, Answer.question_id, Answer.selected_option)).all()
        db_map = {(int(aid), int(qid)): str(opt).strip().upper() for aid, qid, opt in rows}
        total_rows = int(db.execute(select(func.count(Answer.question_id))).scalar_one())
    engine.dispose()

    mismatches = 0
    for key, val in expected.items():
        if db_map.get(key) != val.strip().upper():
            mismatches += 1
    return total_rows, mismatches


async def run_load_test(args: argparse.Namespace) -> int:
    tmp_dir = Path(tempfile.mkdtemp(prefix="cbt_load_"))
    db_path = tmp_dir / "load.db"
    logs_dir = tmp_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    stdout_log = tmp_dir / "uvicorn_out.log"

    print(f"[load_test] Seeding {args.students} fake students and {args.questions} questions...")
    seeded = _seed_load_db(db_path, logs_dir, args.students, args.questions)
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["CBT_DEV"] = "1"
    env["CBT_DATA_DIR"] = str(tmp_dir)
    env["CBT_LOGS_DIR"] = str(logs_dir)
    env["CBT_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["CBT_HOST"] = "127.0.0.1"
    env["CBT_PORT"] = str(port)

    proc = None
    metrics = Metrics()
    started_at = time.perf_counter()

    try:
        with stdout_log.open("w", encoding="utf-8") as out_f:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "server.app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=str(ROOT),
                env=env,
                stdout=out_f,
                stderr=subprocess.STDOUT,
            )
            await _wait_for_server(base_url)
            print(
                f"[load_test] Server up at {base_url}. Simulating {args.students} students "
                f"for ~{args.duration}s ({args.answers} answers/student, heartbeat every 5s)..."
            )

            limits = httpx.Limits(max_connections=100, max_keepalive_connections=60)
            sem = asyncio.Semaphore(args.concurrency)
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0, limits=limits) as client:
                tasks = [
                    _run_student(
                        client,
                        sem,
                        metrics,
                        matric,
                        seeded["exam_id"],
                        args.duration,
                        args.answers,
                        i + 1,
                    )
                    for i, matric in enumerate(seeded["matrics"])
                ]
                await asyncio.gather(*tasks)

            # Give the server a brief moment before graceful shutdown flushes heartbeats.
            await asyncio.sleep(1.0)
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    total_elapsed = time.perf_counter() - started_at
    db_rows, db_mismatches = _verify_db_answers(db_path, metrics.expected_answers)

    server_output = stdout_log.read_text(encoding="utf-8", errors="replace") if stdout_log.exists() else ""
    app_log_file = logs_dir / "server.log"
    app_log = app_log_file.read_text(encoding="utf-8", errors="replace") if app_log_file.exists() else ""
    asgi_crashes = (
        server_output.count("Exception in ASGI application")
        + app_log.count("Exception in ASGI application")
    )

    lost_answers = (metrics.answers_sent - metrics.answers_confirmed) + db_mismatches

    print("\n=== LOAD TEST SUMMARY ===")
    print(f"Elapsed time:          {total_elapsed:.1f}s")
    print(f"Students simulated:    {args.students}")
    print(f"Logins OK:             {metrics.logins_ok} / {args.students}")
    print(f"Exams started OK:      {metrics.starts_ok} / {args.students}")
    print(f"Heartbeats OK / sent:  {metrics.heartbeats_ok} / {metrics.heartbeats_sent}")
    print(f"Answers sent:          {metrics.answers_sent}")
    print(f"Answers confirmed:     {metrics.answers_confirmed}")
    print(f"Answers stored in DB:  {db_rows}")
    print(f"Lost / mismatched:     {lost_answers} (DB mismatches: {db_mismatches})")
    print(f"ASGI crashes found:    {asgi_crashes}")
    print(f"Total errors:          {sum(metrics.errors.values())}")
    if metrics.errors:
        for k, v in metrics.errors.most_common():
            print(f"  - {k}: {v}")

    print("\n--- Response times (ms) ---")
    for ep in ("login", "start", "answer", "heartbeat"):
        vals = metrics.latencies.get(ep, [])
        if not vals:
            continue
        avg = sum(vals) / len(vals)
        print(
            f"{ep:<10} count={len(vals):<6} min={min(vals):6.1f}  "
            f"avg={avg:6.1f}  p95={_percentile(vals, 95):6.1f}  max={max(vals):6.1f}"
        )

    shutil.rmtree(tmp_dir, ignore_errors=True)
    return 0 if (lost_answers == 0 and asgi_crashes == 0 and sum(metrics.errors.values()) == 0) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate concurrent CBT students.")
    parser.add_argument("--students", type=int, default=500, help="Number of simulated students")
    parser.add_argument("--duration", type=float, default=25.0, help="Seconds each student stays active")
    parser.add_argument("--answers", type=int, default=8, help="Answers saved per student")
    parser.add_argument("--questions", type=int, default=20, help="Questions in the exam pool")
    parser.add_argument("--concurrency", type=int, default=64, help="Max in-flight HTTP requests")
    args = parser.parse_args()
    return asyncio.run(run_load_test(args))


if __name__ == "__main__":
    raise SystemExit(main())
