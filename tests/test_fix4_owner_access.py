"""Targeted tests for Version 1.3 Fix 4: Owner Access, signed branding, and reset files."""

from __future__ import annotations

import base64
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.app.config import Settings
from server.app.licensing import canonical_payload_bytes, verify_licence_bytes, verify_owner_reset_bytes
from server.app.main import create_app
from server.app.models import AuditLog, InstitutionSettings, User
from server.app.security import hash_password

# Minimal valid 1x1 PNG bytes
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _throwaway_keypair() -> tuple[Ed25519PrivateKey, str]:
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return priv, base64.b64encode(pub_raw).decode("ascii")


def _sign_envelope(priv: Ed25519PrivateKey, payload: dict) -> bytes:
    sig = priv.sign(canonical_payload_bytes(payload))
    return json.dumps(
        {"payload": payload, "signature": base64.b64encode(sig).decode("ascii")}
    ).encode("utf-8")


def _make_licence(
    priv: Ed25519PrivateKey,
    machine_id: str,
    *,
    days: int = 365,
    school_name: str | None = None,
    logo_bytes: bytes | None = None,
    logo_mime: str = "image/png",
) -> bytes:
    payload: dict = {
        "customer_name": "Sample Academy",
        "edition": "Standard",
        "machine_id": machine_id,
        "issued_at": date.today().isoformat(),
        "expiry_date": (date.today() + timedelta(days=days)).isoformat(),
        "max_tutors": 10,
        "max_students": 500,
        "features": ["exam_engine"],
    }
    if school_name or logo_bytes is not None:
        branding: dict = {}
        if school_name:
            branding["school_name"] = school_name
        if logo_bytes is not None:
            branding["logo_mime"] = logo_mime
            branding["logo_b64"] = base64.b64encode(logo_bytes).decode("ascii")
        payload["branding"] = branding
    return _sign_envelope(priv, payload)


def _make_reset_file(
    priv: Ed25519PrivateKey,
    machine_id: str,
    *,
    purpose: str = "owner_reset",
    issued_offset_days: int = 0,
    expires_offset_days: int = 7,
    reset_id: str | None = None,
) -> bytes:
    now = datetime.now(timezone.utc)
    payload = {
        "purpose": purpose,
        "machine_id": machine_id,
        "issued_at": (now + timedelta(days=issued_offset_days)).isoformat(),
        "expires_at": (now + timedelta(days=expires_offset_days)).isoformat(),
        "reset_id": reset_id or f"RST-{secrets.token_hex(8).upper()}",
    }
    return _sign_envelope(priv, payload)


def _build_env(tmp_path: Path, *, dev: bool = False):
    priv, pub_b64 = _throwaway_keypair()
    machine_id = "CBT-AAAA-BBBB-CCCC-DDDD"
    cfg = Settings(
        host="127.0.0.1",
        port=8000,
        base_dir=tmp_path,
        web_dir=Path(__file__).resolve().parents[1] / "web",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'cbt.db').as_posix()}",
        dev=dev,
        discovery_enabled=False,
    )
    app = create_app(cfg)
    app.state.machine_id_override = machine_id
    app.state.licence_public_key_b64 = pub_b64
    client = TestClient(app)
    return app, client, cfg, priv, pub_b64, machine_id


def _seed_admin(app, email: str = "admin@cbt.com", password: str = "AdminPass123!") -> None:
    with Session(app.state.db_engine) as db:
        inst = db.scalar(select(InstitutionSettings).limit(1))
        if inst is None:
            inst = InstitutionSettings(
                name="Legacy Locked School",
                setup_complete=True,
                release_secret=secrets.token_hex(32),
            )
            db.add(inst)
        user = User(
            role="ADMIN",
            email=email,
            full_name="Test Admin",
            password_hash=hash_password(password),
            status="ACTIVE",
        )
        db.add(user)
        db.commit()


def _admin_headers(client: TestClient, email: str = "admin@cbt.com", password: str = "AdminPass123!") -> dict[str, str]:
    resp = client.post("/api/auth/staff-login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_signed_branding_in_licence_and_admin_lock(tmp_path: Path) -> None:
    app, client, cfg, priv, pub_b64, machine_id = _build_env(tmp_path)
    _seed_admin(app)
    headers = _admin_headers(client)

    # Unlicensed recovery screen shows machine ID and accepts valid signed licence
    pub = client.get("/api/licence/public-status")
    assert pub.status_code == 200
    assert pub.json()["status"] == "MISSING"
    assert pub.json()["machine_id"] == machine_id

    lic_bytes = _make_licence(priv, machine_id, school_name="Signed Crest Academy", logo_bytes=TINY_PNG)
    up = client.post("/api/licence/upload", files={"file": ("school.lic", lic_bytes, "application/json")})
    assert up.status_code == 200, up.text
    assert up.json()["school_name"] == "Signed Crest Academy"

    # Branding endpoints serve signed school name & logo
    br = client.get("/api/branding")
    assert br.status_code == 200
    assert br.json()["institution_name"] == "Signed Crest Academy"
    assert br.json()["logo_url"] == "/branding/logo"
    assert br.json()["branding_source"] == "licence"

    logo = client.get("/branding/logo")
    assert logo.status_code == 200
    assert logo.headers["content-type"] == "image/png"
    assert logo.content == TINY_PNG

    # Admin API cannot override school name or logo, but can update colours
    deny_name = client.post("/api/admin/branding", headers=headers, data={"institution_name": "Hacked Name"})
    assert deny_name.status_code == 403
    deny_logo = client.post(
        "/api/admin/branding",
        headers=headers,
        files={"logo": ("evil.png", TINY_PNG, "image/png")},
    )
    assert deny_logo.status_code == 403
    ok_col = client.post("/api/admin/branding", headers=headers, data={"primary_colour": "#0f172a"})
    assert ok_col.status_code == 200
    assert ok_col.json()["primary_colour"] == "#0f172a"
    assert ok_col.json()["institution_name"] == "Signed Crest Academy"

    # Replacing an active licence without Owner Access is blocked
    second_lic = _make_licence(priv, machine_id, school_name="Other School")
    deny_replace = client.post(
        "/api/licence/upload",
        headers=headers,
        files={"file": ("other.lic", second_lic, "application/json")},
    )
    assert deny_replace.status_code == 403

    # Oversized (> 500 KB) logo inside licence is rejected
    big_png = TINY_PNG + (b"\x00" * (500 * 1024 + 10))
    bad_lic = _make_licence(priv, machine_id, school_name="Big Logo", logo_bytes=big_png)
    checked = verify_licence_bytes(bad_lic, machine_id=machine_id, public_key_b64=pub_b64)
    assert checked.status == "INVALID"


def test_setup_wizard_cannot_override_branding_and_legacy_licence_locks(tmp_path: Path) -> None:
    app, client, cfg, priv, _pub_b64, machine_id = _build_env(tmp_path)
    # Older licence without branding section keeps current DB school name/logo locked
    legacy_lic = _make_licence(priv, machine_id)
    cfg.licence_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.licence_path.write_bytes(legacy_lic)

    with Session(app.state.db_engine) as db:
        db.add(
            InstitutionSettings(
                name="Original Legacy School",
                setup_complete=False,
                release_secret=secrets.token_hex(32),
            )
        )
        db.commit()

    deny_setup_name = client.post(
        "/api/setup",
        data={
            "institution_name": "Override School",
            "admin_full_name": "First Admin",
            "admin_email": "first@cbt.com",
            "admin_password": "StrongPassword9!",
        },
    )
    assert deny_setup_name.status_code == 403

    deny_setup_logo = client.post(
        "/api/setup",
        data={
            "admin_full_name": "First Admin",
            "admin_email": "first@cbt.com",
            "admin_password": "StrongPassword9!",
        },
        files={"logo": ("x.png", TINY_PNG, "image/png")},
    )
    assert deny_setup_logo.status_code == 403

    ok_setup = client.post(
        "/api/setup",
        data={
            "admin_full_name": "First Admin",
            "admin_email": "first@cbt.com",
            "admin_password": "StrongPassword9!",
        },
    )
    assert ok_setup.status_code == 201, ok_setup.text
    assert ok_setup.json()["branding"]["institution_name"] == "Original Legacy School"
    assert ok_setup.json()["branding"]["branding_locked"] is True


def test_owner_reset_validation_lockout_idle_close_and_audit(tmp_path: Path) -> None:
    app, client, _cfg, priv, pub_b64, machine_id = _build_env(tmp_path)
    _seed_admin(app)
    admin_h = _admin_headers(client)

    # No default password
    st = client.get("/api/owner/status", headers=admin_h)
    assert st.status_code == 200
    assert st.json()["configured"] is False
    assert client.post("/api/owner/login", headers=admin_h, json={"password": "password123"}).status_code == 403

    # Reject wrong machine, wrong purpose, expired, altered
    wrong_mid = _make_reset_file(priv, "CBT-9999-8888-7777-6666")
    assert client.post(
        "/api/owner/reset",
        headers=admin_h,
        files={"reset_file": ("wrong.reset", wrong_mid, "application/json")},
        data={"new_password": "OwnerPassword1!"},
    ).status_code == 400

    wrong_purpose = _make_reset_file(priv, machine_id, purpose="something_else")
    assert client.post(
        "/api/owner/reset",
        headers=admin_h,
        files={"reset_file": ("badp.reset", wrong_purpose, "application/json")},
        data={"new_password": "OwnerPassword1!"},
    ).status_code == 400

    expired = _make_reset_file(priv, machine_id, issued_offset_days=-10, expires_offset_days=-3)
    assert verify_owner_reset_bytes(expired, machine_id=machine_id, public_key_b64=pub_b64).valid is False

    valid_reset = _make_reset_file(priv, machine_id, reset_id="RST-ONCE-001")
    tampered = json.loads(valid_reset.decode("utf-8"))
    tampered["payload"]["reset_id"] = "RST-TAMPERED"
    assert client.post(
        "/api/owner/reset",
        headers=admin_h,
        files={"reset_file": ("tampered.reset", json.dumps(tampered).encode("utf-8"), "application/json")},
        data={"new_password": "OwnerPassword1!"},
    ).status_code == 400

    # Valid first-time setup succeeds
    first_pw = "OwnerSecret123!"
    ok_reset = client.post(
        "/api/owner/reset",
        headers=admin_h,
        files={"reset_file": ("init.reset", valid_reset, "application/json")},
        data={"new_password": first_pw},
    )
    assert ok_reset.status_code == 200, ok_reset.text

    # Re-using the same one-time reset file is rejected
    reuse = client.post(
        "/api/owner/reset",
        headers=admin_h,
        files={"reset_file": ("init.reset", valid_reset, "application/json")},
        data={"new_password": "AnotherPassword9!"},
    )
    assert reuse.status_code == 400

    # Owner API is blocked without owner token
    assert client.get("/api/owner/details", headers=admin_h).status_code == 403

    # 6 failed tries lock Owner Access for 15 minutes
    for i in range(5):
        r = client.post("/api/owner/login", headers=admin_h, json={"password": f"WrongPass{i}!"})
        assert r.status_code == 401
    lock_r = client.post("/api/owner/login", headers=admin_h, json={"password": "WrongPass5!"})
    assert lock_r.status_code == 423

    # Clear lock in DB to test login, change password, re-upload licence, idle timeout, and close
    with Session(app.state.db_engine) as db:
        inst = db.scalar(select(InstitutionSettings).limit(1))
        inst.owner_locked_until = None
        inst.owner_failed_attempts = 0
        db.commit()

    login = client.post("/api/owner/login", headers=admin_h, json={"password": first_pw})
    assert login.status_code == 200
    owner_h = {**admin_h, "X-CBT-Owner-Token": login.json()["owner_token"]}

    # Owner can upload signed licence and view details
    lic_v1 = _make_licence(priv, machine_id, school_name="Owner School V1", logo_bytes=TINY_PNG)
    up_v1 = client.post(
        "/api/owner/licence/upload",
        headers=owner_h,
        files={"file": ("v1.lic", lic_v1, "application/json")},
    )
    assert up_v1.status_code == 200
    details = client.get("/api/owner/details", headers=owner_h)
    assert details.status_code == 200
    assert details.json()["branding"]["institution_name"] == "Owner School V1"

    # Change owner password
    new_pw = "NewOwnerPass987!"
    chg = client.post(
        "/api/owner/change-password",
        headers=owner_h,
        json={"current_password": first_pw, "new_password": new_pw},
    )
    assert chg.status_code == 200

    # Simulate 11 idle minutes -> auto-locks on server
    with Session(app.state.db_engine) as db:
        inst = db.scalar(select(InstitutionSettings).limit(1))
        inst.owner_last_active_at = datetime.now(timezone.utc) - timedelta(minutes=11)
        db.commit()
    assert client.get("/api/owner/details", headers=owner_h).status_code == 403

    # Log in with new password, then Close -> immediately locks
    login2 = client.post("/api/owner/login", headers=admin_h, json={"password": new_pw})
    assert login2.status_code == 200
    owner_h2 = {**admin_h, "X-CBT-Owner-Token": login2.json()["owner_token"]}
    assert client.post("/api/owner/close", headers=owner_h2).status_code == 200
    assert client.get("/api/owner/details", headers=owner_h2).status_code == 403

    # Audit log records owner events without any plaintext passwords
    with Session(app.state.db_engine) as db:
        logs = db.scalars(select(AuditLog)).all()
    actions = {row.action for row in logs}
    assert "OWNER_PASSWORD_INITIALIZED" in actions
    assert "OWNER_LOCKED" in actions
    assert "OWNER_LOGIN_OK" in actions
    assert "OWNER_PASSWORD_CHANGED" in actions
    assert "OWNER_CLOSED" in actions
    for row in logs:
        text = f"{row.detail or ''} {row.target or ''}"
        assert first_pw not in text
        assert new_pw not in text


def test_settings_and_owner_ui_separation() -> None:
    settings_html = Path("web/admin/settings.html").read_text(encoding="utf-8")
    assert "owner-access-card" in settings_html
    assert "panel hidden" in settings_html
    assert "brand-name-input" not in settings_html
    assert "brand-logo-file" not in settings_html
    assert "form-upload-licence" not in settings_html

    owner_html = Path("web/admin/owner.html").read_text(encoding="utf-8")
    assert "Change owner password" in owner_html
    assert "btn-owner-close" in owner_html
    assert "form-upload-licence" in owner_html


def test_setup_wizard_fresh_db_no_licence_and_branded_licence(tmp_path: Path) -> None:
    setup_html = Path("web/auth/setup.html").read_text(encoding="utf-8")
    setup_js = Path("web/assets/js/setup.js").read_text(encoding="utf-8")
    assert 'name="institution_name"' not in setup_html
    assert 'name="logo"' not in setup_html
    assert "institution_name" not in setup_js
    assert 'fd.append("logo"' not in setup_js

    # 1. Fresh DB with NO licence
    _app1, client1, _cfg1, _priv1, _pub1, _mid1 = _build_env(tmp_path / "no_licence")
    assert client1.get("/api/setup/status").json() == {"setup_complete": False}
    r1 = client1.post(
        "/api/setup",
        data={
            "primary_colour": "#1d4ed8",
            "accent_colour": "#ffffff",
            "admin_full_name": "First Admin",
            "admin_email": "first@cbt.com",
            "admin_password": "StrongPassword9!",
        },
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["branding"]["setup_complete"] is True
    assert r1.json()["branding"]["institution_name"] == "NEW HORIZONS"
    assert r1.json()["branding"]["branding_locked"] is True
    login1 = client1.post(
        "/api/auth/staff-login",
        json={"email": "first@cbt.com", "password": "StrongPassword9!"},
    )
    assert login1.status_code == 200, login1.text

    # 2. Fresh DB WITH a branded licence (school_name + PNG logo)
    _app2, client2, cfg2, priv2, _pub2, mid2 = _build_env(tmp_path / "with_licence")
    branded_lic = _make_licence(priv2, mid2, school_name="Branded Demo School", logo_bytes=TINY_PNG)
    cfg2.licence_path.parent.mkdir(parents=True, exist_ok=True)
    cfg2.licence_path.write_bytes(branded_lic)
    assert client2.get("/api/setup/status").json() == {"setup_complete": False}
    r2 = client2.post(
        "/api/setup",
        data={
            "primary_colour": "#0f766e",
            "accent_colour": "#ffffff",
            "admin_full_name": "First Admin",
            "admin_email": "first@cbt.com",
            "admin_password": "StrongPassword9!",
        },
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["branding"]["setup_complete"] is True
    assert r2.json()["branding"]["institution_name"] == "Branded Demo School"
    assert r2.json()["branding"]["logo_url"] == "/branding/logo"
    assert r2.json()["branding"]["branding_locked"] is True
    logo_resp = client2.get("/branding/logo")
    assert logo_resp.status_code == 200
    assert logo_resp.content == TINY_PNG
    login2 = client2.post(
        "/api/auth/staff-login",
        json={"email": "first@cbt.com", "password": "StrongPassword9!"},
    )
    assert login2.status_code == 200, login2.text
