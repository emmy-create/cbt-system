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

This logs in as the seeded admin (`admin@example.test`), checks `/api/auth/me`, `/api/branding`, and `/api/admin/audit`, and prints `PASS` or `FAIL` for each check.

## Run tests

```bat
run_tests.bat
```

Or directly:

```bat
.venv\Scripts\python.exe -m pytest
```
