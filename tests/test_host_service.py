from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop.service_state import active_service

ROOT = Path(__file__).resolve().parents[1]


class HostServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.runtime = self.tmp_path / "runtime"
        self.pid_file = self.tmp_path / "pids"
        self.script = self.tmp_path / "fake-dsh"
        self.script.write_text(
            "#!/usr/bin/env python3\n"
            + textwrap.dedent(
                """
                import os, time
                print("dsh web: http://127.0.0.1:9/?token=secret-background-token", flush=True)
                with open(os.environ["FAKE_DSH_PID_FILE"], "w", encoding="utf-8") as fh:
                    fh.write(f"{os.getpid()}\\n")
                time.sleep(60)
                """
            ),
            encoding="utf-8",
        )
        self.script.chmod(self.script.stat().st_mode | stat.S_IXUSR)
        self.processes: list[subprocess.Popen] = []
        self.stdout_file = self.tmp_path / "service.stdout"
        self.stderr_file = self.tmp_path / "service.stderr"
        self.addCleanup(self._stop_processes)

    def _stop_processes(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

    def _env(self):
        env = os.environ.copy()
        env.update(
            {
                "XDG_RUNTIME_DIR": str(self.runtime),
                "FAKE_DSH_PID_FILE": str(self.pid_file),
            }
        )
        return env

    def _launch(self) -> subprocess.Popen:
        with open(self.stdout_file, "ab") as stdout, open(self.stderr_file, "ab") as stderr:
            process = subprocess.Popen(
                [
                    str(ROOT / "bin" / "dsh-desktop-host"),
                    "--dsh",
                    str(self.script),
                    "--cwd",
                    str(self.tmp_path),
                    "--port",
                    "0",
                    "--startup-timeout",
                    "5",
                ],
                cwd=str(self.tmp_path),
                env=self._env(),
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
        self.processes.append(process)
        return process

    def _logs(self) -> str:
        try:
            stdout = self.stdout_file.read_text(encoding="utf-8", errors="replace")
            stderr = self.stderr_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return f"stdout={stdout!r} stderr={stderr!r}"

    def _wait_for(self, predicate, timeout: float = 8.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.05)
        return False

    def test_service_publishes_state_holds_lock_and_stops_cleanly(self):
        process = self._launch()
        state_file = self.runtime / "dsh-desktop" / "host.json"
        self.assertTrue(
            self._wait_for(state_file.exists),
            f"state was not published; poll={process.poll()} {self._logs()}",
        )

        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.runtime)}):
            state = active_service()
        self.assertIsNotNone(state, f"service poll={process.poll()} {self._logs()}")
        assert state is not None
        self.assertEqual(state.url, "http://127.0.0.1:9/?token=secret-background-token")
        self.assertEqual(state.port, 9)

        # A second service must not replace the first one.
        second = self._launch()
        self.assertEqual(second.wait(timeout=8), 1)
        self.assertIn("already running", self.stderr_file.read_text(encoding="utf-8"))

        # The DSH child is in the service's process group, which we stop the
        # same way systemd would.
        process.terminate()
        self.assertEqual(process.wait(timeout=10), 0)
        self.assertTrue(self._wait_for(lambda: not state_file.exists()))
        self.assertFalse(
            (self.runtime / "dsh-desktop" / "host.json").exists(),
            "a clean stop must remove the tokenized runtime state",
        )
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.runtime)}):
            self.assertIsNone(active_service())
        pid = int(self.pid_file.read_text().strip())
        self.assertFalse(Path(f"/proc/{pid}").exists(), "the DSH child should be gone")

    def test_startup_failure_is_reported_without_publishing_state(self):
        broken = self.tmp_path / "broken-dsh"
        broken.write_text("#!/usr/bin/env python3\nprint('boom', file=__import__('sys').stderr)\nraise SystemExit(7)\n")
        broken.chmod(broken.stat().st_mode | stat.S_IXUSR)
        with open(self.stdout_file, "ab") as stdout, open(self.stderr_file, "ab") as stderr:
            process = subprocess.Popen(
                [
                    str(ROOT / "bin" / "dsh-desktop-host"),
                    "--dsh",
                    str(broken),
                    "--cwd",
                    str(self.tmp_path),
                    "--port",
                    "0",
                    "--startup-timeout",
                    "5",
                ],
                cwd=str(self.tmp_path),
                env=self._env(),
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
        self.processes.append(process)
        self.assertEqual(process.wait(timeout=10), 1)
        self.assertIn("exited before publishing", self.stderr_file.read_text(encoding="utf-8"))
        self.assertFalse((self.runtime / "dsh-desktop" / "host.json").exists())


if __name__ == "__main__":
    unittest.main()
