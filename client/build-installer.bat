@echo off
setlocal EnableExtensions

cd /d "%~dp0"

echo === CBT Exam Client Installer Build ===

where node >nul 2>nul
if errorlevel 1 (
    echo ERROR: Node.js is not installed or not on PATH.
    echo Install Node.js LTS from https://nodejs.org/ and try again.
    exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
    echo ERROR: npm is not installed or not on PATH.
    echo Install Node.js LTS from https://nodejs.org/ and try again.
    exit /b 1
)

echo [1/2] Installing npm dependencies...
call npm install
if errorlevel 1 (
    echo ERROR: npm install failed.
    exit /b 1
)

echo [2/2] Building Windows installer with electron-builder...
call npm run build:installer
if errorlevel 1 (
    echo ERROR: Installer build failed.
    exit /b 1
)

set "INSTALLER_PATH=%~dp0dist\CBT-Client-Setup.exe"
if not exist "%INSTALLER_PATH%" (
    echo ERROR: Expected installer not found at %INSTALLER_PATH%
    exit /b 1
)

echo.
echo Build succeeded!
echo Installer path: %INSTALLER_PATH%
endlocal
exit /b 0
