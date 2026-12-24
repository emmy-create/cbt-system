"""Phase 2B verification tests: admin web pages, placeholders, tokens, and seeded API integration."""

from pathlib import Path
import re

from fastapi.testclient import TestClient

from server.app.config import Settings
from server.app.main import create_app
from server.app.seed import DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD, seed_database


ROOT_DIR = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT_DIR / "web"

HTML_PAGES = [
    "/",
    "/auth/login.html",
    "/auth/setup.html",
    "/admin/dashboard.html",
    "/admin/sessions.html",
    "/admin/tutors.html",
    "/admin/matric.html",
    "/admin/audit.html",
    "/admin/backups.html",
    "/admin/settings.html",
]

CSS_FILES = [
    "/assets/css/theme.css",
    "/assets/css/app.css",
]

JS_FILES = [
    "/assets/js/api.js",
    "/assets/js/auth.js",
    "/assets/js/branding.js",
    "/assets/js/ui.js",
    "/assets/js/shell.js",
    "/assets/js/login.js",
    "/assets/js/setup.js",
    "/assets/js/admin-dashboard.js",
    "/assets/js/admin-sessions.js",
    "/assets/js/admin-tutors.js",
    "/assets/js/admin-matric.js",
    "/assets/js/admin-audit.js",
    "/assets/js/admin-backups.js",
    "/assets/js/admin-settings.js",
]


def _make_seeded_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "phase2b.sqlite3"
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


def test_all_admin_pages_and_assets_served(tmp_path: Path) -> None:
    client = _make_seeded_client(tmp_path)
    for path in HTML_PAGES:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed with {resp.status_code}"
        assert "text/html" in resp.headers.get("content-type", "")
        assert "/assets/css/theme.css" in resp.text

    for path in CSS_FILES:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed with {resp.status_code}"

    for path in JS_FILES:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed with {resp.status_code}"


def test_placeholders_and_no_strict_client_format_validation() -> None:
    login_html = (WEB_DIR / "auth" / "login.html").read_text(encoding="utf-8")
    assert 'placeholder="00/ABC00/000"' in login_html
    assert 'placeholder="example@nh.com"' in login_html
    assert 'type="email"' not in login_html
    assert "pattern=" not in login_html

    setup_html = (WEB_DIR / "auth" / "setup.html").read_text(encoding="utf-8")
    assert 'placeholder="example@nh.com"' in setup_html
    assert 'placeholder="Minimum 9 characters"' in setup_html
    assert 'type="email"' not in setup_html

    tutors_js = (WEB_DIR / "assets" / "js" / "admin-tutors.js").read_text(encoding="utf-8")
    assert 'placeholder="example@nh.com"' in tutors_js
    assert 'placeholder="e.g. Computer Science"' in tutors_js
    assert 'placeholder="e.g. 000-0000-0000"' in tutors_js
    assert 'placeholder="Minimum 9 characters"' in tutors_js
    assert 'type="email"' not in tutors_js
    assert "pattern=" not in tutors_js

    sessions_html = (WEB_DIR / "admin" / "sessions.html").read_text(encoding="utf-8")
    assert 'placeholder="e.g. 2025/2026"' in sessions_html

    matric_js = (WEB_DIR / "assets" / "js" / "admin-matric.js").read_text(encoding="utf-8")
    assert 'placeholder="00/ABC00/000"' in matric_js
    assert 'placeholder="e.g. Computer Science"' in matric_js
    assert "pattern=" not in matric_js


def test_no_browser_dialogs_and_colours_only_in_theme_css() -> None:
    dialog_re = re.compile(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(")
    for js_path in (WEB_DIR / "assets" / "js").glob("*.js"):
        source = js_path.read_text(encoding="utf-8")
        # Strip line comments before checking so explanatory comments don't trigger.
        code_only = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("//"))
        assert not dialog_re.search(code_only), f"Forbidden browser dialog found in {js_path.name}"

    app_css = (WEB_DIR / "assets" / "css" / "app.css").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", app_css), "Hardcoded hex colour found in app.css"
    assert "rgb(" not in app_css and "rgba(" not in app_css, "Hardcoded rgb/rgba colour found in app.css"


def test_seeded_admin_can_call_all_phase2b_endpoints(tmp_path: Path) -> None:
    with _make_seeded_client(tmp_path) as client:
        assert client.get("/api/branding").status_code == 200
        assert client.get("/api/setup/status").json() == {"setup_complete": True}

        login = client.post(
            "/api/auth/staff-login",
            json={"email": DEV_ADMIN_EMAIL, "password": DEV_ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        assert client.get("/api/auth/me", headers=headers).status_code == 200
        dash = client.get("/api/admin/dashboard", headers=headers)
        assert dash.status_code == 200
        assert dash.json()["tutors"]["total"] == 10
        assert dash.json()["courses"] == 6

        sessions = client.get("/api/admin/sessions", headers=headers)
        assert sessions.status_code == 200
        items = sessions.json()["items"]
        assert len(items) == 1
        assert len(items[0]["semesters"]) == 2
        first_sem_id = items[0]["semesters"][0]["id"]
        assert client.get(f"/api/admin/semesters/{first_sem_id}/tutors", headers=headers).status_code == 200

        assert client.get("/api/admin/tutors", headers=headers).status_code == 200
        assert client.get("/api/admin/transfers", headers=headers).status_code == 200
        assert client.get("/api/admin/students", headers=headers).status_code == 200
        assert client.get("/api/admin/audit", headers=headers).status_code == 200
