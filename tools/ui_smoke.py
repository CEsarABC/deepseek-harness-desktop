#!/usr/bin/env python3
"""End-to-end smoke checks for DeepSeek Harness Desktop.

This drives the real GTK window and a real managed DSH Host.  It checks the
things a wrapper typically breaks: the Web UI loading, native find/zoom,
window.open() popup views and the external-browser handoff.  The handoff is
stubbed so the test never opens a browser tab.

Run from a graphical session (or via Xvfb/XWayland):

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/ui_smoke.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")

from gi.repository import GLib  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402


class UiSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-ui-smoke-")
        config_home = Path(self.tmp.name) / "config"
        runtime = Path(self.tmp.name) / "runtime"
        runtime.mkdir()
        state_dir = config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            json.dumps({"setup_complete": True}) + "\n", encoding="utf-8"
        )
        self.original_config_home = os.environ.get("XDG_CONFIG_HOME")
        self.original_runtime_env = {
            key: os.environ.get(key)
            for key in ("XDG_RUNTIME_DIR", "DSH_DESKTOP_RUNTIME_DIR")
        }
        os.environ["XDG_CONFIG_HOME"] = str(config_home)
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
        os.environ["DSH_DESKTOP_RUNTIME_DIR"] = str(runtime)
        # Keep this smoke independent from a desktop app that may already be
        # running for the user (single-instance Gtk.Application otherwise
        # forwards the launch and exits immediately).
        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.app = appmod.HarnessApplication(
            parse_args(["--cwd", "/tmp", "--no-background", "--port", "0"])
        )
        self.window = None
        self.started = False
        self.done = False
        self.failed = False
        self.host_pid = None
        self.external_calls: list[str] = []
        self.original_save_uri = appmod._save_uri
        appmod._save_uri = self._fake_save_uri

    # ----------------------------------------------------------------- utils
    def _fake_save_uri(self, uri, parent=None):
        self.external_calls.append(uri)
        return True

    def _say(self, message: str) -> None:
        print(f"[ui-smoke] {message}", flush=True)

    def _check(self, condition: bool, label: str) -> None:
        if condition:
            self._say(f"ok   {label}")
        else:
            self.failed = True
            self._say(f"FAIL {label}")

    def _quit_soon(self) -> None:
        if self.done:
            return
        self.done = True
        self._say("quitting")
        GLib.timeout_add(300, self._do_quit)

    def _do_quit(self):
        self.app.quit()
        return False

    def _eval(self, code: str, callback) -> None:
        if self.window is None:
            self._check(False, "window disappeared")
            return

        def finished(view, result, _data=None):
            try:
                value = view.evaluate_javascript_finish(result)
                text = value.to_string() if value is not None else None
            except Exception as exc:  # noqa: BLE001
                self._check(False, f"JavaScript evaluation failed: {exc!r}")
                self._quit_soon()
                return
            callback(text)

        self.window.webview.evaluate_javascript(code, -1, None, None, None, finished, None)

    def _later(self, seconds: float, callback) -> None:
        GLib.timeout_add(int(seconds * 1000), callback)

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(250, self._wait_ready)
        GLib.timeout_add_seconds(75, self._global_timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
        appmod._save_uri = self.original_save_uri
        if self.original_config_home is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.original_config_home
        for key, value in self.original_runtime_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()
        self._check_finished()
        if self.failed or code != 0:
            print("[ui-smoke] FAILED", flush=True)
            return 1
        print("[ui-smoke] PASS", flush=True)
        return 0

    def _global_timeout(self):
        if not self.done:
            self._check(False, "global timeout waiting for the UI")
            self._quit_soon()
        return False

    def _wait_ready(self):
        if self.done:
            return False
        self.window = self.app.window
        if self.window is None:
            return True
        page = self.window.stack.get_visible_child_name()
        if page == "error":
            title = self.window.error_title.get_text()
            message = self.window.error_message.get_text()
            self._check(False, f"harness showed its error page: {title}: {message}")
            self._say(self.window._diagnostics())
            self._quit_soon()
            return False
        if page != "web" or self.window._starting:
            return True
        if not self.started:
            self.started = True
            self._later(2, self._check_page)
        return False

    def _check_page(self):
        self._eval(
            "JSON.stringify({title:document.title, text:(document.body.innerText||'').slice(0,2000), href:location.href})",
            self._on_page,
        )
        return False

    def _on_page(self, value: str | None) -> None:
        try:
            data = json.loads(value or "{}")
        except ValueError:
            data = {}
        self._check("DeepSeek Harness" in str(data.get("title")), f"Web UI title ({data.get('title')!r})")
        text = str(data.get("text", ""))
        self._check("New Session" in text or "Into the Unknown" in text, "Web UI content rendered")
        self._check(str(data.get("href", "")).startswith("http"), "Web UI URL is local HTTP")
        self._say("find test")
        self.window._action_find()
        self.window.search_entry.set_text("New Session")
        self._later(0.8, self._check_find)

    def _check_find(self) -> None:
        label = self.window.find_count.get_text()
        self._check(bool(label) and "No matches" not in label, f"find reports matches ({label!r})")
        self.window._on_find_next()
        self.window._on_find_previous()
        self.window._close_find(focus=True)
        self._check(not self.window.find_revealer.get_reveal_child(), "find bar closed")

        self.window._set_zoom(1.1)
        self._check(abs(self.window.webview.get_zoom_level() - 1.1) < 0.01, "zoom applied")
        self.window._set_zoom(1.0)

        # window.open() is normally a user gesture. Tell WebKit to allow this
        # scripted one so the popup path can be automated.
        self.window.webview.get_settings().set_property(
            "javascript-can-open-windows-automatically", True
        )
        self._eval(
            "window.__dshSmokePopup = window.open('about:blank', '_blank');"
            "if (window.__dshSmokePopup) {"
            "  window.__dshSmokePopup.document.write('<h1>popup smoke</h1>');"
            "  window.__dshSmokePopup.document.close();"
            "}"
            "String(Boolean(window.__dshSmokePopup))",
            self._on_popup_opened,
        )

    def _on_popup_opened(self, value: str | None) -> None:
        self._check(value == "true", "scripted window.open() returned a window")
        self._later(0.7, self._check_popup_open)

    def _check_popup_open(self) -> None:
        self._check(len(self.window._popups) == 1, "local popup is an in-app window")
        self._eval(
            "window.__dshSmokePopup.close(); 'ok'",
            lambda _value: self._later(0.7, self._check_popup_closed),
        )

    def _check_popup_closed(self) -> None:
        self._check(len(self.window._popups) == 0, "window.close() closes the popup")
        # This is the shape of DSH's browser-account sign-in: a preopened blank
        # popup is navigated to an external authorization page.
        self.external_calls.clear()
        self._eval(
            "window.__dshSmokeAuth = window.open('about:blank', '_blank');"
            "if (window.__dshSmokeAuth) {"
            "  window.__dshSmokeAuth.location.replace('https://example.test/dsh-auth');"
            "}"
            "'requested'",
            lambda _value: self._later(1.0, self._check_auth_handoff),
        )

    def _check_auth_handoff(self) -> None:
        self._check(
            len(self.window._popups) == 0,
            "external navigation closes the blank in-app popup",
        )
        self._check(
            "https://example.test/dsh-auth" in self.external_calls,
            "authorization URL is handed to the external browser",
        )
        self._eval(
            "String(window.open('https://example.test/direct-link', '_blank'))",
            lambda value: self._check_direct_external(value),
        )

    def _check_direct_external(self, value: str | None) -> None:
        self._check(value == "null", "external window.open() does not create a popup")
        self._check(
            "https://example.test/direct-link" in self.external_calls,
            "external window.open() is handed to the browser",
        )
        self.window.webview.get_settings().set_property(
            "javascript-can-open-windows-automatically", False
        )
        self.host_pid = self.window._host.pid if self.window._host else None
        self._check(self.host_pid is not None, "managed host has a PID")
        self._quit_soon()

    def _check_finished(self) -> None:
        if self.host_pid is not None:
            deadline = time.time() + 3
            while time.time() < deadline:
                try:
                    os.kill(self.host_pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                self.failed = True
                self._say("FAIL managed host process outlived the desktop app")
                return
            self._say("ok   managed host process stopped with the app")


if __name__ == "__main__":
    raise SystemExit(UiSmoke().run())
