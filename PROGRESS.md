# PROGRESS
## Current phase: 0 - Setup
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
## Next (in order)
- Phase 1 - Server core (database models, seed command from `tools/fake_data.json`, setup wizard, branding endpoint, staff login with lockout, roles, audit log, rotating logs)
## Known problems
- None
## How to run and test
- Run server: `run.bat` (or `.venv\Scripts\python.exe -m server.app.main`)
- Run tests: `run_tests.bat` (or `.venv\Scripts\python.exe -m pytest`)
- Regenerate fake data: `.venv\Scripts\python.exe tools\make_fake_data.py`
