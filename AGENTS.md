# AGENTS.md - read this first in every session

Project: CBT (computer-based testing) system. Full details are in `PROJECT_PLAN.md`. Progress is in `PROGRESS.md`.

## Every session
1. Read `PROJECT_PLAN.md` and `PROGRESS.md` completely before doing anything. Continue from where `PROGRESS.md` stops. Never start over.
2. Check `git status`. If an earlier session left uncommitted changes, review them: if the app runs and the tests pass, commit them; if not, discard them with `git restore .` and redo the work cleanly.
3. Do only the phase or task named in the current prompt. Never begin the next phase.

## Working rules
- Work on a branch named `phase-N-short-name`. Merge to `main` only when that phase's "Done when" checks pass. `main` must always run.
- Take small steps. Run the app or tests after each group of files. Commit after each working step.
- If the session might end (quota or errors), stop at a stable point: app runs, changes committed, `PROGRESS.md` updated with what is done and what is next.
- Fake sample data only. Never use real names, matric numbers, emails or phone numbers.
- No secrets, private keys or real licence keys in the repository.
- Do not change the architecture, tech stack or data model without asking the owner first.
- Do not use the browser agent to test unless asked; verify with pytest and simple HTTP requests to save quota.
- Environment: Windows 10/11, Git, and Python 3.12 at `C:\Users\STEPHANIE\AppData\Local\Programs\Python\Python312\python.exe` (call it PY312; in PowerShell run it as `& "<path>"`). The `py` launcher is not installed and the machine's default `python` is a newer version (3.15): never use either for this project. Always create and use the `.venv` made with PY312, and run everything through `.venv\Scripts\python.exe`. Keep the web UI plain HTML, CSS and JavaScript with no build step.
- Keep replies short: say what was done, how to run it, and what to look for.

## PROGRESS.md format
```
# PROGRESS
## Current phase: N - name
## Done
## Next (in order)
## Known problems
## How to run and test
```
