from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop import attention


class AttentionTests(unittest.TestCase):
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

    def test_mark_and_clear_attention(self):
        self.assertFalse(attention.has_attention())
        path = attention.mark_attention()
        self.assertEqual(path, self.runtime / "attention")
        self.assertTrue(attention.has_attention())
        assert path is not None
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        attention.clear_attention()
        self.assertFalse(attention.has_attention())
        attention.clear_attention()

    def test_symlinked_attention_marker_is_refused(self):
        self.runtime.mkdir(parents=True)
        target = self.runtime / "victim"
        target.write_text("do not overwrite", encoding="utf-8")
        marker = self.runtime / "attention"
        marker.symlink_to(target)
        self.assertIsNone(attention.mark_attention())
        self.assertFalse(attention.has_attention())
        attention.clear_attention()
        self.assertEqual(target.read_text(encoding="utf-8"), "do not overwrite")

    def test_missing_runtime_environment_falls_back(self):
        with mock.patch.dict(os.environ, {"DSH_DESKTOP_RUNTIME_DIR": ""}):
            path = attention.mark_attention()
        self.assertIsNotNone(path)


if __name__ == "__main__":
    unittest.main()
