from __future__ import annotations

import os
import socket
import stat
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop.host import (
    HostError,
    HostManager,
    HostSpec,
    extract_launch_url,
    redact_text,
    redact_url,
    resolve_dsh,
)


def write_script(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(body), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class HostTextTests(unittest.TestCase):
    def test_extracts_tokenized_entry_url_from_dsh_output(self):
        line = "dsh web: http://127.0.0.1:40323/?token=abc123"
        self.assertEqual(extract_launch_url(line), "http://127.0.0.1:40323/?token=abc123")

    def test_extracts_ansi_colored_output(self):
        line = "\x1b[32mdsh web:\x1b[0m http://127.0.0.1:40323/?token=abc123."
        self.assertEqual(extract_launch_url(line), "http://127.0.0.1:40323/?token=abc123")

    def test_ignores_unrelated_urls(self):
        self.assertIsNone(extract_launch_url("model listing from https://api.example.com/models loaded 2"))

    def test_redact_url_only_touches_credentials(self):
        redacted = redact_url("http://127.0.0.1:40323/session/abc?token=secret&theme=dark")
        self.assertNotIn("secret", redacted)
        self.assertIn("theme=dark", redacted)
        self.assertIn("%3Credacted%3E", redacted)

    def test_redact_text_removes_tokens_and_secret_like_words(self):
        line = "GET http://127.0.0.1:3/?token=secret api_key=sk-1234567890abcdef"
        redacted = redact_text(line)
        self.assertNotIn("secret", redacted)
        self.assertNotIn("sk-1234567890abcdef", redacted)
        self.assertIn("GET http://127.0.0.1:3/", redacted)


class HostFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.pid_file = self.tmp_path / "pids"

    def _env(self):
        return mock.patch.dict(os.environ, {"FAKE_DSH_PID_FILE": str(self.pid_file)})

    def test_managed_fake_host_starts_stops_and_redacts_logs(self):
        script = write_script(
            self.tmp_path,
            "fake-dsh",
            """
            import os, time
            child = os.fork()
            if child == 0:
                time.sleep(60)
                os._exit(0)
            with open(os.environ["FAKE_DSH_PID_FILE"], "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\\n{child}\\n")
            print("dsh web: http://127.0.0.1:9/?token=very-secret-token", flush=True)
            time.sleep(60)
            """,
        )
        manager = HostManager(HostSpec(dsh=str(script), cwd=self.tmp_path, startup_timeout=5))
        with self._env():
            url = manager.start()
        self.assertTrue(manager.managed)
        self.assertIn("token=very-secret-token", url)
        self.assertTrue(manager.is_running())
        self.assertNotIn("very-secret-token", manager.logs)
        self.assertIn("<redacted>", manager.logs)
        pids = [int(line) for line in self.pid_file.read_text().split()]
        self.assertTrue(all(alive(pid) for pid in pids))
        manager.stop()
        self.assertFalse(manager.is_running())
        deadline = time.time() + 2
        while time.time() < deadline and any(alive(pid) for pid in pids):
            time.sleep(0.05)
        self.assertFalse(any(alive(pid) for pid in pids), "the child process group should be gone")

    def test_fast_failure_reports_clean_error(self):
        script = write_script(
            self.tmp_path,
            "broken-dsh",
            """
            import sys
            sys.stderr.write("intentional startup failure\\n")
            raise SystemExit(3)
            """,
        )
        manager = HostManager(HostSpec(dsh=str(script), cwd=self.tmp_path, startup_timeout=5))
        with self.assertRaises(HostError) as caught:
            manager.start()
        self.assertIn("exited before publishing", str(caught.exception))
        self.assertIn("intentional startup failure", manager.logs)
        self.assertFalse(manager.is_running())

    def test_startup_timeout_stops_the_process(self):
        script = write_script(
            self.tmp_path,
            "slow-dsh",
            """
            import os, time
            with open(os.environ["FAKE_DSH_PID_FILE"], "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\\n")
            time.sleep(60)
            """,
        )
        manager = HostManager(
            HostSpec(dsh=str(script), cwd=self.tmp_path, startup_timeout=0.25)
        )
        with self._env(), self.assertRaises(HostError) as caught:
            manager.start()
        self.assertIn("Timed out", str(caught.exception))
        pid = int(self.pid_file.read_text().strip())
        deadline = time.time() + 2
        while time.time() < deadline and alive(pid):
            time.sleep(0.05)
        self.assertFalse(alive(pid))

    def test_missing_binary_has_actionable_message(self):
        manager = HostManager(
            HostSpec(dsh=str(self.tmp_path / "not-there"), cwd=self.tmp_path, startup_timeout=1)
        )
        with self.assertRaises(HostError) as caught:
            manager.start()
        self.assertIn("npm install -g @deepseek-ai/dsh", str(caught.exception))

    def test_attach_url_is_validated_lazily(self):
        manager = HostManager(HostSpec(url="not-a-url"))
        self.assertFalse(manager.managed)
        self.assertFalse(manager.is_running())
        with self.assertRaises(HostError):
            manager.start()

    def test_attach_mode_never_spawns(self):
        manager = HostManager(HostSpec(url="http://127.0.0.1:3080/?token=handoff"))
        url = manager.start()
        self.assertEqual(url, "http://127.0.0.1:3080/?token=handoff")
        self.assertTrue(manager.is_running())
        manager.stop()
        self.assertFalse(manager.is_running())

    def test_stop_before_start_aborts(self):
        manager = HostManager(HostSpec(cwd=self.tmp_path))
        manager.stop()
        with self.assertRaises(HostError) as caught:
            manager.start()
        self.assertIn("cancelled", str(caught.exception))

    def test_busy_port_is_reported_before_spawning(self):
        script = write_script(self.tmp_path, "unused-dsh", "print('should not run')\n")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            manager = HostManager(
                HostSpec(
                    dsh=str(script),
                    cwd=self.tmp_path,
                    port=port,
                    startup_timeout=1,
                )
            )
            with self.assertRaises(HostError) as caught:
                manager.start()
        self.assertIn("already in use", str(caught.exception))

    def test_resolving_an_explicit_binary(self):
        script = write_script(self.tmp_path, "explicit-dsh", "print('nope')\n")
        self.assertEqual(resolve_dsh(str(script)), str(script.resolve()))
        self.assertIsNone(resolve_dsh(str(self.tmp_path / "missing")))


if __name__ == "__main__":
    unittest.main()
