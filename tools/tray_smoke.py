#!/usr/bin/env python3
"""End-to-end check for the tray, tray menu, close-to-tray and login options.

Starts the real app hidden in the tray, verifies the StatusNotifier menu, then
drives its Open, Open Host in browser, Restart background host and Stop
background host items.  A fake ``systemctl`` keeps the user's real systemd
configuration untouched.  Finally it opens the Desktop Integration dialog and
toggles the login entry and the tray preference.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/tray_smoke.py
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")

from gi.repository import GLib, Gtk  # noqa: E402
from gi.repository import Gio  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop import attention, autostart, presence, service_manage  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402


class TraySmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-tray-smoke-")
        base = Path(self.tmp.name)
        self.config_home = base / "config"
        self.runtime = base / "runtime"
        self.fakebin = base / "fakebin"
        state_dir = self.config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            json.dumps(
                {
                    "setup_complete": True,
                    "tray_enabled": True,
                    "close_to_tray": True,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self.runtime.mkdir()
        self.fakebin.mkdir()
        self.log = base / "systemctl.log"
        self.active_marker = base / "service.active"
        self.enabled_marker = base / "service.enabled"
        self.state = self.runtime / "host.json"
        self.unit = self.config_home / "systemd" / "user" / "dsh-desktop-host.service"
        self.launcher = base / "dsh-desktop-host"
        self.launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.launcher.chmod(self.launcher.stat().st_mode | stat.S_IXUSR)

        self.original_env = {
            key: os.environ.get(key)
            for key in (
                "XDG_CONFIG_HOME",
                "XDG_RUNTIME_DIR",
                "DSH_DESKTOP_RUNTIME_DIR",
                "PATH",
                "FAKE_SYSTEMCTL_LOG",
                "FAKE_SYSTEMCTL_ACTIVE",
                "FAKE_SYSTEMCTL_ENABLED",
                "FAKE_HOST_STATE",
            )
        }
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
        env = {
            "XDG_CONFIG_HOME": str(self.config_home),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "DSH_DESKTOP_RUNTIME_DIR": str(self.runtime),
            "PATH": f"{self.fakebin}:{os.environ.get('PATH', '')}",
            "FAKE_SYSTEMCTL_LOG": str(self.log),
            "FAKE_SYSTEMCTL_ACTIVE": str(self.active_marker),
            "FAKE_SYSTEMCTL_ENABLED": str(self.enabled_marker),
            "FAKE_HOST_STATE": str(self.state),
        }
        os.environ.update(env)
        self.unit_installed = service_manage.install_unit(str(self.launcher))

        self.original_save_uri = appmod._save_uri
        self.browser_calls: list[str] = []
        appmod._save_uri = self._fake_save_uri
        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.app = appmod.HarnessApplication(
            parse_args(
                [
                    "--minimized",
                    "--cwd",
                    "/tmp",
                    "--port",
                    "0",
                    "--no-background",
                ]
            )
        )
        self.notifications: list[tuple[str, str, str]] = []
        self.original_notify = self.app._notify_desktop

        def record_notify(identifier, title, body, *, focus=True):
            self.notifications.append((identifier, title, body))
            return self.original_notify(identifier, title, body, focus=focus)

        self.app._notify_desktop = record_notify

        self.window = None
        self.dialog = None
        self.phase = "wait_ready"
        self.failed = False
        self.done = False

    # ----------------------------------------------------------------- utils
    def _say(self, message: str) -> None:
        print(f"[tray-smoke] {message}", flush=True)

    def _check(self, condition: bool, label: str) -> None:
        self._say(f"{'ok  ' if condition else 'FAIL'} {label}")
        if not condition:
            self.failed = True

    def _fake_save_uri(self, uri, parent=None):
        self.browser_calls.append(uri)
        return True

    def _menu_item(self, label: str):
        for child in self.window._tray.menu.get_children():
            if isinstance(child, Gtk.SeparatorMenuItem):
                continue
            if child.get_label() == label:
                return child
        return None

    def _activate_menu(self, label: str) -> None:
        item = self._menu_item(label)
        self._check(item is not None, f"tray menu has {label!r}")
        if item is not None:
            item.emit("activate")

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
        appmod._save_uri = self.original_save_uri
        for key, value in self.original_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _calls(self) -> str:
        try:
            return self.log.read_text(encoding="utf-8")
        except OSError:
            return ""

    def _registered_items(self) -> list[str]:
        try:
            connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            result = connection.call_sync(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.freedesktop.DBus.Properties",
                "Get",
                GLib.Variant(
                    "(ss)",
                    (
                        "org.kde.StatusNotifierWatcher",
                        "RegisteredStatusNotifierItems",
                    ),
                ),
                GLib.VariantType.new("(v)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            return list(result.unpack()[0])
        except Exception:
            return []

    def _connection_pid(self, bus: str) -> int | None:
        try:
            connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            result = connection.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                GLib.Variant("(s)", (bus,)),
                GLib.VariantType.new("(u)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            return int(result.unpack()[0])
        except Exception:
            return None

    def _tray_item(self) -> str | None:
        for item in self._registered_items():
            bus, _, _object_path = item.partition("/")
            if bus and self._connection_pid(bus) == os.getpid():
                return item
        return None

    def _tray_icon_name(self) -> str:
        window = self.window
        if window is None or window._tray is None:
            return ""
        try:
            return str(window._tray.indicator.get_icon() or "")
        except Exception:
            return ""

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(250, self._poll)
        GLib.timeout_add_seconds(90, self._timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
        self._check(
            not presence.shell_presence_path().exists(),
            "shell presence marker removed on shutdown",
        )
        self._check(
            not presence.app_presence_path().exists(),
            "app lifetime marker removed on shutdown",
        )
        self._check(
            not attention.has_attention(),
            "attention marker removed on shutdown",
        )
        self._restore()
        if self.failed or code != 0:
            print("[tray-smoke] FAILED", flush=True)
            return 1
        print("[tray-smoke] PASS", flush=True)
        return 0

    def _poll(self):
        if self.done:
            return False
        window = self.app.window
        if window is None:
            return True
        self.window = window

        if self.phase == "wait_ready":
            if window.stack.get_visible_child_name() == "error":
                self._check(
                    False,
                    f"app error page: {window.error_title.get_text()}: "
                    f"{window.error_message.get_text()}",
                )
                self._finish()
                return False
            if window._tray is not None and not window.get_visible():
                if self._tray_item() is None:
                    return True
                self._check(True, "tray indicator created")
                if window._tray is None:
                    self._say(f"reason: {window._tray_reason!r}")
                    self._finish()
                    return False
                self._check(
                    window._tray.backend in {"AppIndicator3", "AyatanaAppIndicator3"},
                    f"using a StatusNotifier backend ({window._tray.backend})",
                )
                self._check(
                    self._tray_item() is not None,
                    "tray item is registered with the StatusNotifier watcher",
                )
                self._check(
                    not window.get_visible(),
                    "--minimized started with the window hidden in the tray",
                )
                self._check(
                    not presence.shell_presence_path().exists(),
                    "hidden tray window does not claim the shell-presence marker",
                )
                self._check(
                    window._state.close_to_tray,
                    "close-to-tray preference is active",
                )
                self._check(
                    presence.app_presence_path().exists(),
                    "app lifetime marker is published while hidden",
                )
                self._check(
                    self.unit_installed.is_file(),
                    "fake background unit was installed for the tray actions",
                )
                self.phase = "wait_normal_icon"
            return True

        if self.phase == "wait_normal_icon":
            icon = self._tray_icon_name()
            if not icon:
                return True
            self._check(
                icon.endswith("tray-icon-256.png"),
                "tray icon is using the normal asset",
            )
            attention.mark_attention()
            self.phase = "wait_attention"
            return True

        if self.phase == "wait_attention":
            if (
                window._tray is not None
                and window._tray.attention
                and self._tray_icon_name().endswith("tray-icon-256-attention.png")
            ):
                self._check(True, "attention marker switches the tray icon")
                self._check(True, "tray icon switches to the attention asset")
                self._check(
                    attention.has_attention(),
                    "attention marker stays until the window opens",
                )
                self.phase = "wait_open"
                self._activate_menu("Open")
            return True

        if self.phase == "wait_open":
            if window.stack.get_visible_child_name() == "error":
                self._check(
                    False,
                    f"app error page: {window.error_title.get_text()}: "
                    f"{window.error_message.get_text()}",
                )
                self._finish()
                return False
            if (
                window.get_visible()
                and window.stack.get_visible_child_name() == "web"
                and not window._starting
                and self._tray_icon_name().endswith("tray-icon-256.png")
            ):
                self._check(True, "tray Open shows the window and the UI loads")
                self._check(
                    presence.shell_presence_path().exists(),
                    "showing the window publishes the shell-presence marker",
                )
                self._check(
                    not window._tray.attention,
                    "opening the window clears the tray attention",
                )
                self._check(
                    not attention.has_attention(),
                    "opening the window removes the attention marker",
                )
                self._check(True, "opening the window restores the normal tray icon")
                self.phase = "wait_browser"
                self._activate_menu("Open Host in browser")
            return True

        if self.phase == "wait_browser":
            if self.browser_calls:
                self._check(
                    any("token=" in uri for uri in self.browser_calls),
                    "tray Open Host in browser hands the tokenized URL to the desktop",
                )
                self.phase = "wait_closed_to_tray"
                window.close()
            return True

        if self.phase == "wait_closed_to_tray":
            if not window.get_visible() and self.app.window is window:
                self._check(True, "closing the window hides it when close-to-tray is on")
                self._check(
                    not presence.shell_presence_path().exists(),
                    "hiding to the tray releases the shell-presence marker",
                )
                self.phase = "wait_reopened"
                self._activate_menu("Open")
            return True

        if self.phase == "wait_reopened":
            if window.get_visible():
                self._check(True, "tray Open brings a hidden window back")
                self._check(
                    presence.shell_presence_path().exists(),
                    "the reopened window claims the shell-presence marker again",
                )
                self.phase = "wait_restarted"
                self._activate_menu("Restart background host")
            return True

        if self.phase == "wait_restarted":
            if "restart dsh-desktop-host.service" in self._calls():
                self._check(True, "tray Restart background host invokes systemctl restart")
                self.phase = "wait_stopped"
                self._activate_menu("Stop background host")
            return True

        if self.phase == "wait_stopped":
            if "stop dsh-desktop-host.service" in self._calls():
                self._check(True, "tray Stop background host invokes systemctl stop")
                self.dialog = appmod.DesktopIntegrationDialog(window)
                self.dialog.start_check.set_active(True)
                self.phase = "wait_autostart_on"
            return True

        if self.phase == "wait_autostart_on":
            if autostart.is_autostart_installed():
                text = autostart.autostart_path().read_text(encoding="utf-8")
                self._check(
                    "--minimized" in text,
                    "Desktop Integration wrote a per-user --minimized autostart entry",
                )
                self.dialog.start_check.set_active(False)
                self.phase = "wait_autostart_off"
            return True

        if self.phase == "wait_autostart_off":
            if not autostart.is_autostart_installed():
                self._check(True, "turning start-at-login off removes the autostart entry")
                self.dialog.tray_check.set_active(False)
                self.phase = "wait_tray_off"
            return True

        if self.phase == "wait_tray_off":
            if window._tray is None:
                self._check(True, "turning the tray preference off closes the indicator")
                self.dialog.destroy()
                self._finish()
            return True
        return True


if __name__ == "__main__":
    raise SystemExit(TraySmoke().run())
