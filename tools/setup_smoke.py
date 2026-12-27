#!/usr/bin/env python3
"""End-to-end check for the first-run setup screen.

Starts the real GTK window with a fresh config and an intentionally missing
``--dsh`` path.  Verifies that the setup page lists the failing check with a
copyable fix, then creates a fake ``dsh`` that answers ``--version``, triggers
Check Again, and verifies that the check turns green and Continue becomes
available.  It never starts a Host and never changes DSH profiles.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/setup_smoke.py
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gi.repository import GLib  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop import doctor  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402


class SetupSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh-setup-smoke-")
        self.config_home = Path(self.tmp.name) / "config"
        runtime = Path(self.tmp.name) / "runtime"
        runtime.mkdir()
        self.original_config_home = os.environ.get("XDG_CONFIG_HOME")
        self.original_runtime_env = {
            key: os.environ.get(key)
            for key in ("XDG_RUNTIME_DIR", "DSH_DESKTOP_RUNTIME_DIR")
        }
        os.environ["XDG_CONFIG_HOME"] = str(self.config_home)
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
        os.environ["DSH_DESKTOP_RUNTIME_DIR"] = str(runtime)
        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.dsh_path = Path(self.tmp.name) / "fake-dsh"
        self.app = appmod.HarnessApplication(
            parse_args(
                [
                    "--cwd",
                    "/tmp",
                    "--dsh",
                    str(self.dsh_path),
                    "--port",
                    "0",
                    "--no-background",
                ]
            )
        )
        self.window = None
        self.retried = False
        self.failed = False
        self.done = False

    def _say(self, message: str) -> None:
        print(f"[setup-smoke] {message}", flush=True)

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
            self._check(False, "global timeout waiting for the setup screen")
            self._finish()
        return False

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(200, self._wait_setup)
        GLib.timeout_add_seconds(60, self._timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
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
        if self.failed or code != 0:
            print("[setup-smoke] FAILED", flush=True)
            return 1
        print("[setup-smoke] PASS", flush=True)
        return 0

    def _wait_setup(self):
        if self.done:
            return False
        window = self.app.window
        if window is None:
            return True
        if window.stack.get_visible_child_name() == "error":
            self._check(
                False,
                f"app showed an error instead of setup: "
                f"{window.error_title.get_text()}: {window.error_message.get_text()}",
            )
            self._finish()
            return False
        if window.stack.get_visible_child_name() != "setup" or window._setup_checking:
            return True
        if window._setup_report is None:
            return True
        report = window._setup_report
        dsh_check = next((check for check in report.checks if check.id == "dsh"), None)
        self._check(dsh_check is not None, "setup report includes the dsh check")
        if dsh_check is not None:
            self._check(dsh_check.status == doctor.FAIL, "missing dsh is reported as a failure")
            self._check(
                "npm install -g @deepseek-ai/dsh" in (dsh_check.fix or ""),
                "missing dsh shows the install command",
            )
        self._check(
            not window.setup_continue_button.get_sensitive(),
            "Continue is disabled while a required check is failing",
        )
        self._check(
            window.setup_copy_button.get_sensitive(),
            "Copy Commands is available for the missing prerequisite",
        )
        self.window = window
        self.dsh_path.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "if '--version' in sys.argv:\n"
            "    print('0.3.0-rc.4')\n"
            "    raise SystemExit(0)\n"
            "print('fake dsh: host start is intentionally unavailable', file=sys.stderr)\n"
            "raise SystemExit(1)\n",
            encoding="utf-8",
        )
        self.dsh_path.chmod(self.dsh_path.stat().st_mode | stat.S_IXUSR)
        self.retried = True
        window._run_setup_checks()
        GLib.timeout_add(200, self._wait_retry)
        return False

    def _wait_retry(self):
        if self.done:
            return False
        window = self.window
        if window is None or window._setup_checking or window._setup_report is None:
            return True
        dsh_check = next(
            (check for check in window._setup_report.checks if check.id == "dsh"), None
        )
        self._check(
            dsh_check is not None and dsh_check.status == doctor.OK,
            "dsh turns green after Retry",
        )
        self._check(
            window.setup_continue_button.get_sensitive(),
            "Continue is enabled after the required checks pass",
        )
        self._finish()
        return False


if __name__ == "__main__":
    raise SystemExit(SetupSmoke().run())
