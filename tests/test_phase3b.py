"""Phase 3B verification tests: tutor web pages and JS modules served cleanly."""

from pathlib import Path
import re

from fastapi.testclient import TestClient

from server.app.config import Settings
from server.app.main import create_app
from server.app.seed import seed_database


ROOT_DIR = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT_DIR / "web"

TUTOR_HTML_PAGES = [
    "/tutor/dashboard.html",
    "/tutor/exams.html",
    "/tutor/questions.html",
    "/tutor/students.html",
    "/tutor/results.html",
    "/tutor/profile.html",
    "/tutor/password.html",
]

TUTOR_JS_FILES = [
    "/assets/js/tutor-shell.js",
    "/assets/js/tutor-dashboard.js",
    "/assets/js/tutor-exams.js",
    "/assets/js/tutor-questions.js",
    "/assets/js/tutor-students.js",
    "/assets/js/tutor-results.js",
    "/assets/js/tutor-profile.js",
    "/assets/js/tutor-password.js",
]


def _make_seeded_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "phase3b.sqlite3"
    settings = Settings(
        host="0.0.0.0",
        port=8000,
        dev=True,
        base_dir=ROOT_DIR,
        data_dir=tmp_path,
        logs_dir=tmp_path,
        web_dir=WEB_DIR,
        database_url=f"sqlite:///{db_file.as_posix()}",
    )
    app = create_app(settings)
    seed_database(settings=settings, target_engine=app.state.db_engine)
    return TestClient(app)


def test_all_tutor_pages_and_js_served(tmp_path: Path) -> None:
    client = _make_seeded_client(tmp_path)
    for path in TUTOR_HTML_PAGES:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed with {resp.status_code}"
        assert "text/html" in resp.headers.get("content-type", "")
        assert "/assets/css/theme.css" in resp.text
        assert "/assets/css/app.css" in resp.text

    for path in TUTOR_JS_FILES:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed with {resp.status_code}"


def test_tutor_placeholders_and_no_browser_dialogs() -> None:
    profile_html = (WEB_DIR / "tutor" / "profile.html").read_text(encoding="utf-8")
    assert 'placeholder="example@nh.com"' in profile_html
    assert 'placeholder="e.g. Computer Science"' in profile_html
    assert 'placeholder="e.g. 000-0000-0000"' in profile_html

    students_js = (WEB_DIR / "assets" / "js" / "tutor-students.js").read_text(encoding="utf-8")
    assert 'placeholder="00/ABC00/000"' in students_js
    assert 'placeholder="e.g. Computer Science"' in students_js
    assert "pattern=" not in students_js

    dialog_re = re.compile(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(")
    for path in (WEB_DIR / "assets" / "js").glob("tutor-*.js"):
        source = path.read_text(encoding="utf-8")
        code_only = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("//"))
        assert not dialog_re.search(code_only), f"Forbidden browser dialog found in {path.name}"


def test_login_redirects_tutor_to_dashboard() -> None:
    login_js = (WEB_DIR / "assets" / "js" / "login.js").read_text(encoding="utf-8")
    assert "/tutor/dashboard.html" in login_js
