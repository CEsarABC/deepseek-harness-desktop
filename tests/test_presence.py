from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop import presence


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime = Path(self.tmp.name) / "runtime"
        patcher = mock.patch.dict(
            os.environ,
            {
                "DSH_DESKTOP_RUNTIME_DIR": str(self.runtime),
                "XDG_RUNTIME_DIR": str(self.runtime),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_writes_a_private_pid_marker_and_removes_its_own(self):
        path = presence.write_shell_presence(4321)
        self.assertEqual(path, self.runtime / "shell.pid")
        assert path is not None
        self.assertEqual(path.read_text(encoding="utf-8"), "4321\n")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        presence.clear_shell_presence(9999)
        self.assertTrue(path.exists(), "another process's marker is left alone")
        presence.clear_shell_presence(4321)
        self.assertFalse(path.exists())

    def test_symlinked_marker_is_refused(self):
        self.runtime.mkdir(parents=True)
        target = self.runtime / "victim"
        target.write_text("do not overwrite", encoding="utf-8")
        marker = self.runtime / "shell.pid"
        marker.symlink_to(target)
        self.assertIsNone(presence.write_shell_presence(1))
        self.assertEqual(target.read_text(encoding="utf-8"), "do not overwrite")

    def test_missing_runtime_environment_can_still_write(self):
        with mock.patch.dict(os.environ, {"DSH_DESKTOP_RUNTIME_DIR": ""}):
            path = presence.write_shell_presence(77)
        self.assertIsNotNone(path)

    def test_app_presence_uses_a_separate_marker(self):
        path = presence.write_app_presence(87)
        self.assertEqual(path, self.runtime / "app.pid")
        assert path is not None
        self.assertEqual(path.read_text(encoding="utf-8"), "87\n")
        self.assertFalse(presence.shell_presence_path().exists())
        presence.clear_app_presence(1)
        self.assertTrue(path.exists())
        presence.clear_app_presence(87)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
