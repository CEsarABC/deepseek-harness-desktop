#!/usr/bin/env python3
"""End-to-end check for the optional background DSH host.

It starts the real ``dsh-desktop-host`` wrapper with a temporary runtime
directory, waits for its published launch URL, launches the real desktop app
through the normal auto-detect path, checks that the app is attached to the
background host without owning a DSH process, quits the app, and verifies that
the background host survives.  Finally it stops the background host and checks
that its runtime state is removed.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/background_host_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gi.repository import GLib  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop.app import HarnessApplication  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402
from dsh_desktop.service_state import active_service  # noqa: E402


class BackgroundSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-background-smoke-")
        self.runtime = Path(self.tmp.name) / "run" / "dsh-desktop"
        self.config_home = Path(self.tmp.name) / "config"
        state_dir = self.config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            json.dumps({"setup_complete": True}) + "\n", encoding="utf-8"
        )
        self.original_config_home = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = str(self.config_home)
        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.stdout_file = Path(self.tmp.name) / "service.stdout"
        self.stderr_file = Path(self.tmp.name) / "service.stderr"
        self.service = None
        self.app = None
        self.window = None
        self.page_ready = False
        self.done = False
        self.failed = False
        self.app_rc = 0
        self.original_runtime_override = os.environ.get("DSH_DESKTOP_RUNTIME_DIR")

    # ----------------------------------------------------------------- utils
    def _say(self, message: str) -> None:
        print(f"[background-smoke] {message}", flush=True)

    def _check(self, condition: bool, label: str) -> None:
        self._say(f"{'ok  ' if condition else 'FAIL'} {label}")
        if not condition:
            self.failed = True

    def _logs(self) -> str:
        try:
            return (
                f"stdout={self.stdout_file.read_text(errors='replace')!r} "
                f"stderr={self.stderr_file.read_text(errors='replace')!r}"
            )
        except OSError:
            return ""

    def _start_service(self) -> bool:
        os.environ["DSH_DESKTOP_RUNTIME_DIR"] = str(self.runtime)
        with open(self.stdout_file, "wb") as stdout, open(self.stderr_file, "wb") as stderr:
            self.service = subprocess.Popen(
                [
                    str(ROOT / "bin" / "dsh-desktop-host"),
                    "--port",
                    "0",
                    "--cwd",
                    "/tmp",
                    "--startup-timeout",
                    "30",
                ],
                cwd="/tmp",
                env=os.environ.copy(),
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
        deadline = time.time() + 45
        while time.time() < deadline:
            state = active_service()
            if state is not None:
                self._check(
                    self.service.poll() is None,
                    "background service is running and its launch URL is published",
                )
                self._check(
                    state.service_pid == self.service.pid,
                    "published state belongs to this service process",
                )
                return True
            if self.service.poll() is not None:
                break
            time.sleep(0.1)
        self._check(False, f"background host did not publish a URL ({self._logs()})")
        return False

    def _wait_for_web(self, window) -> None:
        page = window.stack.get_visible_child_name()
        if page == "error":
            self._check(
                False,
                f"desktop app showed an error instead of the background host: "
                f"{window.error_title.get_text()}: {window.error_message.get_text()}",
            )
            self._say(window._diagnostics())
            self._quit_app()
            return
        if page != "web" or window._starting:
            self._later(0.25, lambda: self._wait_for_web(window))
            return
        if not self.page_ready:
            self.page_ready = True
            self._later(1.5, self._check_ui)

    def _check_ui(self) -> None:
        window = self.window
        self._check(window._background_service, "desktop app auto-attached to the background host")
        self._check(
            window._host is not None and not window._host.managed,
            "desktop app does not own/manage a second DSH host",
        )
        self._check(window._host.pid is None, "desktop app has no managed DSH child process")
        self._check(
            window.header.get_subtitle() == "Background host",
            f"native status says Background host ({window.header.get_subtitle()!r})",
        )
        window.webview.evaluate_javascript(
            "JSON.stringify({title:document.title, text:(document.body.innerText||'').slice(0,800)})",
            -1,
            None,
            None,
            None,
            self._on_page,
            None,
        )

    def _on_page(self, view, result, _data=None):
        try:
            value = view.evaluate_javascript_finish(result)
            data = json.loads(value.to_string() if value is not None else "{}")
        except Exception as exc:  # noqa: BLE001
            self._check(False, f"could not evaluate the Web UI: {exc!r}")
            self._quit_app()
            return
        text = str(data.get("text", ""))
        self._check(
            "DeepSeek Harness" in str(data.get("title", "")),
            f"background host served the DSH Web UI ({data.get('title')!r})",
        )
        self._check("New Session" in text or "Into the Unknown" in text, "DSH page content rendered")
        # The service must not be stopped by closing the app window.
        self._later(0.5, self._quit_app)

    def _later(self, seconds: float, callback) -> None:
        GLib.timeout_add(int(seconds * 1000), callback)

    def _quit_app(self):
        if self.done:
            return False
        self.done = True
        GLib.timeout_add(300, self.app.quit)
        return False

    # -------------------------------------------------------------- lifecycle
    def run(self) -> int:
        try:
            if not self._start_service():
                self.failed = True
            else:
                app = HarnessApplication(parse_args(["--cwd", "/tmp"]))
                self.app = app
                GLib.timeout_add(250, self._poll_app)
                GLib.timeout_add_seconds(75, self._timeout)
                self.app_rc = int(app.run([sys.argv[0]]) or 0)
                self._check(self.app_rc == 0, "desktop app exited cleanly")
                self._check(
                    self.service.poll() is None,
                    "background host survived closing the desktop window",
                )
                state = active_service()
                self._check(state is not None, "background host still publishes its launch URL")
                if state is not None:
                    self._check(
                        state.service_pid == self.service.pid,
                        "background host state still belongs to the same service",
                    )
        finally:
            self._finish()
        if self.failed or self.app_rc != 0:
            print("[background-smoke] FAILED", flush=True)
            return 1
        print("[background-smoke] PASS", flush=True)
        return 0

    def _poll_app(self):
        if self.done:
            return False
        window = self.app.window if self.app is not None else None
        if window is None:
            return True
        self.window = window
        self._wait_for_web(window)
        return False

    def _timeout(self):
        if not self.done:
            self._check(False, "global timeout")
            self._quit_app()
        return False

    def _finish(self) -> None:
        if self.service is not None and self.service.poll() is None:
            try:
                self.service.terminate()
                self.service.wait(timeout=12)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.service.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.service.wait(timeout=5)
        if self.service is not None:
            self._check(
                active_service() is None,
                "background host shut down and removed its runtime state",
            )
        if self.original_runtime_override is None:
            os.environ.pop("DSH_DESKTOP_RUNTIME_DIR", None)
        else:
            os.environ["DSH_DESKTOP_RUNTIME_DIR"] = self.original_runtime_override
        if self.original_config_home is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.original_config_home
        self.tmp.cleanup()


if __name__ == "__main__":
    raise SystemExit(BackgroundSmoke().run())
