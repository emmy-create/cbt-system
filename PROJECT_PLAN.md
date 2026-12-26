# PROJECT_PLAN.md — Computer-Based Testing (CBT) System

Working product name: **NEW HORIZONS CBT** (default only; the name and logo are set per institution at first run).
Plan version: 1.4 (where Section 17 or 18 differs from an earlier section, the newer section wins). Owner: Emmy. This file is the single source of truth. If a chat message conflicts with this file, ask the owner, then update this file.

---

## 0. How the agent must work (read first, every session)

1. At the start of every session, read this whole file and `PROGRESS.md`. Continue from the last unfinished item in `PROGRESS.md`. Never start over and never rewrite finished phases.
2. Do **only** the phase or task the owner names in the current prompt. Do not start the next phase.
3. Work on a Git branch named `phase-N-short-name`. Merge to `main` only when that phase's "Done when" checks pass. `main` must always run.
4. Make small steps. After each group of files, run the app or tests. Commit with a clear message after each working step.
5. If you sense the session may end (quota or errors), stop at a stable point: make sure the app runs, commit, and update `PROGRESS.md` with exactly what is done and what is next.
6. Use **fake sample data only**. Never use real names, matric numbers, emails or phone numbers. The seed script generates fake tutors, courses and students.
7. Never put secrets, private keys or real licence keys in the repository.
8. Ask the owner before changing the architecture, the tech stack or the data model.
9. Keep code simple and readable. No build tools for the web UI. Comment only what is not obvious.

`PROGRESS.md` format:
```
# PROGRESS
## Current phase: N - name
## Done
- ...
## Next (in order)
- ...
## Known problems
- ...
## How to run and test
- ...
```

---

## 1. Product summary

An offline exam system for schools and universities that runs on a local network (LAN) with **no internet needed**.

Three programs (built one at a time, in this order):
1. **Server**: installed on one dedicated Windows PC. Holds the database and serves all pages and the API.
2. **Client app**: installed on up to 1,000 PCs. One full-screen app for Admin, Tutor and Student. Instructors may also use the **web version** by typing the server's IP address in a browser (students may not).
3. **Student information collector**: a small app where students register their own details for a course.

Later (out of scope now): a second product for other institution types, and the cloud backup service (see Phase 9).

---

## 2. Tech stack (fixed)

- **Server**: Python 3.12, FastAPI, Uvicorn, SQLAlchemy, SQLite in WAL mode (code must allow switching to PostgreSQL later without rewriting features), Pydantic, JWT for login sessions, argon2 for password hashing.
- **Web UI**: plain HTML, CSS and JavaScript (ES modules), served by the server. No framework, no build step. One shared `theme.css` with design tokens.
- **Client app**: Electron, loading the UI from the server, full-screen kiosk window. Packaged with electron-builder into a Windows installer that supports silent install (for mass deployment).
- **Server control window**: small Tkinter window (status, address, Open App, Stop Server, live log).
- **Server packaging**: PyInstaller, then an Inno Setup installer that installs everything the server needs.
- **Excel**: openpyxl for reading and writing .xlsx.
- **Tests**: pytest for the server. A load-test script that simulates many students.

---

## 3. Architecture and networking

- Server listens on `0.0.0.0:8000` (configurable).
- **Server discovery** (must survive IP or DNS changes): the server announces itself on the LAN (mDNS name and a UDP broadcast carrying a server ID). Clients find it automatically. Fallbacks: last known address, then a manual field where the user types the server IP or a short "server code". The client stores only the server ID and last address, never exam data.
- **Server-only exam data**: exam answers and timer state live only on the server. Nothing exam-related is saved on a client PC's disk. A student can log in from any PC and continue where they stopped.
- **Only the client app may be used by students.** The client sends a signed client token. The web version (browser) must refuse student logins in production (a dev flag may allow it while developing).
- API docs page (`/docs`) is disabled in production.

---

## 4. Roles and permissions

| Role | Can do |
|---|---|
| Admin | Setup wizard, branding, create academic sessions and semesters, create/edit/suspend/archive/delete tutors, reset tutor passwords, rename tutor credentials, transfer a tutor account (with its courses, student records, questions and exams) to another tutor and re-assign it again later, assign tutors to sessions and semesters, edit/correct/delete any matric number, view dashboard counts, audit log, backups, licence status. Cannot see exam questions. |
| Tutor | Choose a session and semester, create courses, exams, questions, upload/manage students, activate exams, monitor exams, issue one-time network release codes, view and export results. Only sees own courses (plus any Additional Role boxes, see below). |
| Student | Log in, see active exams for enrolled courses, take each exam once, see result only if the exam allows review. |

Staff login = email + password. Student login = matric number only (see Section 10).

**Transfers (admin moves one tutor account's whole content to another tutor).** The content means all courses, student records, questions, exams and results, across all sessions and semesters. Two cases, chosen automatically and shown to the admin before confirming:
1. **Receiving tutor already has content (existing tutor):** the previous tutor's whole interface appears on the receiving tutor's dashboard as a separate box with its own icon, labelled **"Additional Role"** plus the account name (the label and icon are a setting and can be renamed later). Clicking it opens a page that looks and works exactly like a normal tutor page (session and semester selectors, courses, exams, students, results) but for that account's content, with a small banner "You are working in: <account name>" and a Back button. The receiving tutor sees everything a normal tutor sees there.
2. **Receiving tutor is new and has no content:** no extra box. The transferred records become that tutor's own account, exactly as if he or she had created them from scratch.

In both cases the previous holder's login for the transferred account is closed (the account is archived and can be restored by the admin). Changing the password is **optional**: the receiving tutor sees a "Change password now / Keep current password" prompt once and may keep the current password. The admin can later re-assign the same account to another tutor, which ends the first receiving tutor's access to the Additional Role box. Actions inside an Additional Role are written to the audit log with the real person's name.

---

## 5. Data model

Use these tables (names may be adjusted for style, meaning must stay):

- `institution_settings`: id, name, logo_path, primary_colour, accent_colour, setup_complete, grade_scale_json, release_secret (auto-generated, never shown), cloud_url.
- `users`: id, role (ADMIN/TUTOR), email (unique), full_name, department, phone, password_hash, password_prompt_pending (optional prompt), status (ACTIVE/SUSPENDED/ARCHIVED), failed_attempts, locked_until, created_at.
- `academic_sessions`: id, name (e.g. 2025/2026), created_at.
- `semesters`: id, session_id, name (First/Second), unique per session.
- `tutor_semesters`: tutor_id, semester_id (which tutors are assigned to which session and semester).
- `account_transfers`: id, account_id (the transferred tutor account), holder_id (tutor who now works in it), mode (ADDITIONAL_ROLE or MOVED), created_by (admin), active (bool), created_at, ended_at.
- `courses`: id, semester_id, tutor_id (the account that owns it), code, title, department, registration_open (bool), created_at.
- `students`: id, matric_number (unique, normalised: trimmed, upper-case), surname, other_names, department, level (100-500, optional).
- `enrollments`: student_id, course_id (unique pair). The same student can be in many courses. Editing a matric number once fixes it everywhere.
- `exams`: id, course_id, title, type (CA, Quiz, Assignment, Exam), duration_minutes, total_marks, pass_mark (in marks, set by tutor), instructions, show_count (random subset size, blank = all), shuffle_questions, shuffle_options, allow_review, start_at, end_at, status (ACTIVE/INACTIVE).
- `questions`: id, exam_id, type (MULTIPLE_CHOICE/TRUE_FALSE), text, option_a..option_d, correct_option, marks (default 1, any number per question).
- `exam_attempts`: id, exam_id, student_id (unique pair, so one attempt per student), status (IN_PROGRESS/PAUSED/SUBMITTED/AUTO_SUBMITTED), started_at, remaining_seconds, last_heartbeat_at, violation_count, ip_address, computer_name, question_order_json, option_order_json, score, percentage, grade, submitted_at.
- `answers`: attempt_id, question_id, selected_option (stored as the original option key), saved_at. Unique pair.
- `violations`: attempt_id, kind, at.
- `audit_log`: id, user_id, action, target, detail, at, ip.
- `release_codes`: id, issued_by, purpose (NETWORK/EXIT), request_code, computer_name, expires_at, used_at.
- `backups`: id, path, created_at, kind (AUTO/MANUAL/CLOUD), status.

Rules: deleting a tutor never silently deletes data. The admin must choose: transfer courses and data to another tutor, or delete after confirmation. Deleting students from a course removes enrollments, not the student record, unless the admin deletes the student.

---

## 6. Modules and screens

Keep the **same layout and flow as the reference screenshots** in `/reference/screens` (sanitised copies). Names, icons, wording and colours are our own.

### 6.1 Login (shared)
- Centred card on a gradient background. Product name and logo from branding. Two tabs: Student, Staff (Tutor / Admin).
- Student tab: Matric Number only, "Login as Student". Staff tab: Email, Password, "Login".
- After login, send each role to its own dashboard.

### 6.2 Admin portal
- Sidebar: Dashboard, Sessions & Semesters, Tutors (count badge), Audit Log, Backups, Settings; user card with logout at the bottom (logout asks "Log out?" OK/Cancel).
- Dashboard cards: Total Tutors (active/inactive), Total Courses, Students enrolled, Students who took exams, Students who have not taken exams. Tutor Accounts preview table. System Statistics table with a Refresh button.
- Sessions and Semesters: create a session (e.g. 2025/2026) with its First and Second semesters, and list them. Assign existing tutors to a session and semester so they can start working in it.
- Tutors: search, status filter (All, Active, Suspended, Archived), refresh, New Tutor (full name, email, password min 9, department, phone). Table with #, name, email, department, phone, status, joined, actions View / Edit / Reset Password / Transfer / Archive (suspended tutors only) / Delete. Edit can rename the tutor and change email, department, phone, status (Active / Suspended). Delete works and offers transfer-first. Archived tutors are hidden from the default list, keep all their data and can be restored. Transfer asks which tutor receives the account. If the receiving tutor already has content, an Additional Role box appears on that tutor's dashboard; if the receiving tutor is new and empty, the records become that tutor's own account (Section 4). The previous holder's login is closed. The admin can re-assign again later. New or reset passwords show an optional password-change prompt at next login.
- Matric tools: search any student by matric or name, edit or delete a matric number (admin only).
- Settings: change own password, branding (name, logo, colours), cloud link, grade scale, and issuing a one-time release code for emergency exit of a client PC.
- Audit Log: who did what and when, with filters.

### 6.3 Tutor portal
- Sidebar: Dashboard, Exams, Students, Results; bottom: My Profile, Change Password, Logout.
- **Session and semester selectors** at the top of the dashboard. They list only sessions and semesters the admin created and assigned to this tutor; if the admin has created none, nothing shows. Everything (courses, students, exams, questions, results) belongs to one semester, so First semester 2025/2026 and Second semester 2025/2026 are kept completely separate and never shown together. The tutor creates what is needed afresh in each new semester, and can open any earlier semester at any time by selecting it. The last choice is remembered. Additional Role boxes appear on the dashboard (Section 4).
- First login: an optional "Change password now / Keep current password" prompt (the tutor may keep the password the admin created), then a prompt to create courses.
- Dashboard cards: Total Courses, Students enrolled, Students who took exams, Not taken, Total Exams, Active Exams. Course cards: code, department, title, student count, exam count, semester, session, buttons Manage Exams, Students, Delete. "+ New Course" (code, title, department, semester, session).
- Exams: course dropdown, "+ New Exam", exam cards (type, status, duration, total marks, pass mark, questions, show count, pool size, shuffle on/off, review on/off, schedule) with Questions, Activate/Deactivate, Edit, Results, Delete. Active card has a green accent. An exam cannot be edited while anyone is in session (show a clear message).
- Create/Edit Exam form: Basic Info (title, type, duration, total marks, pass mark, instructions); Question Settings (questions to show, shuffle questions, shuffle options); Schedule (optional start/end; blank = manual activation); Other (Allow Review).
- Questions page: totals header, + Add Question, Upload Excel, Upload TXT, Bulk Create, Refresh. Question cards show number, type, text, options with the correct one marked, marks, **Edit** and **Delete**. Add form: type, text, options A-D, correct answer, marks (default 1).
- Bulk Create and Upload TXT format (blocks separated by a blank line):
```
TYPE: MULTIPLE_CHOICE
QUESTION: What is 2 + 2?
A: 3
B: 4
C: 5
D: 6
ANSWER: B
MARKS: 1

TYPE: TRUE_FALSE
QUESTION: Python is a programming language.
A: True
B: False
ANSWER: A
MARKS: 1
```
- Upload Excel columns: Question Text, Type, Option A, Option B, Option C, Option D, Correct Answer, Marks. Provide a downloadable template.
- Students page: course dropdown, search, level filter, counters (total and 100-500 level), Upload Excel, Download Template, table with # / matric / full name / department / level / Edit / Remove. **Tick boxes to select many, plus "Delete all students in this course".** Upload columns: Matric Number, Full Name, Department, Level; option "Skip duplicate matric numbers". Template file has a Students sheet (3 sample rows) and an Instructions sheet. A course toggle "Registration open" controls the collector app.
- Results page: course and exam dropdowns; cards Total Students, Passed, Failed, Average Score, Pass Rate, plus Took exam / Did not take exam; table with matric, name, score, percentage, grade, result, submitted. Export This Exam, Export All Exams in Course (one file), and **Export selected students** (tick students, then download). In every export, students who wrote the exam come first and students who did not come last, marked ABSENT. The exact layout of the downloaded results file will be supplied by the owner as a sample; build the exporter so the layout can be swapped easily, and use a standard layout until then.
- Live monitor (Phase 5): for an active exam, list who is online, progress, violations; actions: extend time for a student, pause/resume, release a stuck login. **Network Assist**: the tutor types the request code shown on a student's screen and receives a one-time release code (Section 9).
- My Profile (name, email, department, phone, role) and Change Password (current, new min 9, confirm).

### 6.4 Student screens
- Dashboard: top bar with logo, the student's full name shown clearly and large (so invigilators can check it against the student's ID card), matric number, Logout. "Available Exams" with count. Empty state "No Exams Available" until a tutor activates an exam. Active exams show as cards (type, title, course, duration, total marks, pass mark, questions, instruction strip, Start Exam). An exam the student already submitted still shows, with a **Submitted** label instead of Start Exam, and cannot be retaken.
- Start Exam: an in-page confirmation dialog with **Start Exam** and **Cancel**. Cancel returns to the dashboard and nothing freezes. No browser "Leave site?" pop-up anywhere.
- Exam page: header (name, matric, exam title, type, duration), centred countdown timer, question card (number badge, type tag, text, options A-D), **Previous** and **Next** buttons at the bottom, and a right panel with progress bar, "x / N answered" and a 5-column grid of question numbers (current = solid, answered = outlined, click to jump).
- Submit: confirmation dialog "You have answered X of N questions. Y left unanswered." with **Review More** and **Submit Now**.
- Result page: shown **only if the exam has Allow Review on**; otherwise show a simple "Exam submitted" page. Result page: grade circle, message, PASSED/FAILED badge, score, percentage, and a table (total, answered, unanswered, correct, submitted at).
- Bottom-right: **network button** (see Section 9).

### 6.5 Server control window
Status dot (red/green), address, Open App, Open API Docs (only when in dev mode), Stop Server, live activity log (path shown). Shows connected clients count.

### 6.6 Student information collector
Flow: choose course from a dropdown (only courses where the tutor turned Registration open) → Enter Matric Number → if that matric is already registered for that course, show "Already registered" and reject → Surname, Other Names, Department and Level (dropdown 100-500) → Submit. The collector saves into the same structure the Excel upload uses (Matric Number, Full Name = Surname + Other Names, Department, Level), so collected records are identical to uploaded ones. The record is saved to that course instantly. Students cannot edit after submitting; only the admin can correct a matric number. Normalise the matric (trim, upper-case).

---

## 7. Exam engine rules (server is the authority)

1. Questions are served from the server. **Correct answers are never sent to the client** before submission. Grading happens on the server.
2. **Per-student shuffle**: at start, build a personal question list (random subset of `show_count` from the pool) and a personal option order per question, using a fresh random seed per student. Save both on the attempt. Every student must get a different order, even with 500+ students. Store answers against the original option key.
3. **Every answer click** is sent to the server immediately and confirmed. The client keeps only an in-memory retry list (never on disk). The question grid shows an answer as saved only after the server confirms.
4. **Heartbeat** every 5 seconds from client to server. Heartbeats are kept in server memory and flushed to the database about every 10 seconds, not written one by one.
5. The server owns the timer. Remaining time only counts down while heartbeats arrive. If heartbeats stop (about 15 seconds), the server marks the attempt PAUSED and stops its clock. The same applies when the server itself loses power or restarts: downtime never uses up exam time.
6. **Resume**: when the student logs in again (any PC) the server returns the same question order, saved answers and remaining time.
7. **One active session per student.** A second login is refused while the first is alive; if the first PC stopped sending heartbeats, the second login takes over. A tutor can also release a stuck login.
8. **Submit** is allowed only after the server confirms how many answers it holds; the client shows the server's count. Auto-submit happens when time reaches zero, or on the third violation.
9. A submitted attempt is final. Score, percentage and grade are calculated and stored at submission.
10. Exam start/end schedule: if set, the exam activates and closes automatically; otherwise the tutor activates and deactivates manually.
11. Per attempt, store IP address and computer name.

---

## 8. Grading

- Pass/fail uses the tutor-set pass mark in **marks** (for example 40 out of 60). Grade is separate from pass/fail.
- Default grade scale (editable by admin in settings): A 70% and above, B 60-69, C 50-59, D 40-49, F below 40.

---

## 9. Client lockdown rules (Electron client)

- Full-screen kiosk window, always on top, no menu bar. Dev-only keys to leave kiosk mode are allowed only when a dev flag is on.
- **Violations**: any time the exam window loses focus or visibility (Ctrl+Alt+Delete, Ctrl+Shift+Esc, Alt+Tab, Windows key, and similar), count a violation and log it. First and second violation: show a warning "Leaving the exam is not allowed. Do you want to submit your exam?" with **Submit** and **Return to exam**. Third violation: auto-submit.
- Block copy, paste, cut, right-click, text selection on questions, and printing inside the exam.
- **Network button** (bottom-right corner, always visible): shows connection state to the server. It opens a small in-app panel with a status line, a **request code** (a short random code shown on the screen) and a box for a **release code**. The tutor or invigilator types the request code on his or her own screen (Network Assist) and receives a one-time release code. Entering a valid release code opens the Windows network settings for 3 minutes, then locks again. There is no fixed PIN anywhere on the client. A release code is built from the request code, the PC name and the time (a keyed hash using the institution's release secret), is valid for 5 minutes, works only for that request code on that PC, and can be used once. A used or expired code, or a code tried on another PC or for another request code, is always rejected. The check runs on the client PC, so it works even when the network is down. While the Windows network settings are open under a valid release code, focus loss does not count as a violation.
- **Network lost** (heartbeat or answer save fails): pause the on-screen timer, cover the exam with a translucent film and the message "Network Disconnected. Check your network." Reconnect automatically when the server answers, resend any unconfirmed answer, and continue. The server pauses its timer as in Section 7.
- **Hidden instructor exit**: a secret key combination shows a request code; a valid one-time release code (same method as above, purpose EXIT) closes the client app. The combination is defined in settings, not in the UI. The admin can also issue exit release codes.
- The client sends its signed client token with every request (see Section 3).

---

## 10. Security rules

- Passwords: minimum 9 characters; hashed with argon2; account locks after 6 failed attempts (admin can unlock); new and reset passwords show an optional change prompt at next login (the user may keep the current password).
- Student login is by matric number only. Invigilators check identity against ID cards before entry; the student's full name is shown prominently on the dashboard and exam header for this check. Only one active session per student is allowed, every login records IP and PC name, and tutors can see logins live and release a login. Repeated failed matric attempts from one PC are rate-limited.
- All write actions by Admin and Tutor go to the audit log.
- Server validates every request by role; tutors can only touch their own courses.
- No student photos are stored.
- File uploads (logo, Excel, TXT) are size-limited and type-checked.
- Logs rotate (for example 10 files of 10 MB). Never log passwords or release codes.
- The licence file is signed and checked offline (Phase 8). The private signing key never goes in the repository.

---

## 11. Branding and theme

- First run shows a **setup wizard**: institution name, logo upload, primary colour, create the first Admin. Everything can be changed later in Admin Settings. Default if skipped: name "NEW HORIZONS", blue and white.
- The UI reads `/api/branding` and uses name, logo and colours everywhere, including login, sidebars, exam header and exported result headers.
- `theme.css` holds the tokens: colours, radius, shadows, spacing, font (Inter with a safe fallback). Changing a colour in the token file changes the whole app.
- **Card accent pattern** (kept from the original): cards have a coloured accent stripe on the left or top edge and a soft shadow tinted with that colour. Stat cards use different accent colours (navy, green, orange, pink). Exam cards have a top accent: grey when inactive, green when active.
- Default look: navy and blue with white surfaces, rounded corners, clean spacing, readable at lab distance. Same layout as the reference screens, with our own icons and wording.

---

## 12. Licensing (Phase 8)

- A signed licence file (Ed25519 or equivalent) holding: customer name, edition, machine ID, issue date, expiry date, maximum tutors, maximum students, features.
- The server verifies the licence offline against a public key built into the server. A separate private tool (kept outside the repository) generates licences.
- Offline renewal: the school sends a machine ID, the owner returns a new licence file.
- Show licence status in Admin Settings, and warn before expiry.

---

## 13. Backups and cloud (Phase 8 and 9)

- Local: automatic daily database snapshot (using SQLite's backup method), keep the last 14, and a restore button in Admin. A manual "Backup now" button.
- Cloud (Phase 9, after everything else works): the admin enters the cloud link once (a reminder keeps appearing until it is set). A manual "Upload to cloud" button and an automatic upload at a set time when the network is available. Sends Admin, Tutors, Students, Exams, Results.

---

## 14. Build phases

Each phase ends with a commit, a merge to `main` and an updated `PROGRESS.md`.

**Phase 0 - Setup.** Repo structure (`server/`, `web/`, `client/`, `collector/`, `tools/`, `reference/`, `tests/`), `.gitignore`, `PROGRESS.md`, `README.md`, a hello-world server with `/health`, `theme.css` with the design tokens and a demo of the accent-stripe cards, and a fake-data generator that writes `tools/fake_data.json` (fixed random seed, no real data, no database yet).
Done when: server starts on port 8000, `/health` returns OK, the home page shows the themed demo cards, pytest passes, and running the fake-data generator creates `tools/fake_data.json` with 8 tutors, 5 courses, 200 students and 60 questions.

**Phase 1 - Server core.** Database models, a seed command that loads `tools/fake_data.json`, setup wizard and branding endpoint, staff login with lockout and forced password change, roles, audit log, rotating logs, `/docs` off in production mode.
Done when: pytest passes for login, lockout, roles and branding; first-run wizard creates the first admin.

**Phase 2 - Admin portal.** Everything in 6.2.
Done when: admin can create a session with semesters, create a tutor, assign the tutor to a session and semester, edit and rename the tutor, reset the password, suspend, archive, restore, transfer (an existing tutor gets an Additional Role box that opens a normal tutor page; an empty new tutor receives the records as their own account; the old holder's login is closed; the admin can re-assign it) and delete a tutor; dashboard counts are correct on the fake data.

**Phase 3 - Tutor portal.** Everything in 6.3 except live monitor.
Done when: a tutor can choose a session, create a course, an exam and questions (add, edit, delete, Excel, TXT, bulk), manage students (upload, tick-select delete), and export results (all, per exam, selected students, absentees last) through one replaceable export layout (the owner will supply the real layout later); Additional Role boxes open as normal tutor pages; each semester's records stay separate.

**Phase 4 - Student exam flow (browser, dev mode).** Student screens and the exam engine in Section 7.
Done when: two fake students get different question and option orders, answers survive a browser refresh, closing the tab and logging in elsewhere resumes correctly, timer pauses without heartbeats, submit and auto-submit work, review only shows when allowed, submitted exams cannot be retaken.

**Phase 5 - Hardening and live monitor.** Live monitor screen, release-login, time extension, and a load-test script.
Done when: the load test with 500 simulated students saving answers and sending heartbeats loses zero answers and the server stays responsive; the "Exception in ASGI application" style crashes from the old system do not appear.

**Phase 6 - Client app.** Electron client, server auto-discovery with fallbacks, lockdown rules in Section 9, network button and overlay, hidden exit with release code, the tutor's Network Assist screen, silent installer.
Done when: on a test PC the client finds the server without typing an address, the three-violation rule works, the network overlay appears when the network is unplugged and the timer pauses, a release code opens the network settings once and is then rejected (same PC, another PC, or later), and the app installs silently.

**Phase 7 - Student information collector.** Section 6.6.
Done when: students can register to an open course, duplicates are rejected, records appear in the tutor's course instantly.

**Phase 8 - Licensing, backups, server installer.** Section 12, local backups, server control window polish, installer that installs all dependencies.
Done when: server installs on a clean Windows PC with one installer, a licence for that machine activates it, daily backup and restore work.

**Phase 9 - Cloud backup.** Section 13 cloud part.

**Phase 10 - Final polish and QA.** Theme polish, empty states, error messages, accessibility, full test run, user guide.

---

## 15. Open items (owner to confirm; do not block current work)

1. Collector form includes Level (100-500) so records match the Excel upload format. The owner can remove it.
2. Confirm the default grade scale in Section 8.
3. Students can be added as soon as a course exists (as in the original screens); an exam is not needed first.
4. Cloud provider and cloud account for Phase 9 are not chosen yet.
5. The owner confirms this software is his private property and that he can test it on his own. No old code or real data is reused. NEW HORIZONS stays an editable default name.
6. Results download layout: supplied; see Section 17, Fix 3.
7. Reference screenshots: only sanitised copies, and only those needed for the phase being built.

---

## 16. Change log

- v1.4 (Hot Area questions — third part): Added `HOT_AREA` question type with offline Pillow + pure-Python icon/button detection (Nuitka-friendly, light and dark screenshots). Tutor uploads PNG/JPG, edits boxes (delete, draw, move, resize, merge, undo, detect again, zoom, preview as student, show/hide outlines toggle, default show), and marks one or more boxes correct (save requires >= 1 correct box). Normalized `0..1` coordinates keep boxes aligned on any screen size and zoom in browser and Electron. Students click to select/unselect, see `Choose N` when > 1 correct box, and never receive the `correct` flags during the exam. Exact-set grading (all correct = full marks, else 0). Reuses `questions.config_json`, `answers.answer_json`, and `data/question_images/` (no DB migration). Added `pillow` to `requirements.txt`.
- v1.4 (Click-to-Place questions — second part): Added `CLICK_TO_PLACE` question type with two modes (`WORDS` auto-splitting a sentence into one box per word, and `CODE_LINES` auto-splitting a pasted script into one box per non-empty line while preserving spaces and indentation in a monospace font). Tutor can join/split boxes, add optional wrong boxes (distractors), preview, and attach a question image. Typed order is the correct answer; students see boxes shuffled, click to move into the next empty space, click a placed box to return it, or use Clear (never auto-placed). Marking is automatic (full marks only if the entire order matches and no wrong box is used, otherwise 0; identical words/lines are interchangeable). Correct order is never sent to the student browser during the exam. Works offline in browser and Electron, on small screens, and flows into results, review, and exports. Code is never executed. Schema v6 migration adds nullable `questions.config_json` and `answers.answer_json`.
- v1.4 (Images on exam questions — first part): Added optional PNG/JPG images (max 2 MB each, real magic-byte file type check) on questions and answer options A–D, supporting image-only, text-only, or combined options. Added authorised image-serving endpoint (Tutor own exams, Student active attempt only, Admin denied `403`), click-to-zoom without selecting answers on small and large screens (browser & Electron), shuffle-safe option image pairing, offline storage in `data/question_images/`, zip-based backup & restore bundling DB + images (backwards compatible with `.sqlite3` backups), and schema v5 migration.
- v1.3 (Fix 2 - Departments, course claiming, and Semester/Term mode): Added `departments` table with case- and extra-space-insensitive uniqueness (`name_norm`), Admin Departments page (add, rename, delete blocked while in use), tutor quick-add (`Add new department...`), Department drop-downs across New/Edit Tutor, New Course, student registration, and Excel upload (unknown uploaded departments are added and reported in the summary), with placeholder `"e.g. Computer Science"`. Added course catalogue & claiming: nullable `courses.tutor_id` (unclaimed while `NULL`), `courses.code_norm` unique per session/period, Admin Course Catalogue page (create, release, reassign), tutor New Course pick-from-catalogue or create flow, and duplicate code refusal. Added `institution_settings.period_type` (`SEMESTER` default / `TERM`) switchable in Admin Settings; new sessions create 2 semesters or 3 terms accordingly while existing sessions keep their periods, and labels/headings/dropdowns/reports use the active word (`Semester` or `Term`). Safe SQLite-backed migration bumped `schema_version` to `3`.
- v1.3 (Fix 1 - UI and flow fixes): Root `/` and `/index.html` redirect straight to login (`/auth/login.html`); card preview moved to dev-only `/__dev/preview` (`CBT_DEV=1`). Removed Student Collector link from Admin sidebar so registration stays a separate public page. Added a Student Registration master ON/OFF switch in Admin Settings (`institution_settings.registration_enabled`, audit-logged) that hides the login link and refuses collector API calls with `"Registration is closed"` when OFF. Updated registration notice text verbatim and confirmed course dropdown lists only open courses. Tutor My Profile locks Email, Department, and Role read-only in both UI and server (`PUT /api/tutor/profile` ignores them; only Full Name and Phone update). Exam types updated to `CA`, `Quiz`, `Assignment`, `Exam` only (migrating legacy `Mid-term`/`Midterm`/`Final` rows to `Exam` safely after taking a SQLite backup); Create/Edit Exam shows read-only Session/Semester; Student start button, confirmation dialog, and exam header display the exam type (`"Start CA"`, `"Start Quiz"`, `"Start Assignment"`, `"Start Exam"`). Added upper-case-as-you-type matric input normalisation on student login and registration. Added dev seed tutor `tutor2@cbt.com` (password `123456789`) assigned to a session/semester with no courses, students, or exams to verify empty state. Applied shared accent stripe to all Admin/Tutor `.panel` cards and removed card hover lift effects.
- v1.2: Data is separated per session and semester; transfers have two modes (Additional Role box for an existing tutor, records become the account of an empty new tutor); password change is optional everywhere; ownership note updated.
- v1.1: Student login by matric number only (no exam code); one-time release codes replace any fixed PIN; sessions now contain semesters; suspended tutors can be archived; transferred workspaces; collector matches the upload format; results export layout to be supplied.
- v1.0: First blueprint from the owner's 113 rules, screenshots and corrections (server-only answer saving, three-violation rule, network button, branding setup wizard).
- v1.3 (Fix 2 to Fix 4): requirements recorded in Section 17.

---

## 17. Version 1.3 requirements

### Fix 1 - UI and flow
- Root goes straight to login. Admin has a logout button. New tutors see real empty states (dev account tutor2@cbt.com has no data).
- Tutor profile: email, department and role are read-only; only name and phone can change.
- Accent stripe on every card. Exam types CA, Quiz, Assignment, Exam with matching Start buttons. Exam form shows Session and Semester.
- Matric is upper-cased. Registration notice: "Please check your details carefully. Students or instructor cannot edit wrong Matric number after submitting". Admin has a master registration ON/OFF switch.

### Fix 2 - Departments, course claiming, Semester or Term
- Department drop-down from a list that admin and tutors can add to.
- Admin can create courses; once a tutor picks one, no other tutor can. Tutors can create their own. No duplicate course codes.
- Setting: Semester (universities) or Term (secondary schools: First, Second, Third).

### Fix 3 - Admin reports and results export
- Admin Reports page by session and semester/term: enrolled, took the exam, did not take it, with an Excel download. No questions shown.
- Single assessment workbook: sheets "Results" and "Summary". Results columns: Rank, Matric Number, Full Name, Department, Score, Out Of, Percentage (%), Grade, Passed, Status, Submitted At. Absentees last, Status ABSENT.
- Combined workbook: one sheet per assessment, a "Combined" sheet and a "Summary" sheet. Combined total is the sum of marks; combined pass mark is the sum of pass marks.
- File names: "COURSE CODE - Course Title - CA.xlsx", "... - EXAM.xlsx" or "... - CA & EXAM.xlsx".
- Grades: A 70+, B 60-69, C 50-59, D 40-49, F below 40.
- Real result files are never stored in the repository.

### Fix 4 - Owner Access
- Hidden card in Settings (click the Settings heading 5 times), protected by the owner's own changeable password. It opens Licence and Institution Branding and has a Close button.
- School name and logo are inside the signed licence. A school admin cannot change them; re-entering the original licence restores them.
- The owner password is first set, and later reset, only with a signed file from the owner's licence tool. No default password, no backdoor.
- The unlicensed or expired screen still shows the machine ID and accepts a signed licence file.

---

## 18. Version 1.4 requirements

### Images on exam questions (first part)
- Tutor question editor supports uploading, previewing, replacing, and removing an image on the question and on each answer option (A–D).
- Allowed formats: PNG or JPG only, verified by real file content (magic bytes), not just extension. Maximum 2 MB each.
- An answer option may be image-only, text-only, or both. Empty options (neither text nor image) are rejected when required or selected as the correct answer.
- Student exam screen (browser and Electron client) renders images clearly on small screens with click-to-zoom that does not select the answer.
- Option shuffling keeps each image paired with its option.
- Images work offline from local server storage (`data/question_images/`), are included in local backups and restore, and are served only to authorised users:
  - Tutor (including Additional Role holder) for owned exams only.
  - Student only for an active (`IN_PROGRESS`/`PAUSED`) attempt containing that question.
  - Admin is denied (`403`) and can never see questions or question images.
- Existing questions and Excel/TXT question uploads continue working unchanged.

### Click-to-Place questions (second part)
- Tutor picks the mode:
  - **Words**: types a sentence and the software creates one box per word automatically.
  - **Code lines**: pastes a script and the software creates one box per non-empty line, keeping spaces and indentation and displaying in a monospace font. Code is never executed.
- Tutor can join or split boxes, add optional wrong boxes (distractors), preview the student view, and attach an optional question image.
- The typed order is the correct answer. Students see the boxes shuffled. Clicking a box moves it into the next empty space; clicking a placed box returns it to the pool; a **Clear** button resets all spaces. Boxes are never moved to their correct position automatically.
- Answers save immediately to the server like other question types and survive refresh and reconnect.
- Automatic marking: full marks only if the whole order is correct and no wrong box is used, otherwise zero. Identical words or lines are interchangeable.
- The correct order is **never** sent to the student's browser during the exam.
- Works in the browser and the Electron client, on small screens, and offline. Results, review, and Excel exports handle it. Existing question types and Excel/TXT upload continue working unchanged.

### Hot Area questions (third part)
- Tutor uploads a PNG or JPG screenshot (max 2 MB, magic-byte checked). The server automatically detects icons and buttons offline using Pillow + pure-Python foreground/edge connected components (Nuitka-friendly) and suggests clickable boxes on each.
- Tutor can delete, draw, move, resize, merge, and undo boxes, detect again, zoom, preview as a student, toggle showing or hiding box outlines before selection (default: show), and mark one or more boxes as correct. Saving requires at least one box and at least one correct box.
- Student clicks a box to select it and clicks again to unselect. When there are multiple correct boxes, show `"Choose N"`. Answers save immediately to the server and survive refresh and reconnect.
- Automatic marking: full marks only if exactly the correct boxes are selected, otherwise zero. The `correct` flags are **never** sent to the student's browser during the exam.
- Boxes use normalized `0..1` coordinates rendered in `%`, keeping them aligned at any screen size and zoom level in both the browser and Electron client.
- Images reuse `data/question_images/` access control (Tutor own exam, Student active attempt only, Admin `403`), zip backup, and restore. Results, review, and Excel exports handle Hot Area questions; existing question types keep working.
