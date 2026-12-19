# PROGRESS
## Current phase: 3A - Tutor portal API (done; ready for Phase 3B - Tutor web pages)
## Done
- Checked Python 3.12 and Git installation
- Initialized Git repository (`main`) and created `phase-0-setup` branch
- Created project directory layout and `.gitignore`
- Created `requirements.txt` and Python 3.12 `.venv` with dependencies installed
- Implemented FastAPI server skeleton (`server/app/config.py`, `server/app/db.py`, `server/app/main.py`) with `/health`, static web serving, SQLite WAL engine, and `CBT_DEV`-gated docs
- Created `web/assets/css/theme.css` design tokens and `.card` accent stripe styles plus `web/index.html` preview
- Created `tools/make_fake_data.py` and generated deterministic `tools/fake_data.json` (8 tutors, 5 courses, 200 students, 60 questions)
- Added `tests/test_health.py`, `run.bat`, `run_tests.bat`, and `README.md`
- Verified all 5 `pytest` tests pass and live server responds 200 on `/health` and `/`
- Phase 1A: Created SQLAlchemy models (`server/app/models.py`), updated `server/app/db.py` (WAL, `foreign_keys=ON`, 10s `busy_timeout`, `synchronous=NORMAL`, `schema_version`, `init_db()`, `get_db()`), added Argon2 password helpers (`server/app/security.py`), added dev-only seed CLI (`server/app/seed.py`), added `tests/test_database.py`, updated `README.md`, and verified all 12 `pytest` tests pass
- Phase 1B: Added strict `CBT_DEV=1` guard on dev mode and seeding, added `PyJWT` (`requirements.txt`), regex email validation and 8-hour JWT helpers (`server/app/security.py`, `server/app/config.py` with `CBT_JWT_SECRET` / `data/jwt.secret`), rotating file logging to `logs/server.log` (`server/app/logging_setup.py`), audit helper (`server/app/audit.py`), role guards (`server/app/deps.py`), branding & setup wizard routes (`server/app/routes_branding.py`), staff auth with IP rate limit, 6-failure lockout and optional password prompt (`server/app/routes_auth.py`), admin unlock & filtered/paged audit routes (`server/app/routes_admin.py`), updated `server/app/seed.py` default `NEW HORIZONS` branding with `setup_complete=True`, added `tests/test_phase1b.py` and `tools/smoke_check.py`, updated `README.md`, and verified all 20 `pytest` tests pass
- Phase 2A: Added the admin API in `server/app/routes_admin_manage.py` (dashboard counts, sessions with First and Second semesters, tutor assignment, tutor create/edit/rename/suspend/reset-password/archive/restore/delete, transfers with ADDITIONAL_ROLE and MOVED modes plus re-assign, student matric correction and delete), `tests/test_phase2a.py` (17 tests), smoke check extended, README endpoint list; all 37 `pytest` tests pass
- Phase 2B: Added plain HTML/CSS/ES-module web UI with all colours tokenized in `web/assets/css/theme.css` (`web/assets/css/app.css`, shared modules `api.js`, `auth.js`, `branding.js`, `ui.js`, `shell.js`), Login (`/auth/login.html`), Setup Wizard (`/auth/setup.html`), and Admin pages (`/admin/dashboard.html`, `/admin/sessions.html` with expandable First/Second semesters and Assign Tutor, `/admin/tutors.html` with full actions and transfer-preview/transfer-first delete, `/admin/matric.html`, `/admin/audit.html`, `/admin/backups.html`, `/admin/settings.html`). Added `tests/test_phase2b.py` (4 tests); all 41 `pytest` tests pass.
- Phase 3A: Added replaceable Excel results exporter (`server/app/results_export.py`) and Tutor portal API (`server/app/routes_tutor.py`, registered in `server/app/main.py`) covering tutor & Additional Role scoping, semester isolation and remembered choice, dashboard counts, courses CRUD + registration toggle, exams CRUD + activate/deactivate + in-session edit lock, questions CRUD + Excel/TXT/bulk import + template, students list/search/level filter/counters + Excel upload with duplicate-matric skip + template (Students + Instructions) + single/bulk/all-course delete, results summary + absentees-last exports (single exam, all exams in course, selected students), and profile/change-password (9-char minimum). Added `tests/test_phase3a.py` (8 tests); all 49 `pytest` tests pass.
## Next (in order)
- Phase 3B: Tutor portal web pages (plain HTML/CSS/ES-module UI for dashboard, courses, exams, questions, students, results, Additional Role boxes, profile, change password)
## Known problems
- `server/app/security.py` (`validate_email()`) still enforces `name@domain.tld` format; `server/app/seed.py` seeds `DEV_ADMIN_EMAIL = "admin@example.test"` (left unchanged pending explicit owner approval).
- Student login, local backups, and cloud backup link endpoints are not yet implemented (Phases 4, 8, and 9).
## How to run and test
- Initialise DB: `.venv\Scripts\python.exe -m server.app.db`
- Seed DB (dev mode): `$env:CBT_DEV="1"; .\.venv\Scripts\python.exe -m server.app.seed` (add `--reset` to wipe and reload)
- Run server: `run.bat` (or `.venv\Scripts\python.exe -m server.app.main`)
- Run smoke check (server running with `CBT_DEV=1` and seeded DB): `.venv\Scripts\python.exe tools\smoke_check.py`
- Run tests: `run_tests.bat` (or `.venv\Scripts\python.exe -m pytest`)
- Regenerate fake data: `.venv\Scripts\python.exe tools\make_fake_data.py`
