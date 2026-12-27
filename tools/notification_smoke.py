#!/usr/bin/env python3
"""End-to-end check for the shell's WebKit-to-native notification bridge.

Serves a tiny local page with the Web Notifications API, attaches the real app
to it, asks for permission, hides the window, creates a notification, and
verifies that the app turns it into a native Gio.Notification and sets the tray
attention marker.  It then simulates the native click and verifies that the
page's ``onclick`` ran, the window became visible and the attention marker was
cleared.  Finally it checks the per-window notification opt-out and the
shell-presence marker used by the background DSH plugin.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/notification_smoke.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")

from gi.repository import GLib  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop import attention, notify, presence  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Notification smoke</title></head>
<body>
<h1>Notification smoke</h1>
<script>
window.__notifyClickCount = 0;
window.__created = 0;
function fireNotification(title, body) {
  const notification = new Notification(title, { body });
  notification.onclick = () => { window.__notifyClickCount += 1; };
  window.__lastNotification = notification;
  window.__created += 1;
  return true;
}
</script>
</body></html>
"""


class PageHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class NotificationSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-notification-smoke-")
        base = Path(self.tmp.name)
        self.config_home = base / "config"
        self.runtime = base / "runtime"
        state_dir = self.config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            json.dumps({"setup_complete": True}) + "\n", encoding="utf-8"
        )
        self.original_env = {
            key: os.environ.get(key)
            for key in ("XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DSH_DESKTOP_RUNTIME_DIR")
        }
        os.environ["XDG_CONFIG_HOME"] = str(self.config_home)
        os.environ["XDG_RUNTIME_DIR"] = str(self.runtime)
        os.environ["DSH_DESKTOP_RUNTIME_DIR"] = str(self.runtime)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
        self.server_thread = threading.Thread(
            target=self.server.serve_forever, name="dsh-notify-smoke-http", daemon=True
        )
        self.server_thread.start()
        port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{port}/?token=smoke"

        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.app = appmod.HarnessApplication(
            parse_args(["--url", self.url, "--cwd", "/tmp", "--no-background"])
        )
        self.seen: list[tuple[str, str]] = []
        self.sent_ids: list[str] = []
        self.payloads: list[tuple[str, str]] = []
        self.original_show = self.app.show_web_notification
        self.original_send = self.app.send_notification
        self.original_payload = notify.notification_payload

        def record_payload(title, body):
            result = self.original_payload(title, body)
            self.payloads.append(result)
            return result

        notify.notification_payload = record_payload

        def record_show(notification):
            try:
                self.seen.append(
                    (notification.get_title() or "", notification.get_body() or "")
                )
            except Exception:
                pass
            return self.original_show(notification)

        def record_send(identifier, notification):
            self.sent_ids.append(identifier)
            return self.original_send(identifier, notification)

        self.app.show_web_notification = record_show
        self.app.send_notification = record_send
        self.window = None
        self.phase = "wait_web"
        self.click_key = ""
        self.failed = False
        self.done = False

    # ----------------------------------------------------------------- utils
    def _say(self, message: str) -> None:
        print(f"[notification-smoke] {message}", flush=True)

    def _check(self, condition: bool, label: str) -> None:
        self._say(f"{'ok  ' if condition else 'FAIL'} {label}")
        if not condition:
            self.failed = True

    def _finish(self) -> None:
        if self.done:
            return
        self.done = True
        GLib.timeout_add(300, self.app.quit)

    def _timeout(self):
        if not self.done:
            self._check(False, "global timeout")
            self._finish()
        return False

    def _restore(self) -> None:
        for key, value in self.original_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        notify.notification_payload = self.original_payload
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        self.tmp.cleanup()

    def _eval(self, code: str, callback) -> None:
        window = self.window
        if window is None:
            self._check(False, "window disappeared")
            self._finish()
            return

        def finished(view, result, _data=None):
            try:
                value = view.evaluate_javascript_finish(result)
                callback(value.to_string() if value is not None else None)
            except Exception as exc:  # noqa: BLE001
                self._check(False, f"JavaScript failed: {exc!r}")
                self._finish()

        window.webview.evaluate_javascript(code, -1, None, None, None, finished, None)

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(250, self._poll)
        GLib.timeout_add_seconds(60, self._timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
        presence_removed = not presence.shell_presence_path().exists()
        self._check(presence_removed, "shell presence marker is removed on shutdown")
        self._check(
            not presence.app_presence_path().exists(),
            "app lifetime marker is removed on shutdown",
        )
        self._check(
            not attention.has_attention(),
            "attention marker is removed on shutdown",
        )
        self._restore()
        if self.failed or code != 0:
            print("[notification-smoke] FAILED", flush=True)
            return 1
        print("[notification-smoke] PASS", flush=True)
        return 0

    def _poll(self):
        if self.done:
            return False
        window = self.app.window
        if window is None:
            return True
        self.window = window
        if self.phase == "wait_web":
            if window.stack.get_visible_child_name() == "error":
                self._check(
                    False,
                    f"app error page: {window.error_title.get_text()}: "
                    f"{window.error_message.get_text()}",
                )
                self._finish()
                return False
            if (
                window.stack.get_visible_child_name() == "web"
                and not window._starting
            ):
                self._check(
                    presence.shell_presence_path().exists(),
                    "shell presence marker is published while the app runs",
                )
                self.phase = "ask_permission"
                self._eval(
                    "Notification.requestPermission(); 'requested'",
                    self._permission_result,
                )
            return True

        if self.phase == "ask_permission":
            self._eval(
                "Notification.permission",
                self._wait_permission,
            )
            return True

        if self.phase == "fire":
            if window.get_visible():
                window.hide()
                return True
            self._eval(
                "fireNotification('Smoke title', 'Smoke body token=smoke-secret')",
                self._fire_result,
            )
            return True

        if self.phase == "wait_seen":
            if self.seen:
                title, _body = self.seen[0]
                self._check(title == "Smoke title", f"native title preserved ({title!r})")
                clean = self.payloads[-1] if self.payloads else ("", "")
                self._check(
                    "smoke-secret" not in clean[1],
                    "native body is redacted",
                )
                self._check(
                    any(identifier.startswith("dsh-web-") for identifier in self.sent_ids),
                    "a native Gio.Notification was sent",
                )
                self.click_key = next(iter(self.app._web_notifications), "")
                self._check(bool(self.click_key), "WebKit notification was kept for click")
                self._check(
                    attention.has_attention(),
                    "hidden-window notification sets the tray attention marker",
                )
                self.phase = "wait_click"
                GLib.timeout_add(
                    300,
                    lambda: self._activate_click(self.click_key) or False,
                )
            return True

        if self.phase == "wait_click":
            if self.click_key not in self.app._web_notifications:
                self._check(window.get_visible(), "native click focuses the window")
                self._eval(
                    "window.__notifyClickCount || 0",
                    self._on_click_count,
                )
            return True

        if self.phase == "wait_click_count":
            self.phase = "disable"
            self._check(
                not attention.has_attention(),
                "native click clears the tray attention marker",
            )
            window._state.notifications_enabled = False
            count = len(self.seen)
            self._optout_count = count
            self._eval(
                "fireNotification('Opt out', 'must not appear'); 'fired'",
                self._optout_result,
            )
            return True

        if self.phase == "wait_optout":
            if len(self.seen) == self._optout_count:
                self._check(True, "window-open notification opt-out suppresses the bridge")
                self._finish()
            return True
        return True

    def _permission_result(self, value: str | None) -> None:
        # The permission request runs asynchronously; the polling phase waits
        # for Notification.permission to settle.
        self.phase = "ask_permission"

    def _wait_permission(self, value: str | None) -> None:
        if value == "granted":
            self.phase = "fire"

    def _fire_result(self, _value: str | None) -> None:
        self.phase = "wait_seen"

    def _activate_click(self, key: str) -> bool:
        if not key:
            return False
        self.app.activate_action("notification-click", GLib.Variant("s", key))
        return False

    def _on_click_count(self, value: str | None) -> None:
        try:
            count = int(value or "0")
        except ValueError:
            count = 0
        self._check(count >= 1, "page notification onclick ran after native click")
        self.phase = "wait_click_count"
        self._eval(
            "window.__notifyClickCount || 0",
            lambda _value: None,
        )
        # Leave the page phase; the poll switches to the opt-out sequence.

    def _optout_result(self, _value: str | None) -> None:
        self.phase = "wait_optout"


if __name__ == "__main__":
    raise SystemExit(NotificationSmoke().run())
