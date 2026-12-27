from __future__ import annotations

import unittest
from unittest import mock

from dsh_desktop import tray


class TrayModelTests(unittest.TestCase):
    def test_menu_action_model(self):
        self.assertEqual(
            [(label, action) for label, action, _section in tray.TRAY_MENU_ITEMS],
            [
                ("Open", "app.present"),
                ("Restart background host", "app.restart-background-host"),
                ("Stop background host", "app.stop-background-host"),
                ("Open Host in browser", "app.open-host-browser"),
                ("Quit", "app.quit"),
            ],
        )

    def test_missing_indicator_library_is_reported(self):
        with mock.patch.object(tray, "load_indicator_backend", return_value=(None, None)):
            availability = tray.tray_availability()
        self.assertFalse(availability.available)
        self.assertIn("library is not installed", availability.reason or "")

    def test_missing_status_notifier_watcher_explains_gnome(self):
        fake_module = object()
        with mock.patch.object(
            tray, "load_indicator_backend", return_value=(fake_module, "AppIndicator3")
        ), mock.patch.object(tray, "has_status_notifier_watcher", return_value=False):
            availability = tray.tray_availability()
        self.assertFalse(availability.available)
        self.assertEqual(availability.backend, "AppIndicator3")
        self.assertIn("GNOME", availability.reason or "")
        self.assertIn("AppIndicator extension", availability.reason or "")

    def test_available_backend_with_watcher(self):
        fake_module = object()
        with mock.patch.object(
            tray, "load_indicator_backend", return_value=(fake_module, "AyatanaAppIndicator3")
        ), mock.patch.object(tray, "has_status_notifier_watcher", return_value=True):
            availability = tray.tray_availability()
        self.assertTrue(availability.available)
        self.assertEqual(availability.backend, "AyatanaAppIndicator3")
        self.assertIsNone(availability.reason)

    def test_import_failure_returns_no_backend(self):
        with mock.patch.object(
            tray.importlib, "import_module", side_effect=ImportError("missing")
        ):
            module, backend = tray.load_indicator_backend()
        self.assertIsNone(module)
        self.assertIsNone(backend)

    def test_create_returns_reason_when_unavailable(self):
        with mock.patch.object(
            tray,
            "tray_availability",
            return_value=tray.TrayAvailability(False, None, "no tray", False),
        ):
            indicator, reason = tray.create_tray_indicator("icon.png", object())
        self.assertIsNone(indicator)
        self.assertEqual(reason, "no tray")


if __name__ == "__main__":
    unittest.main()
