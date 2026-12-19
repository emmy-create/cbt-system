"""Validation tests for Phase 6D Electron client Windows installer config."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = ROOT / "client"


def test_package_json_installer_config():
    pkg_path = CLIENT_DIR / "package.json"
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))

    # Minimal official-registry devDependencies only.
    assert set(pkg.get("devDependencies", {}).keys()) == {"electron", "electron-builder"}
    assert "dependencies" not in pkg or not pkg["dependencies"]

    assert pkg.get("productName") == "CBT Exam Client"
    assert "build:installer" in pkg.get("scripts", {})
    assert "electron-builder" in pkg["scripts"]["build:installer"]

    build = pkg["build"]
    assert build["productName"] == "CBT Exam Client"
    assert build["directories"]["output"] == "dist"
    assert "src/**/*" in build["files"]

    win = build["win"]
    assert win["artifactName"] == "CBT-Client-Setup.exe"
    assert win["signAndEditExecutable"] is False
    targets = win["target"]
    assert any(t["target"] == "nsis" and "x64" in t["arch"] for t in targets)

    nsis = build["nsis"]
    assert nsis["oneClick"] is False
    assert nsis["perMachine"] is True
    assert nsis["allowToChangeInstallationDirectory"] is False
    assert nsis["createDesktopShortcut"] is True
    assert nsis["createStartMenuShortcut"] is True
    assert nsis["shortcutName"] == "CBT Exam Client"
    assert nsis["deleteAppDataOnUninstall"] is True
    assert nsis["include"] == "installer/installer.nsh"


def test_nsis_script_and_build_bat_exist():
    nsh_path = CLIENT_DIR / "installer" / "installer.nsh"
    assert nsh_path.is_file()
    nsh = nsh_path.read_text(encoding="utf-8")
    assert "BST_UNCHECKED" in nsh
    assert "/AUTOSTART" in nsh
    assert "customInstall" in nsh
    assert "customUnInstall" in nsh
    assert r"Software\Microsoft\Windows\CurrentVersion\Run" in nsh

    bat_path = CLIENT_DIR / "build-installer.bat"
    assert bat_path.is_file()
    bat = bat_path.read_text(encoding="utf-8")
    assert "npm install" in bat
    assert "npm run build:installer" in bat
    assert "CBT-Client-Setup.exe" in bat


def test_gitignore_and_no_tracked_exe():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    lines = {line.strip() for line in gitignore.splitlines()}
    assert "client/dist/" in lines
    assert "dist/" in lines
    assert "client/out/" in lines
    assert "client/release/" in lines

    result = subprocess.run(
        ["git", "ls-files", "*.exe"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == ""


def test_readme_documents_silent_install_and_unsigned_note():
    readme = (CLIENT_DIR / "README.md").read_text(encoding="utf-8")
    assert "build-installer.bat" in readme
    assert "CBT-Client-Setup.exe /S" in readme
    assert "/AUTOSTART" in readme
    assert "Uninstall CBT Exam Client.exe" in readme
    assert "unsigned" in readme.lower()
