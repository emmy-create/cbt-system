# CBT Electron Client (Phase 6D)

Windows desktop client for the NEW HORIZONS CBT System.
Includes LAN server auto-discovery (Phase 6A), full-screen kiosk lockdown (Phase 6B), bottom-right network button with offline one-time HMAC release codes and hidden instructor exit (Phase 6C), and a silent Windows NSIS installer via `electron-builder` (Phase 6D).

> **Note on code signing:** The installer is currently **unsigned** (no code-signing certificate is configured yet). On interactive runs, Windows SmartScreen or antivirus software may show an "Unknown publisher" warning; silent administrator/GPO deployments suppress the installer UI.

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

## Build the Windows Installer (Phase 6D)
Run on a Windows PC with Node.js LTS installed and internet access (needed only once to download `electron` and `electron-builder` from the official npm registry):

**Where to type it:** Windows **Command Prompt** (`cmd.exe`) or **PowerShell**:
```bat
cd /d c:\CBT-System\client
build-installer.bat
```
(In PowerShell: `cd c:\CBT-System\client; .\build-installer.bat`)

This runs `npm install`, builds the NSIS installer with `electron-builder`, and prints the finished installer path:
```
c:\CBT-System\client\dist\CBT-Client-Setup.exe
```
The output folder `client/dist/` is in `.gitignore`; do **not** commit the built `.exe`.

Target PCs do **not** need Node.js installed.

### Branding name for shortcuts
The default `productName` and shortcut name (Desktop + Start Menu) is `CBT Exam Client`. To change it for an institution, update `productName` and `build.nsis.shortcutName` in `client/package.json` before running `build-installer.bat`.

## Silent Install & Mass Deployment
Copy `CBT-Client-Setup.exe` to a network share or each lab PC.

**Where to type it:** **Administrator Command Prompt** (`cmd.exe` — right-click Command Prompt → *Run as administrator*), or run via your school's deployment tool (GPO, Intune, PDQ Deploy, SCCM).

- **Standard silent install** (no windows, no questions, per-machine into `C:\Program Files\CBT Exam Client`, Desktop + Start Menu shortcuts, auto-start **off**):
  ```bat
  CBT-Client-Setup.exe /S
  ```
- **Silent install with Start at Windows login enabled** (writes `HKLM\Software\Microsoft\Windows\CurrentVersion\Run`):
  ```bat
  CBT-Client-Setup.exe /S /AUTOSTART
  ```
- In **interactive** (non-silent) mode, double-clicking `CBT-Client-Setup.exe` shows an **unchecked-by-default** checkbox to start the client automatically at Windows login.

Note: In silent mode (`/S`), the installer **never** asks for an installation folder and installs directly to `Program Files`.

## Uninstall
**Where to type it:** **Administrator Command Prompt** (`cmd.exe`).

- **Silent uninstall** (removes Program Files app, shortcuts, startup registry entry, and `%APPDATA%\cbt-client` settings):
  ```bat
  "C:\Program Files\CBT Exam Client\Uninstall CBT Exam Client.exe" /S
  ```
- **Interactive uninstall:** Open **Settings → Apps → Installed apps**, search for `CBT Exam Client`, and click **Uninstall**.

## Manual Test Checklist (Phase 6D — Installer)
Test on a **clean Windows 10 or 11 PC with no Node.js installed**:
- [ ] **Build**: `client\build-installer.bat` finishes cleanly and prints `c:\CBT-System\client\dist\CBT-Client-Setup.exe`.
- [ ] **Silent install**: Run `CBT-Client-Setup.exe /S` from an Administrator Command Prompt — completes with zero windows or prompts, installs to `C:\Program Files\CBT Exam Client`, and creates Desktop & Start Menu shortcuts named `CBT Exam Client` (or your branding name).
- [ ] **No auto-start by default**: Restart Windows — verify the client does **not** launch automatically unless installed with `/AUTOSTART` (or the interactive checkbox was ticked).
- [ ] **Auto-start switch**: Re-install with `CBT-Client-Setup.exe /S /AUTOSTART` — verify the entry appears under `HKLM\Software\Microsoft\Windows\CurrentVersion\Run` and launches at login.
- [ ] **App opens & finds server**: Launch `CBT Exam Client` from the Desktop or Start Menu shortcut — it opens on a PC with no Node.js, automatically discovers the CBT server on the LAN, and displays the login screen.
- [ ] **Silent uninstall**: Run `"C:\Program Files\CBT Exam Client\Uninstall CBT Exam Client.exe" /S` from an Administrator Command Prompt — verify the `Program Files\CBT Exam Client` folder, Desktop/Start Menu shortcuts, Run registry entry, and `%APPDATA%\cbt-client` are all removed.
- [ ] **Interactive checkbox**: Double-click `CBT-Client-Setup.exe` — verify the Windows login startup checkbox is **unchecked by default**.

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
