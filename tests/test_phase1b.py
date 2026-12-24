"""Phase 1B tests: setup wizard, branding, staff auth, lockout, roles, audit, logging, and dev guards."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.config import Settings, get_jwt_secret, get_settings
from server.app.logging_setup import BACKUP_COUNT, MAX_LOG_BYTES
from server.app.main import create_app
from server.app.models import AuditLog, User
from server.app.routes_auth import INVALID_CREDENTIALS_MSG, LoginRateLimiter
from server.app.security import decode_access_token, hash_password
from server.app.seed import DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD, SeedError, main as seed_main, seed_database


ROOT_DIR = Path(__file__).resolve().parents[1]
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16"/></svg>'


def _make_settings(tmp_path: Path, *, dev: bool = False, jwt_secret: str | None = None) -> Settings:
    db_file = tmp_path / "phase1b_test.sqlite3"
    return Settings(
        host="127.0.0.1",
        port=8000,
        dev=dev,
        base_dir=ROOT_DIR,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        web_dir=ROOT_DIR / "web",
        database_url=f"sqlite:///{db_file.as_posix()}",
        jwt_secret=jwt_secret,
    )


def _complete_setup(
    client: TestClient,
    *,
    institution_name: str = "Demo Academy",
    primary_colour: str = "#1d4ed8",
    accent_colour: str = "#ffffff",
    admin_full_name: str = "Admin Tester",
    admin_email: str = "admin@demo.test",
    admin_password: str = "AdminPass123",
    logo: tuple[str, bytes, str] | None = None,
):
    data = {
        "institution_name": institution_name,
        "primary_colour": primary_colour,
        "accent_colour": accent_colour,
        "admin_full_name": admin_full_name,
        "admin_email": admin_email,
        "admin_password": admin_password,
    }
    files = {"logo": logo} if logo is not None else None
    return client.post("/api/setup", data=data, files=files)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str):
    return client.post("/api/auth/staff-login", json={"email": email, "password": password})


def _seed_tutor(
    app,
    *,
    email: str = "tutor@demo.test",
    password: str = "TutorPass123",
    full_name: str = "Tutor Tester",
    status: str = "ACTIVE",
    password_prompt_pending: bool = False,
) -> int:
    with app.state.session_factory() as db:
        tutor = User(
            role="TUTOR",
            email=email,
            full_name=full_name,
            department="Computer Science",
            phone="555-0199",
            password_hash=hash_password(password),
            password_prompt_pending=password_prompt_pending,
            status=status,
        )
        db.add(tutor)
        db.commit()
        db.refresh(tutor)
        return tutor.id


def test_branding_defaults_setup_once_then_409_and_admin_update(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_make_settings(tmp_path))

    with TestClient(app) as client:
        branding = client.get("/api/branding")
        assert branding.status_code == 200
        assert branding.json() == {
            "institution_name": "NEW HORIZONS",
            "logo_url": None,
            "primary_colour": "#1d4ed8",
            "accent_colour": "#ffffff",
            "setup_complete": False,
            "registration_enabled": True,
            "period_type": "SEMESTER",
            "period_label": "Semester",
        }

        status_resp = client.get("/api/setup/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {"setup_complete": False}

        # 9-character password policy enforced on setup
        short_pw = _complete_setup(client, admin_password="short123")
        assert short_pw.status_code == 400
        assert "9" in short_pw.json()["detail"]

        # Complete setup with valid PNG logo
        created = _complete_setup(
            client,
            institution_name="Northbridge College",
            primary_colour="#0f294a",
            accent_colour="#f8fafc",
            logo=("logo.png", PNG_BYTES, "image/png"),
        )
        assert created.status_code == 201
        assert created.json()["branding"]["setup_complete"] is True
        assert created.json()["branding"]["logo_url"] == "/branding/logo"

        # Second setup attempt must return 409
        second = _complete_setup(client, admin_email="other@demo.test")
        assert second.status_code == 409

        # Logo is served from data/branding/
        logo_resp = client.get("/branding/logo")
        assert logo_resp.status_code == 200
        assert logo_resp.content == PNG_BYTES

        # Admin can update branding later
        login_resp = _login(client, "admin@demo.test", "AdminPass123")
        assert login_resp.status_code == 200
        token = login_resp.json()["access_token"]

        upd = client.post(
            "/api/admin/branding",
            headers=_auth_header(token),
            data={
                "institution_name": "Northbridge University",
                "primary_colour": "#1e40af",
                "accent_colour": "#ffffff",
            },
            files={"logo": ("crest.svg", SVG_BYTES, "image/svg+xml")},
        )
        assert upd.status_code == 200
        assert upd.json()["institution_name"] == "Northbridge University"
        assert upd.json()["primary_colour"] == "#1e40af"
        assert upd.json()["logo_url"] == "/branding/logo"

        updated_logo = client.get("/branding/logo")
        assert updated_logo.status_code == 200
        assert updated_logo.content == SVG_BYTES
        assert "image/svg+xml" in updated_logo.headers["content-type"]


def test_logo_type_and_size_checks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_make_settings(tmp_path))

    with TestClient(app) as client:
        # Spoofed extension (.png containing text/EXE bytes) must fail
        fake_png = _complete_setup(
            client,
            logo=("fake.png", b"MZ-not-a-real-png-image", "image/png"),
        )
        assert fake_png.status_code == 400

        # Script inside SVG must fail
        xss_svg = _complete_setup(
            client,
            logo=("bad.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/svg+xml"),
        )
        assert xss_svg.status_code == 400

        # Oversized file (> 1 MB) must fail
        oversized = _complete_setup(
            client,
            logo=("big.jpg", JPG_BYTES + (b"\x00" * (1024 * 1024)), "image/jpeg"),
        )
        assert oversized.status_code == 400

        # Valid JPG succeeds
        ok = _complete_setup(client, logo=("photo.jpg", JPG_BYTES, "image/jpeg"))
        assert ok.status_code == 201
        assert client.get("/branding/logo").content == JPG_BYTES


def test_login_generic_errors_lockout_unlock_and_status_blocks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_make_settings(tmp_path))

    with TestClient(app) as client:
        assert _complete_setup(client).status_code == 201
        tutor_id = _seed_tutor(app, email="tutor1@demo.test", password="TutorPass123")
        _seed_tutor(app, email="suspended@demo.test", password="TutorPass123", status="SUSPENDED")
        _seed_tutor(app, email="archived@demo.test", password="TutorPass123", status="ARCHIVED")

        # Unknown email and wrong password return the exact same error message
        unknown = _login(client, "nobody@demo.test", "WrongPass123")
        wrong_pw = _login(client, "tutor1@demo.test", "WrongPass123")
        assert unknown.status_code == 401
        assert wrong_pw.status_code == 401
        assert unknown.json()["detail"] == INVALID_CREDENTIALS_MSG
        assert wrong_pw.json()["detail"] == INVALID_CREDENTIALS_MSG

        # Suspended and archived users cannot log in
        susp_resp = _login(client, "suspended@demo.test", "TutorPass123")
        arch_resp = _login(client, "archived@demo.test", "TutorPass123")
        assert susp_resp.status_code == 403
        assert arch_resp.status_code == 403

        # 5 more failed attempts bring total failures to 6 and lock the account
        for _ in range(5):
            resp = _login(client, "tutor1@demo.test", "StillWrong123")
            assert resp.status_code == 401

        # Even with the correct password, locked account cannot log in
        locked_resp = _login(client, "tutor1@demo.test", "TutorPass123")
        assert locked_resp.status_code == 423

        # Admin unlocks the account
        admin_login = _login(client, "admin@demo.test", "AdminPass123")
        assert admin_login.status_code == 200
        admin_token = admin_login.json()["access_token"]

        unlock_resp = client.post(
            f"/api/admin/users/{tutor_id}/unlock",
            headers=_auth_header(admin_token),
        )
        assert unlock_resp.status_code == 200
        assert unlock_resp.json()["locked"] is False
        assert unlock_resp.json()["failed_attempts"] == 0

        # Tutor can now log in again and failed_attempts resets
        tutor_login = _login(client, "tutor1@demo.test", "TutorPass123")
        assert tutor_login.status_code == 200
        body = tutor_login.json()
        assert body["role"] == "TUTOR"
        assert body["full_name"] == "Tutor Tester"
        assert body["password_prompt_pending"] is False

        # Verify 8-hour token TTL
        claims = decode_access_token(body["access_token"], app.state.jwt_secret)
        assert claims["exp"] - claims["iat"] == 8 * 3600


def test_optional_password_prompt_skip_and_change_password(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_make_settings(tmp_path))

    with TestClient(app) as client:
        assert _complete_setup(client).status_code == 201
        _seed_tutor(
            app,
            email="skip.tutor@demo.test",
            password="InitialPass9",
            password_prompt_pending=True,
        )
        _seed_tutor(
            app,
            email="change.tutor@demo.test",
            password="InitialPass9",
            password_prompt_pending=True,
        )

        # Case 1: skip prompt and keep current password
        login1 = _login(client, "skip.tutor@demo.test", "InitialPass9")
        assert login1.status_code == 200
        assert login1.json()["password_prompt_pending"] is True
        tok1 = login1.json()["access_token"]

        skip_resp = client.post("/api/auth/skip-password-prompt", headers=_auth_header(tok1))
        assert skip_resp.status_code == 200
        assert skip_resp.json()["password_prompt_pending"] is False

        me1 = client.get("/api/auth/me", headers=_auth_header(tok1))
        assert me1.status_code == 200
        assert me1.json()["password_prompt_pending"] is False

        relogin1 = _login(client, "skip.tutor@demo.test", "InitialPass9")
        assert relogin1.status_code == 200
        assert relogin1.json()["password_prompt_pending"] is False

        # Case 2: change password (enforces 9-char rule and clears prompt)
        login2 = _login(client, "change.tutor@demo.test", "InitialPass9")
        assert login2.status_code == 200
        assert login2.json()["password_prompt_pending"] is True
        tok2 = login2.json()["access_token"]

        too_short = client.post(
            "/api/auth/change-password",
            headers=_auth_header(tok2),
            json={"current_password": "InitialPass9", "new_password": "short12"},
        )
        assert too_short.status_code == 400
        assert "9" in too_short.json()["detail"]

        changed = client.post(
            "/api/auth/change-password",
            headers=_auth_header(tok2),
            json={"current_password": "InitialPass9", "new_password": "UpdatedPass123"},
        )
        assert changed.status_code == 200
        assert changed.json()["password_prompt_pending"] is False

        assert _login(client, "change.tutor@demo.test", "InitialPass9").status_code == 401
        relogin2 = _login(client, "change.tutor@demo.test", "UpdatedPass123")
        assert relogin2.status_code == 200
        assert relogin2.json()["password_prompt_pending"] is False


def test_role_guards_and_audit_log_filters_and_paging(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    app = create_app(_make_settings(tmp_path))

    with TestClient(app) as client:
        assert _complete_setup(client).status_code == 201
        tutor_id = _seed_tutor(app, email="tutor.role@demo.test", password="TutorPass123")

        tutor_login = _login(client, "tutor.role@demo.test", "TutorPass123")
        assert tutor_login.status_code == 200
        tutor_token = tutor_login.json()["access_token"]

        # Unauthenticated calls fail with 401
        assert client.get("/api/auth/me").status_code == 401
        assert client.get("/api/admin/audit").status_code == 401

        # Tutor gets 403 on every admin endpoint
        assert client.get("/api/admin/audit", headers=_auth_header(tutor_token)).status_code == 403
        assert (
            client.post(
                f"/api/admin/users/{tutor_id}/unlock",
                headers=_auth_header(tutor_token),
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/admin/branding",
                headers=_auth_header(tutor_token),
                data={"institution_name": "Hijack"},
            ).status_code
            == 403
        )

        # Generate all required audit event types
        _login(client, "tutor.role@demo.test", "WrongPass123")
        for _ in range(5):
            _login(client, "tutor.role@demo.test", "WrongPass123")

        admin_token = _login(client, "admin@demo.test", "AdminPass123").json()["access_token"]
        client.post(f"/api/admin/users/{tutor_id}/unlock", headers=_auth_header(admin_token))
        client.post(
            "/api/auth/change-password",
            headers=_auth_header(admin_token),
            json={"current_password": "AdminPass123", "new_password": "AdminPass456"},
        )
        client.post(
            "/api/admin/branding",
            headers=_auth_header(admin_token),
            data={"institution_name": "Updated Inst"},
        )

        audit_all = client.get("/api/admin/audit?page=1&page_size=50", headers=_auth_header(admin_token))
        assert audit_all.status_code == 200
        actions = {item["action"] for item in audit_all.json()["items"]}
        assert {
            "SETUP_COMPLETED",
            "LOGIN_SUCCESS",
            "LOGIN_FAILURE",
            "ACCOUNT_LOCKED",
            "ACCOUNT_UNLOCKED",
            "PASSWORD_CHANGED",
            "BRANDING_UPDATED",
        }.issubset(actions)

        # Filter by action
        filtered_action = client.get(
            "/api/admin/audit?action=ACCOUNT_LOCKED",
            headers=_auth_header(admin_token),
        )
        assert filtered_action.status_code == 200
        assert filtered_action.json()["total"] == 1
        assert filtered_action.json()["items"][0]["target"] == "tutor.role@demo.test"

        # Filter by user and date range + paging
        filtered_user = client.get(
            f"/api/admin/audit?user=tutor.role@demo.test&date_from=2020-01-01&date_to=2099-12-31&page=1&page_size=3",
            headers=_auth_header(admin_token),
        )
        assert filtered_user.status_code == 200
        page_data = filtered_user.json()
        assert len(page_data["items"]) == 3
        assert page_data["total"] >= 6
        assert page_data["pages"] >= 2

        with app.state.session_factory() as db:
            db_count = len(db.scalars(select(AuditLog)).all())
            assert db_count == audit_all.json()["total"]


def test_login_ip_rate_limit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    app = create_app(_make_settings(tmp_path), rate_limiter=limiter)

    with TestClient(app) as client:
        for _ in range(3):
            resp = _login(client, "missing@demo.test", "SomePass123")
            assert resp.status_code == 401
        limited = _login(client, "missing@demo.test", "SomePass123")
        assert limited.status_code == 429


def test_docs_and_seed_require_strict_cbt_dev_1(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_DEV", raising=False)
    assert get_settings().dev is False
    assert seed_main([]) == 1
    with pytest.raises(SeedError, match="CBT_DEV=1"):
        seed_database()

    # Non-"1" truthy values must NOT activate dev mode or allow seeding
    monkeypatch.setenv("CBT_DEV", "true")
    assert get_settings().dev is False
    assert seed_main([]) == 1

    # Docs off when CBT_DEV is unset
    prod_app = create_app(_make_settings(tmp_path / "prod", dev=get_settings().dev))
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/openapi.json").status_code == 404

    # Docs on and seed allowed when CBT_DEV=1
    monkeypatch.setenv("CBT_DEV", "1")
    dev_cfg = _make_settings(tmp_path / "dev", dev=get_settings().dev)
    assert dev_cfg.dev is True

    dev_app = create_app(dev_cfg)
    with TestClient(dev_app) as dev_client:
        assert dev_client.get("/docs").status_code == 200
        assert dev_client.get("/openapi.json").status_code == 200

    # Seed with CBT_DEV=1 sets setup_complete=True and default NEW HORIZONS branding
    seed_cfg = _make_settings(tmp_path / "seeded", dev=True)
    seed_app = create_app(seed_cfg)
    summary = seed_database(settings=seed_cfg, target_engine=seed_app.state.db_engine)
    assert summary.admins == 1

    with TestClient(seed_app) as seeded_client:
        branding = seeded_client.get("/api/branding")
        assert branding.status_code == 200
        assert branding.json()["institution_name"] == "NEW HORIZONS"
        assert branding.json()["setup_complete"] is True

        admin_login = _login(seeded_client, DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD)
        assert admin_login.status_code == 200
        assert admin_login.json()["role"] == "ADMIN"


def test_jwt_secret_persistence_and_logging_redaction(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)
    cfg = _make_settings(tmp_path)
    secret1 = get_jwt_secret(cfg)
    assert cfg.jwt_secret_path.exists()
    assert get_jwt_secret(cfg) == secret1

    monkeypatch.setenv("CBT_JWT_SECRET", "env-override-secret-value-at-least-32-bytes")
    assert get_jwt_secret(cfg) == "env-override-secret-value-at-least-32-bytes"
    monkeypatch.delenv("CBT_JWT_SECRET", raising=False)

    app = create_app(cfg)
    secret_pw = "SuperSecretPassword99"
    with TestClient(app) as client:
        assert _complete_setup(client, admin_password=secret_pw).status_code == 201
        login_resp = _login(client, "admin@demo.test", secret_pw)
        assert login_resp.status_code == 200
        token = login_resp.json()["access_token"]

        me_resp = client.get("/api/auth/me", headers=_auth_header(token))
        assert me_resp.status_code == 200

        # Even if a caller logs a secret-bearing string, the filter redacts it
        logging.getLogger("cbt.test").info(
            "Diagnostic password=%s token=%s release_code=REL-9999 Authorization: Bearer %s",
            secret_pw,
            token,
            token,
        )

    cbt_logger = logging.getLogger("cbt")
    handlers = [h for h in cbt_logger.handlers if hasattr(h, "maxBytes")]
    assert len(handlers) == 1
    assert handlers[0].maxBytes == MAX_LOG_BYTES
    assert handlers[0].backupCount == BACKUP_COUNT

    log_file = cfg.logs_dir / "server.log"
    assert log_file.exists()
    log_text = log_file.read_text(encoding="utf-8")
    assert secret_pw not in log_text
    assert token not in log_text
    assert "REL-9999" not in log_text
