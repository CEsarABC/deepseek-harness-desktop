from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop import autostart


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Path(self.tmp.name) / "config"
        patcher = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_render_quotes_and_escapes_exec(self):
        text = autostart.render_autostart('/opt/My%App$Bin/dsh-desktop')
        self.assertIn('Exec="/opt/My%%App\\$Bin/dsh-desktop" --minimized', text)
        self.assertIn("X-GNOME-Autostart-enabled=true", text)
        self.assertIn("Type=Application", text)

    def test_install_and_remove(self):
        target = autostart.install_autostart("/opt/dsh-desktop/bin/dsh-desktop")
        self.assertEqual(target, self.config / "autostart" / "dev.harness.DshDesktop.desktop")
        self.assertTrue(target.is_file())
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertTrue(autostart.is_autostart_installed())
        autostart.remove_autostart()
        self.assertFalse(autostart.is_autostart_installed())
        autostart.remove_autostart()

    def test_rejects_relative_and_control_character_paths(self):
        with self.assertRaises(ValueError):
            autostart.render_autostart("relative/dsh-desktop")
        with self.assertRaises(ValueError):
            autostart.render_autostart("/tmp/bad\ndesktop")

    def test_refuses_symlinked_entry(self):
        target = autostart.autostart_path()
        target.parent.mkdir(parents=True)
        victim = Path(self.tmp.name) / "victim"
        victim.write_text("keep", encoding="utf-8")
        target.symlink_to(victim)
        with self.assertRaises(OSError):
            autostart.install_autostart("/opt/dsh-desktop/bin/dsh-desktop")
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
