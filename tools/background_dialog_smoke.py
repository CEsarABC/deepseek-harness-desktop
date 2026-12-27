#!/usr/bin/env python3
"""End-to-end check for the in-app background-host dialog.

Uses a fake ``systemctl`` and a throwaway config/runtime so the real user
systemd configuration is never touched.  Keeps the real app window and its
managed DSH host, opens the Background Host dialog, enables the unit, checks
that the unit/state were written and the dialog becomes active, then disables
it again.  It verifies the UI wiring; the systemd command sequences themselves
are covered by the unit tests with the same fake-systemctl model.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/background_dialog_smoke.py
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gi.repository import GLib  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402


class BackgroundDialogSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-background-dialog-smoke-")
        base = Path(self.tmp.name)
        self.config_home = base / "config"
        self.runtime = base / "runtime"
        self.fakebin = base / "fakebin"
        state_dir = self.config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            '{"setup_complete": true}\n', encoding="utf-8"
        )
        self.runtime.mkdir()
        self.fakebin.mkdir()
        self.log = base / "systemctl.log"
        self.active_marker = base / "service.active"
        self.enabled_marker = base / "service.enabled"
        self.state = self.runtime / "host.json"
        self.unit = self.config_home / "systemd" / "user" / "dsh-desktop-host.service"

        systemctl = self.fakebin / "systemctl"
        systemctl.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env bash
                printf '%s\\n' "$*" >> "$FAKE_SYSTEMCTL_LOG"
                case " $* " in
                  *" is-active --quiet dsh-desktop-host.service "*)
                      [ -f "$FAKE_SYSTEMCTL_ACTIVE" ] && exit 0 || exit 3 ;;
                  *" is-enabled dsh-desktop-host.service "*)
                      [ -f "$FAKE_SYSTEMCTL_ENABLED" ] && exit 0 || exit 1 ;;
                  *" enable dsh-desktop-host.service "*)
                      touch "$FAKE_SYSTEMCTL_ENABLED"; exit 0 ;;
                  *" disable --now dsh-desktop-host.service "*)
                      rm -f "$FAKE_SYSTEMCTL_ACTIVE" "$FAKE_SYSTEMCTL_ENABLED"; exit 0 ;;
                  *" start dsh-desktop-host.service "*|*" restart dsh-desktop-host.service "*)
                      touch "$FAKE_SYSTEMCTL_ACTIVE"
                      mkdir -p "$(dirname "$FAKE_HOST_STATE")"
                      printf '{"version":2,"url":"http://127.0.0.1:3088/?token=fake-token","port":3088,"profile":"web","dsh_home":"/tmp/fake-dsh-home","service_pid":1234,"started_at":1.0}\\n' > "$FAKE_HOST_STATE"
                      chmod 600 "$FAKE_HOST_STATE"
                      exit 0 ;;
                  *" stop dsh-desktop-host.service "*)
                      rm -f "$FAKE_SYSTEMCTL_ACTIVE"; exit 0 ;;
                  *" daemon-reload "*|*" show-environment "*)
                      exit 0 ;;
                esac
                exit 0
                """
            ),
            encoding="utf-8",
        )
        systemctl.chmod(systemctl.stat().st_mode | stat.S_IXUSR)

        self.env_updates = {
            "XDG_CONFIG_HOME": str(self.config_home),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "DSH_DESKTOP_RUNTIME_DIR": str(self.runtime),
            "PATH": f"{self.fakebin}:{os.environ.get('PATH', '')}",
            "FAKE_SYSTEMCTL_LOG": str(self.log),
            "FAKE_SYSTEMCTL_ACTIVE": str(self.active_marker),
            "FAKE_SYSTEMCTL_ENABLED": str(self.enabled_marker),
            "FAKE_HOST_STATE": str(self.state),
        }
        self.original_env = {key: os.environ.get(key) for key in self.env_updates}
        os.environ.update(self.env_updates)

        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.app = appmod.HarnessApplication(
            parse_args(["--cwd", "/tmp", "--port", "0", "--no-background"])
        )
        self.window = None
        self.dialog = None
        self.phase = "wait_web"
        self.failed = False
        self.done = False

    # ----------------------------------------------------------------- utils
    def _say(self, message: str) -> None:
        print(f"[background-dialog-smoke] {message}", flush=True)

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
        self.tmp.cleanup()

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(250, self._poll)
        GLib.timeout_add_seconds(90, self._timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
        self._restore()
        if self.failed or code != 0:
            print("[background-dialog-smoke] FAILED", flush=True)
            return 1
        print("[background-dialog-smoke] PASS", flush=True)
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
                    f"harness error: {window.error_title.get_text()}: "
                    f"{window.error_message.get_text()}",
                )
                self._finish()
                return False
            if window.stack.get_visible_child_name() == "web" and not window._starting:
                self._check(True, "app started its managed host")
                window._show_background_host()
                self.dialog = window._background_dialog
                self._check(self.dialog is not None, "background dialog opens")
                self.phase = "wait_status"
            return True

        dialog = self.dialog
        if dialog is None or dialog.closed:
            self._check(False, "background dialog disappeared")
            self._finish()
            return False

        if self.phase == "wait_status":
            if dialog._busy or dialog._status is None:
                return True
            self._check(
                dialog.status_label.get_text() == "Not installed",
                f"dialog reports the unit is not installed ({dialog.status_label.get_text()!r})",
            )
            self._check(dialog.enable_button.get_sensitive(), "Enable button is available")
            self._check(
                not dialog.disable_button.get_sensitive(),
                "Stop and Disable is disabled before installation",
            )
            self.phase = "wait_enable"
            dialog._start("enable")
            return True

        if self.phase == "wait_enable":
            if dialog._busy or dialog._status is None:
                return True
            self._check(self.unit.is_file(), "Enable wrote the user unit")
            self._check(self.state.is_file(), "Enable published a background host state")
            self._check(
                "enable dsh-desktop-host.service" in self.log.read_text(encoding="utf-8"),
                "Enable invoked systemctl enable",
            )
            self._check(
                "start dsh-desktop-host.service" in self.log.read_text(encoding="utf-8"),
                "Enable invoked systemctl start",
            )
            self._check(
                "enabled and ready" in dialog.result_label.get_text(),
                f"dialog reports the service ready ({dialog.result_label.get_text()!r})",
            )
            self._check(
                dialog._status is not None and dialog._status.active,
                "dialog status is active",
            )
            self.phase = "wait_disable"
            dialog._start("disable")
            return True

        if self.phase == "wait_disable":
            if dialog._busy or dialog._status is None:
                return True
            self._check(
                "stopped and disabled" in dialog.result_label.get_text(),
                f"dialog reports the service stopped ({dialog.result_label.get_text()!r})",
            )
            self._check(
                dialog._status.state == "stopped",
                f"dialog status is stopped ({dialog._status.state})",
            )
            self._check(
                "disable --now dsh-desktop-host.service"
                in self.log.read_text(encoding="utf-8"),
                "Disable invoked systemctl disable --now",
            )
            self._check(
                not dialog._status.active,
                "dialog status is no longer active",
            )
            self._finish()
            return False
        return True


if __name__ == "__main__":
    raise SystemExit(BackgroundDialogSmoke().run())
