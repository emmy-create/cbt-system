# CBT Electron Client (Phase 6B)

Windows desktop client for the NEW HORIZONS CBT System.
In Phase 6B, the client enforces full-screen kiosk lockdown, focus/visibility violation tracking (3-violation auto-submit), copy/paste/cut/right-click/print/shortcut blocking during exams, and a translucent network-loss overlay with timer pause and automatic answer retry on reconnect.

The network button panel, one-time release codes, hidden instructor exit, tutor Network Assist screen, and silent Windows installer are deferred to Phase 6C.

## Requirements
- Windows 10/11
- Node.js LTS (includes `npm`)

## Install
```powershell
cd c:\CBT-System\client
npm install
```

Dependencies are kept minimal and pulled only from the official npm registry (`electron` devDependency only).

## Run
Normal mode (kiosk lockdown ON, developer tools and exit shortcut disabled):
```powershell
cd c:\CBT-System\client
npm start
```

Developer mode (enables Electron DevTools, bypasses exam shortcut blocking, and allows toggling kiosk mode with `Ctrl+Shift+Alt+K` via `CBT_CLIENT_DEV=1`):
```powershell
cd c:\CBT-System\client
$env:CBT_CLIENT_DEV="1"; npm start
```
Or:
```powershell
cd c:\CBT-System\client
npm run start:dev
```

## How server discovery works
On startup, the client shows `"Looking for the exam server..."` and tries in this order:
1. UDP broadcast announcement on port `45454` (configurable with `CBT_DISCOVERY_PORT`) carrying `app`, `server_id`, `server_code`, `port`, and `mdns_name`.
2. mDNS hostname `http://cbt-server.local:8000` (configurable with `CBT_MDNS_NAME`).
3. Last known address saved in `%APPDATA%\cbt-client\settings.json` (stores only `serverId` and `lastAddress` — never exam data).
4. Manual fallback form in the app where you enter the server IP (e.g. `192.168.1.10:8000`) or the 6-character server code and press **Connect**.

## Data saved on the client PC
- Only `serverId` and `lastAddress` in `settings.json`.
- The signed client token is held strictly in memory.
- Exam pages run in an in-memory Electron session partition (`cbt-exam-session`); no exam answers or exam data are saved to disk.

## Test
1. **Server violation & timer sync tests (pytest):**
   ```powershell
   cd c:\CBT-System
   .\.venv\Scripts\python.exe -m pytest tests\test_phase6a.py tests\test_phase6b.py
   ```
2. **Client lockdown unit tests (Node built-in test runner):**
   ```powershell
   cd c:\CBT-System\client
   npm test
   ```
3. **LAN discovery check script (while the server is running):**
   ```powershell
   cd c:\CBT-System
   .\.venv\Scripts\python.exe tools\check_discovery.py
   ```

## Manual Test Checklist (Phase 6B)
Run the server on the LAN, start the Electron client (`npm start`), log in as a fake student, and verify:
- [ ] **Kiosk mode**: app opens full-screen, always on top, no menu bar, cannot resize, minimize, or close. (`Ctrl+Shift+Alt+K` does nothing unless `CBT_CLIENT_DEV=1`.)
- [ ] **Pre-exam**: switching focus on the login or dashboard screen does **not** record a violation.
- [ ] **1st violation**: start an exam, press `Alt+Tab` (or Windows key / `Ctrl+Shift+Esc`) and return — warning dialog shows `"Leaving the exam is not allowed. Do you want to submit your exam?"` with **Submit** and **Return to exam**. Click **Return to exam**.
- [ ] **2nd violation**: switch focus again and return — same warning dialog appears (`2/3`). Click **Return to exam**.
- [ ] **3rd violation**: switch focus a third time — server auto-submits the attempt and the client shows the submitted/result screen.
- [ ] **Blocked actions in exam**: copy (`Ctrl+C`), paste (`Ctrl+V`), cut (`Ctrl+X`), right-click, dragging, selecting question text, printing (`Ctrl+P`), and `F5`, `Ctrl+R`, `Ctrl+W`, `Alt+F4`, `Ctrl+Shift+I`, `F12`, `F11` are all blocked.
- [ ] **Network disconnected**: unplug the Ethernet cable or disable Wi-Fi during an exam and wait for the next heartbeat (or click an answer) — translucent overlay appears with `"Network Disconnected. Check your network."` and the on-screen timer pauses.
- [ ] **Network reconnected**: plug the network back in — overlay disappears automatically, any unconfirmed answer is resent and saved from memory, and the timer resumes in sync with the server with no lost answers.
- [ ] **Disk check**: confirm no exam answers or questions are written to disk on the client PC (only `serverId` and `lastAddress` in `settings.json`).
