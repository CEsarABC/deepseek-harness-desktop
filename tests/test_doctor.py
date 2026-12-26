from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dsh_desktop import doctor


class DistroHintTests(unittest.TestCase):
    def test_parse_os_release(self):
        values = doctor.parse_os_release(
            '# comment\nNAME="Fedora Linux"\nID=fedora\nID_LIKE="rhel fedora"\n'
        )
        self.assertEqual(values["NAME"], "Fedora Linux")
        self.assertEqual(values["ID"], "fedora")
        self.assertEqual(values["ID_LIKE"], "rhel fedora")

    def test_family_mapping(self):
        self.assertEqual(doctor.distro_family("fedora"), "fedora")
        self.assertEqual(doctor.distro_family("rhel"), "fedora")
        self.assertEqual(doctor.distro_family("ubuntu"), "debian")
        self.assertEqual(doctor.distro_family("pop", ["debian"]), "debian")
        self.assertEqual(doctor.distro_family("arch"), "arch")
        self.assertEqual(doctor.distro_family("opensuse-tumbleweed"), "suse")
        self.assertIsNone(doctor.distro_family("made-up-distro"))

    def test_install_commands_are_distro_specific(self):
        expected = {
            "fedora": "sudo dnf install python3-gobject gtk3 webkit2gtk4.1",
            "debian": "sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1",
            "arch": "sudo pacman -S python-gobject gtk3 webkit2gtk-4.1",
            "suse": (
                "sudo zypper install python3-gobject gtk3 libwebkit2gtk-4_1-0 "
                "typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1"
            ),
        }
        for identifier, command in expected.items():
            info = doctor.DistroInfo(
                id=identifier,
                name=identifier,
                family=doctor.distro_family(identifier),
            )
            self.assertEqual(doctor.install_command("gtk", info), command)
        self.assertIsNone(
            doctor.install_command(
                "gtk", doctor.DistroInfo(id="unknown", name="Unknown", family=None)
            )
        )

    def test_detect_distro_reads_os_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text(
                'PRETTY_NAME="Debian GNU/Linux 13"\nID=debian\n', encoding="utf-8"
            )
            info = doctor.detect_distro(path)
        self.assertEqual(info.id, "debian")
        self.assertEqual(info.family, "debian")
        self.assertEqual(info.label, "Debian GNU/Linux 13")

    def test_unreadable_os_release_uses_generic_hints(self):
        info = doctor.detect_distro("/definitely/not/here")
        self.assertIsNone(info.family)
        self.assertEqual(info.label, "unknown Linux distribution")


class CheckTests(unittest.TestCase):
    FEDORA = doctor.DistroInfo(id="fedora", name="Fedora", family="fedora")

    def test_python_version_check(self):
        self.assertEqual(doctor.check_python(self.FEDORA, version=(3, 10)).status, doctor.OK)
        failed = doctor.check_python(self.FEDORA, version=(3, 9))
        self.assertEqual(failed.status, doctor.FAIL)
        self.assertTrue(failed.required)
        self.assertIn("sudo dnf install python3", failed.fix or "")

    def test_gtk_check_uses_probe_and_distro_fix(self):
        passed = doctor.check_gtk(self.FEDORA, probe=lambda: (True, "importable"))
        self.assertEqual(passed.status, doctor.OK)
        failed = doctor.check_gtk(self.FEDORA, probe=lambda: (False, "ModuleNotFoundError"))
        self.assertEqual(failed.status, doctor.FAIL)
        self.assertIn("sudo dnf install python3-gobject gtk3 webkit2gtk4.1", failed.fix or "")
        self.assertIn("ModuleNotFoundError", failed.detail or "")

    def test_missing_dsh_prints_install_command(self):
        check = doctor.check_dsh(self.FEDORA, resolve=lambda _explicit: None)
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("npm install -g @deepseek-ai/dsh", check.fix or "")

    def test_dsh_version_output_is_redacted(self):
        check = doctor.check_dsh(
            self.FEDORA,
            resolve=lambda _explicit: "/opt/dsh",
            run=lambda *args, **kwargs: doctor.CommandResult(
                False, "failed at http://127.0.0.1:9/?token=supersecret token=another", 1
            ),
        )
        self.assertEqual(check.status, doctor.FAIL)
        rendered = repr(check)
        self.assertNotIn("supersecret", rendered)
        self.assertNotIn("another", rendered)
        self.assertIn("<redacted>", check.message + (check.detail or ""))

    def test_dsh_version_success_reports_version(self):
        check = doctor.check_dsh(
            self.FEDORA,
            "/opt/dsh",
            resolve=lambda _explicit: "/opt/dsh",
            run=lambda *args, **kwargs: doctor.CommandResult(True, "0.3.0-rc.4\n", 0),
        )
        self.assertEqual(check.status, doctor.OK)
        self.assertIn("0.3.0-rc.4", check.message)

    def test_node_missing_has_fix(self):
        check = doctor.check_node(
            self.FEDORA,
            resolve=lambda: None,
        )
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("sudo dnf install nodejs npm", check.fix or "")

    def test_node_success(self):
        check = doctor.check_node(
            self.FEDORA,
            resolve=lambda: "/usr/bin/node",
            run=lambda *args, **kwargs: doctor.CommandResult(True, "v24.24.0", 0),
        )
        self.assertEqual(check.status, doctor.OK)
        self.assertIn("v24.24.0", check.message)

    def test_systemd_is_only_a_warning(self):
        check = doctor.check_systemd(probe=lambda: (False, "no user manager"))
        self.assertEqual(check.status, doctor.WARN)
        self.assertFalse(check.required)
        report = doctor.DoctorReport(checks=(check,), distro=self.FEDORA)
        self.assertTrue(report.ok)
        self.assertEqual(report.exit_code, 0)

    def test_host_check_uses_ephemeral_port_and_stops(self):
        instances = []

        class FakeManager:
            def __init__(self, spec):
                self.spec = spec
                self.logs = "log line token=logsecret"
                self.started = False
                self.stopped = False
                instances.append(self)

            def start(self):
                self.started = True
                return "http://127.0.0.1:4567/?token=hostsecret"

            def stop(self):
                self.stopped = True

        check = doctor.check_host("web", manager_factory=FakeManager)
        self.assertEqual(instances[0].spec.port, 0)
        self.assertTrue(instances[0].started)
        self.assertTrue(instances[0].stopped)
        self.assertEqual(check.status, doctor.OK)
        self.assertIn("port 4567", check.message)
        self.assertNotIn("hostsecret", repr(check))
        self.assertNotIn("logsecret", repr(check))

    def test_failed_host_check_stops_and_redacts(self):
        instances = []

        class BrokenManager:
            def __init__(self, spec):
                self.spec = spec
                self.logs = "failure with token=logsecret"
                self.stopped = False
                instances.append(self)

            def start(self):
                raise RuntimeError("port busy: token=runsecret")

            def stop(self):
                self.stopped = True

        check = doctor.check_host("web", manager_factory=BrokenManager)
        self.assertEqual(check.status, doctor.FAIL)
        self.assertTrue(instances[0].stopped)
        rendered = repr(check)
        self.assertNotIn("runsecret", rendered)
        self.assertNotIn("logsecret", rendered)


class ReportTests(unittest.TestCase):
    DISTRO = doctor.DistroInfo(id="fedora", name="Fedora", family="fedora")

    def _report(self, *checks: doctor.CheckResult) -> doctor.DoctorReport:
        return doctor.DoctorReport(checks=tuple(checks), distro=self.DISTRO)

    def test_required_failure_controls_exit_code(self):
        ok = doctor.CheckResult("python", "Python", doctor.OK, True, "ok")
        warning = doctor.CheckResult("systemd", "systemd", doctor.WARN, False, "no")
        failure = doctor.CheckResult("dsh", "dsh", doctor.FAIL, True, "missing")
        self.assertEqual(self._report(ok, warning).exit_code, 0)
        self.assertEqual(self._report(ok, warning, failure).exit_code, 1)

    def test_text_is_one_check_per_line_and_redacts(self):
        failure = doctor.CheckResult(
            "dsh",
            "dsh",
            doctor.FAIL,
            True,
            "failed http://127.0.0.1:9/?token=supersecret",
            fix="run token=another",
            detail="token=detailsecret",
        )
        report = self._report(failure)
        text = doctor.format_text(report)
        self.assertNotIn("supersecret", text)
        self.assertNotIn("another", text)
        self.assertNotIn("detailsecret", text)
        self.assertIn("FAIL dsh", text)
        self.assertIn("Fix:", text)
        check_lines = [
            line
            for line in text.splitlines()
            if line.startswith(("PASS ", "FAIL ", "WARN "))
        ]
        self.assertEqual(len(check_lines), 1)

    def test_json_is_valid_redacted_and_carries_exit_code(self):
        failure = doctor.CheckResult(
            "dsh",
            "dsh",
            doctor.FAIL,
            True,
            "failed http://127.0.0.1:9/?token=supersecret",
            fix="run token=another",
            detail="token=detailsecret",
        )
        report = self._report(failure)
        raw = doctor.to_json(report)
        payload = json.loads(raw)
        self.assertEqual(payload["report"], "dsh-desktop-doctor")
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["exit_code"], 1)
        self.assertEqual(payload["summary"]["failed"], 1)
        for secret in ("supersecret", "another", "detailsecret"):
            self.assertNotIn(secret, raw)

    def test_failure_report_is_failed(self):
        report = doctor.failure_report("probe exploded")
        self.assertFalse(report.ok)
        self.assertEqual(report.exit_code, 1)
        self.assertIn("probe exploded", report.checks[0].message)

    def test_doctor_main_prints_text_or_json_with_exit_codes(self):
        passed = doctor.CheckResult("python", "Python", doctor.OK, True, "ok")
        failed = doctor.CheckResult(
            "dsh", "dsh", doctor.FAIL, True, "missing token=secret"
        )
        options = SimpleNamespace(
            profile="web",
            dsh=None,
            cwd=Path("/tmp"),
            startup_timeout=1.0,
            test_host=False,
            json=False,
        )
        with mock.patch.object(
            doctor, "run_checks", return_value=self._report(passed)
        ):
            output = StringIO()
            with redirect_stdout(output):
                code = doctor.main(options)
        self.assertEqual(code, 0)
        self.assertIn("PASS Python", output.getvalue())

        options.json = True
        with mock.patch.object(
            doctor, "run_checks", return_value=self._report(failed)
        ):
            output = StringIO()
            with redirect_stdout(output):
                code = doctor.main(options)
        self.assertEqual(code, 1)
        payload = json.loads(output.getvalue())
        self.assertFalse(payload["ok"])
        self.assertNotIn("secret", output.getvalue())

    def test_run_checks_can_skip_host_runtime_for_attach_mode(self):
        passed = doctor.CheckResult("stub", "Stub", doctor.OK, True, "ok")
        with mock.patch.object(doctor, "check_python", return_value=passed), mock.patch.object(
            doctor, "check_gtk", return_value=passed
        ), mock.patch.object(
            doctor, "check_systemd", return_value=passed
        ), mock.patch.object(
            doctor, "check_dsh", side_effect=AssertionError("must not run")
        ), mock.patch.object(
            doctor, "check_node", side_effect=AssertionError("must not run")
        ):
            report = doctor.run_checks(distro=self.DISTRO, include_host_runtime=False)
        self.assertTrue(report.ok)
        self.assertFalse(any(check.id in {"dsh", "node"} for check in report.checks))

    def test_launcher_log_is_private_and_redacted(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"XDG_STATE_HOME": tmp}
        ):
            path = doctor.write_launcher_log("launch http://127.0.0.1:9/?token=secret")
            self.assertIsNotNone(path)
            assert path is not None
            self.assertEqual(path, Path(tmp) / "dsh-desktop" / "launcher.log")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("secret", text)
            self.assertIn("<redacted>", text)


if __name__ == "__main__":
    unittest.main()
