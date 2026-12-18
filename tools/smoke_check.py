"""Live server smoke check for Phase 1B against http://127.0.0.1:8000.

Requires the server to be running with CBT_DEV=1 and the seeded database.
Usage:
    .venv\\Scripts\\python.exe tools\\smoke_check.py
"""

from __future__ import annotations

import argparse
import sys

import httpx


ADMIN_EMAIL = "admin@example.test"
ADMIN_PASSWORD = "ChangeMe-Dev-123"


def run_smoke_check(base_url: str) -> int:
    url = base_url.rstrip("/")
    all_passed = True
    token: str | None = None

    with httpx.Client(timeout=10.0) as client:
        # 1. Staff login
        try:
            resp = client.post(
                f"{url}/api/auth/staff-login",
                json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
            )
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            token = data.get("access_token")
            if resp.status_code == 200 and token and data.get("role") == "ADMIN":
                print("PASS POST /api/auth/staff-login")
            else:
                print(f"FAIL POST /api/auth/staff-login (status={resp.status_code})")
                all_passed = False
        except Exception as exc:
            print(f"FAIL POST /api/auth/staff-login ({exc})")
            all_passed = False

        headers = {"Authorization": f"Bearer {token}"} if token else {}

        # 2. /api/auth/me
        try:
            resp = client.get(f"{url}/api/auth/me", headers=headers)
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 200 and data.get("email") == ADMIN_EMAIL:
                print("PASS GET /api/auth/me")
            else:
                print(f"FAIL GET /api/auth/me (status={resp.status_code})")
                all_passed = False
        except Exception as exc:
            print(f"FAIL GET /api/auth/me ({exc})")
            all_passed = False

        # 3. /api/branding
        try:
            resp = client.get(f"{url}/api/branding")
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 200 and data.get("setup_complete") is True and "institution_name" in data:
                print("PASS GET /api/branding")
            else:
                print(f"FAIL GET /api/branding (status={resp.status_code})")
                all_passed = False
        except Exception as exc:
            print(f"FAIL GET /api/branding ({exc})")
            all_passed = False

        # 4. /api/admin/audit
        try:
            resp = client.get(f"{url}/api/admin/audit", headers=headers)
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 200 and isinstance(data.get("items"), list):
                print("PASS GET /api/admin/audit")
            else:
                print(f"FAIL GET /api/admin/audit (status={resp.status_code})")
                all_passed = False
        except Exception as exc:
            print(f"FAIL GET /api/admin/audit ({exc})")
            all_passed = False


        # 5-7. Phase 2A read-only admin endpoints
        checks = [
            ("/api/admin/dashboard", lambda d: isinstance(d.get("tutors"), dict) and "courses" in d),
            ("/api/admin/sessions", lambda d: isinstance(d.get("items"), list)),
            ("/api/admin/tutors", lambda d: isinstance(d.get("items"), list) and d.get("total", 0) >= 1),
        ]
        for path, is_ok in checks:
            try:
                resp = client.get(f"{url}{path}", headers=headers)
                data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
                if resp.status_code == 200 and is_ok(data):
                    print(f"PASS GET {path}")
                else:
                    print(f"FAIL GET {path} (status={resp.status_code})")
                    all_passed = False
            except Exception as exc:
                print(f"FAIL GET {path} ({exc})")
                all_passed = False

    return 0 if all_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke check for live CBT server.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Server base URL")
    args = parser.parse_args()
    return run_smoke_check(args.base_url)


if __name__ == "__main__":
    raise SystemExit(main())
