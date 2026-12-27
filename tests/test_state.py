from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop.state import UiState, default_state_path


class UiStateTests(unittest.TestCase):
    def test_missing_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = UiState.load(Path(tmp) / "nope.json")
            self.assertEqual(state, UiState())

    def test_round_trip_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config" / "dsh-desktop" / "state.json"
            UiState(
                width=1280,
                height=800,
                maximized=True,
                zoom=1.25,
                setup_complete=True,
                tray_enabled=True,
                close_to_tray=True,
                start_at_login=True,
                notifications_enabled=False,
            ).save(path)
            self.assertEqual(
                UiState.load(path),
                UiState(
                    width=1280,
                    height=800,
                    maximized=True,
                    zoom=1.25,
                    setup_complete=True,
                    tray_enabled=True,
                    close_to_tray=True,
                    start_at_login=True,
                    notifications_enabled=False,
                ),
            )
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_older_state_without_setup_marker_is_already_set_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps({"width": 1000, "height": 700, "maximized": False, "zoom": 1.0}),
                encoding="utf-8",
            )
            self.assertTrue(UiState.load(path).setup_complete)

    def test_corrupt_or_out_of_range_values_are_clamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps({"width": 1, "height": 99999, "maximized": "yes", "zoom": 9}),
                encoding="utf-8",
            )
            state = UiState.load(path)
            self.assertEqual(state.width, 820)
            self.assertEqual(state.height, 4320)
            self.assertTrue(state.maximized)
            self.assertEqual(state.zoom, 2.0)
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(UiState.load(path), UiState())

    def test_default_state_path_follows_xdg_config_home(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/example-config"}):
            self.assertEqual(default_state_path(), Path("/tmp/example-config/dsh-desktop/state.json"))


if __name__ == "__main__":
    unittest.main()
