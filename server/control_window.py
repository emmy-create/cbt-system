"""Small Tkinter desktop control window for the CBT System server (Section 6.5)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import scrolledtext
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser

from server.app.config import get_settings


STATUS_COLOR_STOPPED = "#dc2626"   # red
STATUS_COLOR_RUNNING = "#16a34a"   # green
LOG_BG = "#0b1528"
LOG_FG = "#e2e8f0"
POLL_INTERVAL_MS = 1000
HEALTH_CHECK_TIMEOUT_SEC = 1.5


class ServerControlWindow:
    """Tkinter control window that starts/stops the FastAPI server and tails its log."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = get_settings()
        self.log_path: Path = self.settings.logs_dir / "server.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.process: subprocess.Popen[str] | None = None
        self.server_running = False
        self.connected_clients = 0
        self._log_offset = 0
        self._msg_queue: queue.Queue[str] = queue.Queue()
        self._closing = False

        self.bind_url = f"http://{self.settings.host}:{self.settings.port}/"
        browser_host = "127.0.0.1" if self.settings.host in {"0.0.0.0", "::"} else self.settings.host
        self.local_url = f"http://{browser_host}:{self.settings.port}/"
        self.docs_url = f"{self.local_url}docs"
        self.status_url = f"{self.local_url}api/server/status"

        self._build_ui()
        self._seek_log_start()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Start polling loops and auto-start the server.
        self._poll_queue_and_log()
        self._poll_health()
        self.start_server()

    def _build_ui(self) -> None:
        self.root.title("CBT System Server")
        self.root.geometry("860x560")
        self.root.minsize(700, 440)
        self.root.configure(bg="#f8fafc")

        container = tk.Frame(self.root, bg="#f8fafc", padx=16, pady=14)
        container.pack(fill=tk.BOTH, expand=True)

        # Heading
        heading = tk.Label(
            container,
            text="CBT System Server",
            font=("Segoe UI", 16, "bold"),
            fg="#0f172a",
            bg="#f8fafc",
            anchor="w",
        )
        heading.pack(fill=tk.X, pady=(0, 8))

        # Status row: red/green dot + status text + connected clients count
        status_row = tk.Frame(container, bg="#f8fafc")
        status_row.pack(fill=tk.X, pady=(0, 8))

        self.dot_canvas = tk.Canvas(
            status_row, width=16, height=16, bg="#f8fafc", highlightthickness=0
        )
        self.dot_canvas.pack(side=tk.LEFT, padx=(0, 6))
        self.dot_id = self.dot_canvas.create_oval(2, 2, 14, 14, fill=STATUS_COLOR_STOPPED, outline="")

        self.status_label = tk.Label(
            status_row,
            text="Server stopped",
            font=("Segoe UI", 10),
            fg="#334155",
            bg="#f8fafc",
        )
        self.status_label.pack(side=tk.LEFT)

        self.clients_label = tk.Label(
            status_row,
            text="Connected clients: 0",
            font=("Segoe UI", 10, "bold"),
            fg="#1e3a8a",
            bg="#f8fafc",
        )
        self.clients_label.pack(side=tk.RIGHT)

        # Readonly server address box
        self.address_var = tk.StringVar(value=self.bind_url)
        address_entry = tk.Entry(
            container,
            textvariable=self.address_var,
            state="readonly",
            font=("Segoe UI", 10),
            readonlybackground="#f1f5f9",
            fg="#0f172a",
            relief=tk.SOLID,
            bd=1,
        )
        address_entry.pack(fill=tk.X, pady=(0, 10), ipady=4)

        # Buttons row
        btn_row = tk.Frame(container, bg="#f8fafc")
        btn_row.pack(fill=tk.X, pady=(0, 12))

        self.btn_open_app = tk.Button(
            btn_row,
            text="Open App",
            width=14,
            command=self.open_app,
            font=("Segoe UI", 9),
            pady=4,
        )
        self.btn_open_app.pack(side=tk.LEFT, padx=(0, 8))

        if self.settings.dev:
            self.btn_open_docs = tk.Button(
                btn_row,
                text="Open API Docs",
                width=14,
                command=self.open_docs,
                font=("Segoe UI", 9),
                pady=4,
            )
            self.btn_open_docs.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_toggle = tk.Button(
            btn_row,
            text="Start Server",
            width=14,
            command=self.toggle_server,
            font=("Segoe UI", 9),
            pady=4,
        )
        self.btn_toggle.pack(side=tk.LEFT)

        # Log label showing exact path
        log_label = tk.Label(
            container,
            text=f"Live Activity Log ({self.log_path})",
            font=("Segoe UI", 10, "bold"),
            fg="#0f172a",
            bg="#f8fafc",
            anchor="w",
        )
        log_label.pack(fill=tk.X, pady=(2, 6))

        # Dark navy monospace log view
        self.log_text = scrolledtext.ScrolledText(
            container,
            wrap=tk.WORD,
            bg=LOG_BG,
            fg=LOG_FG,
            insertbackground=LOG_FG,
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
            padx=10,
            pady=8,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _append_log(self, text: str) -> None:
        if not text:
            return
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _seek_log_start(self) -> None:
        if self.log_path.exists():
            try:
                size = self.log_path.stat().st_size
                # Read only the last ~8 KB on startup for responsiveness.
                self._log_offset = max(0, size - 8192)
                with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(self._log_offset)
                    tail = fh.read()
                    self._log_offset = fh.tell()
                if tail:
                    self._append_log(tail)
            except OSError:
                self._log_offset = 0

    def _read_process_output(self, proc: subprocess.Popen[str]) -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            self._msg_queue.put(line)

    def _set_status(self, text: str, running: bool, clients: int | None = None) -> None:
        self.server_running = running
        color = STATUS_COLOR_RUNNING if running else STATUS_COLOR_STOPPED
        self.dot_canvas.itemconfig(self.dot_id, fill=color)
        self.status_label.configure(text=text)
        if clients is not None:
            self.connected_clients = clients
            self.clients_label.configure(text=f"Connected clients: {clients}")
        if self.process is not None and self.process.poll() is None:
            self.btn_toggle.configure(text="Stop Server")
        elif running:
            self.btn_toggle.configure(text="Stop Server")
        else:
            self.btn_toggle.configure(text="Start Server")

    def toggle_server(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.stop_server()
        else:
            self.start_server()

    def start_server(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        self._append_log(f"Starting server on {self.bind_url}\n")
        self._set_status("Server is starting...", running=False, clients=0)
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "server.app.main"],
                cwd=str(self.settings.base_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=creationflags,
            )
        except OSError as exc:
            self._append_log(f"Failed to start server: {exc}\n")
            self._set_status("Server failed to start", running=False, clients=0)
            return

        reader = threading.Thread(
            target=self._read_process_output, args=(self.process,), daemon=True
        )
        reader.start()

    def stop_server(self) -> None:
        if self.process is None or self.process.poll() is not None:
            self.process = None
            self._set_status("Server stopped", running=False, clients=0)
            return
        self._append_log("Stopping server...\n")
        proc = self.process
        self.process = None
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        self._set_status("Server stopped", running=False, clients=0)
        self._append_log("Server stopped.\n")

    def open_app(self) -> None:
        webbrowser.open(self.local_url)

    def open_docs(self) -> None:
        if self.settings.dev:
            webbrowser.open(self.docs_url)

    def _poll_queue_and_log(self) -> None:
        if self._closing:
            return
        # Drain subprocess output queue.
        drained = []
        while True:
            try:
                drained.append(self._msg_queue.get_nowait())
            except queue.Empty:
                break
        if drained:
            self._append_log("".join(drained))

        # Tail new bytes appended to server.log.
        if self.log_path.exists():
            try:
                size = self.log_path.stat().st_size
                if size < self._log_offset:
                    self._log_offset = 0
                if size > self._log_offset:
                    with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(self._log_offset)
                        chunk = fh.read()
                        self._log_offset = fh.tell()
                    if chunk:
                        self._append_log(chunk)
            except OSError:
                pass

        self.root.after(POLL_INTERVAL_MS, self._poll_queue_and_log)

    def _poll_health(self) -> None:
        if self._closing:
            return

        def _check() -> None:
            running = False
            clients = 0
            try:
                with urlopen(self.status_url, timeout=HEALTH_CHECK_TIMEOUT_SEC) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        running = data.get("status") == "ok"
                        clients = int(data.get("connected_clients") or 0)
            except (URLError, OSError, ValueError):
                running = False

            if self._closing:
                return

            def _apply() -> None:
                if self._closing:
                    return
                if running:
                    self._set_status("Server is running", running=True, clients=clients)
                elif self.process is not None and self.process.poll() is None:
                    self._set_status("Server is starting...", running=False, clients=0)
                else:
                    self._set_status("Server stopped", running=False, clients=0)

            self.root.after(0, _apply)

        threading.Thread(target=_check, daemon=True).start()
        self.root.after(2000, self._poll_health)

    def _on_close(self) -> None:
        self._closing = True
        self.stop_server()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    ServerControlWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
