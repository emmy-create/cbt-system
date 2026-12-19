# CBT Electron Client (Phase 6C)

Windows desktop client for the NEW HORIZONS CBT System.
In Phase 6C, the client adds the bottom-right network button, offline one-time HMAC release codes (`NETWORK` for 3-minute Windows network settings unlock, `EXIT` for hidden instructor exit), and the Network Assist screens in the Tutor and Admin portals.

The silent Windows installer is deferred to Phase 6D.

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

## Manual Test Checklist (Phase 6C)
- [ ] **Network button**: visible in the bottom-right corner on login, student dashboard, and exam screens; shows live `Connected` / `Disconnected` state.
- [ ] **Request code & PC name**: opening the network button panel displays the PC name and a 6-character request code.
- [ ] **Network Assist (Tutor & Admin)**: log in as Tutor or Admin, open **Network Assist**, type the PC name and request code, pick **Network Settings (3 minutes)**, and confirm a one-time release code is shown with a 5-minute countdown.
- [ ] **Student blocked**: confirm a student cannot access `/api/network-assist/issue`.
- [ ] **Valid NETWORK code**: enter the code on the student PC — Windows network settings (`ms-settings:network`) opens for 3 minutes, focus loss does **not** count as a violation during that window, and the exam relocks after 3 minutes.
- [ ] **Rejections**: confirm the same code is rejected on a second try, on another PC, for another request code, for `EXIT`, and after 5 minutes.
- [ ] **Hidden exit**: press the configured hidden exit shortcut (default `Ctrl+Shift+Alt+X` unless overridden by `exitShortcut` in `settings.json`) — confirm an `EXIT` request code appears, and the client closes **only** with a valid one-time `EXIT` release code issued from Network Assist.
- [ ] **Audit & logs**: confirm every issued code appears in the Admin Audit Log (`RELEASE_CODE_ISSUED`: who, PC, purpose, request code, time) and the release code value itself never appears in the audit log, history table, or `logs/server.log`.
