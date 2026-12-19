# CBT System

Offline LAN-based Computer-Based Testing (CBT) system.

## Environment

- Windows 10/11
- Python **3.12** only (do not use `py` or system Python 3.15):
  `C:\Users\STEPHANIE\AppData\Local\Programs\Python\Python312\python.exe`
- Virtual environment at `.venv\Scripts\python.exe`

## Setup

```bat
"C:\Users\STEPHANIE\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe tools\make_fake_data.py
```

## Database initialisation and seeding

Create the SQLite tables and `schema_version` record:

```bat
.venv\Scripts\python.exe -m server.app.db
```

Load fake development data into `data\cbt.sqlite3` (requires `CBT_DEV=1`):

```powershell
$env:CBT_DEV="1"
.\.venv\Scripts\python.exe -m server.app.seed
```

To wipe and re-seed in dev mode:

```powershell
$env:CBT_DEV="1"
.\.venv\Scripts\python.exe -m server.app.seed --reset
```

### Default dev-only logins (created only when `CBT_DEV=1`)

| Role | Login | Password | Notes |
|---|---|---|---|
| Admin | `admin@cbt.com` | `123456789` | Setup wizard is marked complete in dev mode |
| Tutor | `tutor@cbt.com` | `123456789` | Full name `Test Tutor`; assigned to `2025/2026` (First & Second semesters), owns course `TST101` with an ACTIVE exam (5 questions) and 7 enrolled students |
| Student | `25/ENG08/001` | *(matric only)* | Enrolled in `TST101` with the ACTIVE exam |
| Student | `00/ABC00/002` | *(matric only)* | Second test student enrolled in `TST101` |

These fixed logins exist **only** in `server/app/seed.py` (which refuses to run unless `CBT_DEV=1`) and are never created in production, the installers, or the setup wizard.

## Run the server

```bat
run.bat
```

Or directly:

```bat
.venv\Scripts\python.exe -m server.app.main
```

Environment variables (optional):

- `CBT_HOST` (default `0.0.0.0`)
- `CBT_PORT` (default `8000`)
- `CBT_DEV` (`1` enables `/docs`, `/redoc`, `/openapi.json`, uvicorn reload, and `server.app.seed`; default off)
- `CBT_JWT_SECRET` (optional JWT signing secret; if unset, generated on first run in `data/jwt.secret`)

Open `http://127.0.0.1:8000/` for the web page and `http://127.0.0.1:8000/health` for the health check.

## Smoke check (live dev server)

With the server running at `http://127.0.0.1:8000`, `CBT_DEV=1`, and the seeded database loaded:

```bat
.venv\Scripts\python.exe tools\smoke_check.py
```

This logs in as the seeded admin (`admin@cbt.com`), checks `/api/auth/me`, `/api/branding`, and `/api/admin/audit`, and prints `PASS` or `FAIL` for each check.

## Run tests

```bat
run_tests.bat
```

Or directly:

```bat
.venv\Scripts\python.exe -m pytest
```

## Admin API (Phase 2A)

All routes are under `/api/admin`, need an admin login, and write an audit entry for each change.

| Area | Endpoints |
|---|---|
| Dashboard | `GET /dashboard` (optional `session_id`, `semester_id`) |
| Sessions | `POST /sessions`, `GET /sessions`, `PATCH /sessions/{id}`, `DELETE /sessions/{id}` |
| Semester tutors | `GET /semesters/{id}/tutors`, `POST /semesters/{id}/tutors`, `DELETE /semesters/{id}/tutors/{tutor_id}` |
| Tutors | `GET /tutors`, `POST /tutors`, `GET /tutors/{id}`, `PATCH /tutors/{id}`, `POST /tutors/{id}/reset-password`, `POST /tutors/{id}/archive`, `POST /tutors/{id}/restore`, `DELETE /tutors/{id}` |
| Transfers | `GET /tutors/{id}/transfer-preview?to=`, `POST /tutors/{id}/transfer`, `GET /transfers`, `POST /transfers/{id}/reassign` |
| Students | `GET /students`, `PATCH /students/{id}`, `DELETE /students/{id}` |

Transfer rules: if the receiving tutor already has content, an Additional Role (mode `ADDITIONAL_ROLE`, active) is created and the content stays in the source account. If the receiving tutor is new and empty, the courses move to that tutor (mode `MOVED`, recorded as ended). In both cases the source account is set to `ARCHIVED` so its login is closed.
