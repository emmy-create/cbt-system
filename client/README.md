# CBT Electron Client (Phase 6A)

Windows desktop client shell for the NEW HORIZONS CBT System.
In Phase 6A, this opens a normal resizable window, discovers the exam server automatically on the LAN, obtains a signed client token, attaches it to every request, and loads `/auth/login.html`.

Lockdown rules, kiosk mode, violations, network button, release codes, hidden exit, Network Assist, and the silent installer are deferred to Phases 6B and 6C.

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
Normal mode (developer tools disabled):
```powershell
cd c:\CBT-System\client
npm start
```

Developer mode (enables Electron DevTools via `CBT_CLIENT_DEV=1`):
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
1. **Server token rules (pytest):**
   ```powershell
   cd c:\CBT-System
   .\.venv\Scripts\python.exe -m pytest tests\test_phase6a.py
   ```
2. **LAN discovery check script (while the server is running):**
   ```powershell
   cd c:\CBT-System
   .\.venv\Scripts\python.exe tools\check_discovery.py
   ```
3. **End-to-end manual check:**
   - Start the server in production mode (without `CBT_DEV=1`) on the server PC.
   - Verify a normal browser trying to log in as a student is refused with `"Please use the exam app."`.
   - Start the Electron client on the same PC or another PC on the same LAN.
   - Confirm it discovers the server automatically, loads the login page, and allows a fake student to log in and start an exam.
