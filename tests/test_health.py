"""Phase 0 verification tests: health endpoint, home page, docs toggle, DB WAL, and fake data."""

import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
from sqlalchemy import text

from server.app.config import Settings, get_settings
from server.app.db import create_db_engine
from server.app.main import app, create_app


ROOT_DIR = Path(__file__).resolve().parents[1]
FAKE_DATA_PATH = ROOT_DIR / "tools" / "fake_data.json"


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "app": "cbt", "version": "0.0.1"}


def test_home_page_loads() -> None:
    client = TestClient(app)
    redirect_resp = client.get("/", follow_redirects=False)
    assert redirect_resp.status_code in (302, 307)
    assert redirect_resp.headers.get("location") == "/auth/login.html"

    response = client.get("/")
    assert response.status_code == 200
    assert "Login" in response.text
    assert "/assets/css/theme.css" in response.text

    css_resp = client.get("/assets/css/theme.css")
    assert css_resp.status_code == 200
    assert ".card" in css_resp.text


def test_docs_disabled_by_default_and_enabled_in_dev() -> None:
    prod_settings = Settings(
        host="0.0.0.0",
        port=8000,
        dev=False,
        base_dir=ROOT_DIR,
        data_dir=ROOT_DIR / "data",
        logs_dir=ROOT_DIR / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=get_settings().database_url,
    )
    prod_client = TestClient(create_app(prod_settings))
    assert prod_client.get("/docs").status_code == 404

    dev_settings = Settings(
        host="0.0.0.0",
        port=8000,
        dev=True,
        base_dir=ROOT_DIR,
        data_dir=ROOT_DIR / "data",
        logs_dir=ROOT_DIR / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=get_settings().database_url,
    )
    dev_client = TestClient(create_app(dev_settings))
    assert dev_client.get("/docs").status_code == 200


def test_sqlite_wal_mode(tmp_path: Path) -> None:
    db_file = tmp_path / "test_wal.sqlite3"
    settings = Settings(
        host="0.0.0.0",
        port=8000,
        dev=False,
        base_dir=ROOT_DIR,
        data_dir=tmp_path,
        logs_dir=tmp_path,
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
    )
    test_engine = create_db_engine(settings)
    try:
        with test_engine.connect() as conn:
            mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
            assert str(mode).lower() == "wal"
    finally:
        test_engine.dispose()


def test_fake_data_counts_and_format() -> None:
    assert FAKE_DATA_PATH.exists(), "Run tools/make_fake_data.py before running tests"
    data = json.loads(FAKE_DATA_PATH.read_text(encoding="utf-8"))

    tutors = data["tutors"]
    courses = data["courses"]
    students = data["students"]
    questions = data["questions"]

    assert len(tutors) == 8
    assert len(courses) == 5
    assert len(students) == 200
    assert len(questions) == 60

    matric_pattern = re.compile(r"^25/[A-Z]{3}\d{2}/\d{3}$")
    matrics = [s["matric_number"] for s in students]
    assert len(set(matrics)) == 200
    assert all(matric_pattern.match(m) for m in matrics)

    q_types = {q["type"] for q in questions}
    assert q_types == {"MULTIPLE_CHOICE", "TRUE_FALSE"}
