from __future__ import annotations

import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop import service_manage
from dsh_desktop.service_state import service_lock, write_state


class ServiceManageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.home = self.tmp_path / "home"
        self.config = self.tmp_path / "config"
        self.runtime = self.tmp_path / "runtime"
        self.fakebin = self.tmp_path / "fakebin"
        for path in (self.home, self.config, self.runtime, self.fakebin):
            path.mkdir(parents=True)
        self.log = self.tmp_path / "systemctl.log"
        self.active_marker = self.tmp_path / "service.active"
        self.enabled_marker = self.tmp_path / "service.enabled"
        self.state = self.runtime / "host.json"

        self.executable = self.tmp_path / "dsh-desktop-host"
        self.executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.executable.chmod(self.executable.stat().st_mode | stat.S_IXUSR)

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

        env = os.environ.copy()
        env.update(
            {
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.config),
                "XDG_RUNTIME_DIR": str(self.runtime),
                "DSH_DESKTOP_RUNTIME_DIR": str(self.runtime),
                "PATH": f"{self.fakebin}:{env.get('PATH', '')}",
                "FAKE_SYSTEMCTL_LOG": str(self.log),
                "FAKE_SYSTEMCTL_ACTIVE": str(self.active_marker),
                "FAKE_SYSTEMCTL_ENABLED": str(self.enabled_marker),
                "FAKE_HOST_STATE": str(self.state),
            }
        )
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _calls(self) -> str:
        try:
            return self.log.read_text(encoding="utf-8")
        except OSError:
            return ""

    def _unit_file(self) -> Path:
        return self.config / "systemd" / "user" / "dsh-desktop-host.service"

    def test_render_unit_preserves_template_and_escapes_specifiers(self):
        template = 'ExecStart="@EXEC@"\nWorkingDirectory=%h\n'
        rendered = service_manage.render_unit(
            "/opt/My%App$Bin/dsh-desktop-host", template
        )
        self.assertIn('ExecStart="/opt/My%%App$$Bin/dsh-desktop-host"', rendered)
        self.assertIn("WorkingDirectory=%h", rendered)
        for value in ("relative/path", "/tmp/bad\npath", '/tmp/bad"path'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                service_manage.render_unit(value, template)
        with self.assertRaises(ValueError):
            service_manage.render_unit("/opt/dsh-desktop-host", "no placeholder")

    def test_install_unit_writes_user_unit(self):
        destination = service_manage.install_unit(str(self.executable))
        self.assertEqual(destination, self._unit_file())
        self.assertTrue(destination.is_file())
        self.assertEqual(destination.stat().st_mode & 0o777, 0o644)
        text = destination.read_text(encoding="utf-8")
        self.assertIn("[Unit]", text)
        self.assertIn(f'ExecStart="{self.executable}"', text)
        self.assertIn("--port 3088 --profile web --cwd %h", text)

    def test_enable_restart_disable_flow(self):
        status = service_manage.service_status()
        self.assertFalse(status.installed)
        self.assertEqual(status.state, "not-installed")
        self.assertEqual(status.label, "Not installed")

        enabled = service_manage.enable_service(str(self.executable), wait_seconds=2)
        self.assertTrue(enabled.ok, enabled.message)
        self.assertTrue(enabled.status.active)
        self.assertTrue(enabled.status.enabled)
        self.assertEqual(enabled.status.state, "active")
        self.assertEqual(enabled.status.port, 3088)
        self.assertEqual(enabled.status.label, "Active on port 3088")
        self.assertTrue(self._unit_file().is_file())
        self.assertTrue(self.state.is_file())
        calls = self._calls()
        self.assertIn("daemon-reload", calls)
        self.assertIn("enable dsh-desktop-host.service", calls)
        self.assertIn("start dsh-desktop-host.service", calls)

        restarted = service_manage.restart_service(wait_seconds=2)
        self.assertTrue(restarted.ok, restarted.message)
        self.assertIn("restart dsh-desktop-host.service", self._calls())

        stopped = service_manage.stop_service(wait_seconds=2)
        self.assertTrue(stopped.ok, stopped.message)
        self.assertFalse(stopped.status.active)
        self.assertTrue(stopped.status.enabled)
        self.assertEqual(stopped.status.label, "Installed, stopped")
        self.assertIn("stop dsh-desktop-host.service", self._calls())

        disabled = service_manage.disable_service(wait_seconds=2)
        self.assertTrue(disabled.ok, disabled.message)
        self.assertFalse(disabled.status.active)
        self.assertFalse(disabled.status.enabled)
        self.assertEqual(disabled.status.state, "stopped")
        self.assertEqual(disabled.status.label, "Installed, stopped")
        self.assertIn("disable --now dsh-desktop-host.service", self._calls())

    def test_enable_already_active_without_restart_keeps_the_host(self):
        first = service_manage.enable_service(str(self.executable), wait_seconds=2)
        self.assertTrue(first.ok, first.message)
        self.log.write_text("", encoding="utf-8")
        second = service_manage.enable_service(
            str(self.executable), wait_seconds=2, restart_if_active=False
        )
        self.assertTrue(second.ok, second.message)
        calls = self._calls()
        self.assertNotIn("start dsh-desktop-host.service", calls)
        self.assertNotIn("restart dsh-desktop-host.service", calls)

    def test_enable_restarts_an_active_service_by_default(self):
        first = service_manage.enable_service(str(self.executable), wait_seconds=2)
        self.assertTrue(first.ok, first.message)
        self.log.write_text("", encoding="utf-8")
        second = service_manage.enable_service(str(self.executable), wait_seconds=2)
        self.assertTrue(second.ok, second.message)
        self.assertIn("restart dsh-desktop-host.service", self._calls())

    def test_missing_systemctl_installs_unit_and_reports(self):
        with mock.patch.object(service_manage.shutil, "which", return_value=None):
            result = service_manage.enable_service(str(self.executable), wait_seconds=1)
        self.assertFalse(result.ok)
        self.assertIn("systemctl was not found", result.message)
        self.assertTrue(self._unit_file().is_file())
        self.assertFalse(result.status.systemd_available)
        self.assertEqual(result.status.state, "unavailable")
        self.assertIn("unavailable", result.status.label)

    def test_unmanaged_background_host_is_not_taken_over(self):
        url = "http://127.0.0.1:3088/?token=external-secret"
        with service_lock():
            write_state(url, 3088, profile="web", dsh_home="/tmp/dsh-home")
            result = service_manage.enable_service(str(self.executable), wait_seconds=1)
        self.assertFalse(result.ok)
        self.assertIn("not managed by dsh-desktop-host.service", result.message)
        self.assertNotIn("start dsh-desktop-host.service", self._calls())
        self.assertNotIn("restart dsh-desktop-host.service", self._calls())
        self.assertEqual(result.status.external_host, True)
        self.assertEqual(result.status.state, "external")

    def test_status_labels(self):
        cases = [
            (
                service_manage.ServiceStatus(False, True, False, False),
                "not-installed",
                "Not installed",
            ),
            (
                service_manage.ServiceStatus(True, False, False, False),
                "unavailable",
                "Installed; user systemd is unavailable",
            ),
            (
                service_manage.ServiceStatus(True, True, True, True, port=3088),
                "active",
                "Active on port 3088",
            ),
            (
                service_manage.ServiceStatus(True, True, True, True),
                "starting",
                "Active; waiting for the Host URL",
            ),
            (
                service_manage.ServiceStatus(True, True, False, False, external_host=True),
                "external",
                "Installed, stopped; another background host is running",
            ),
            (
                service_manage.ServiceStatus(True, True, False, False),
                "stopped",
                "Installed, stopped",
            ),
        ]
        for status, state, label in cases:
            with self.subTest(state=state):
                self.assertEqual(status.state, state)
                self.assertEqual(status.label, label)


if __name__ == "__main__":
    unittest.main()
