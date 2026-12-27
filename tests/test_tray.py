from __future__ import annotations

import unittest
from unittest import mock

from dsh_desktop import paths, tray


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

    def test_attention_switches_the_icon_and_title(self):
        class FakeIndicator:
            def __init__(self):
                self.icon = None
                self.label = None

            def set_icon_full(self, icon, label):
                self.icon = icon
                self.label = label

            def set_title(self, label):
                self.label = label

        class FakeStatus:
            PASSIVE = "passive"

        class FakeModule:
            IndicatorStatus = FakeStatus

        fake = FakeIndicator()
        indicator = tray.TrayIndicator(
            indicator=fake,
            module=FakeModule,
            backend="AppIndicator3",
            menu=None,
            icon_path="normal.png",
            attention_icon_path="attention.png",
        )
        indicator.set_attention(True)
        self.assertEqual(fake.icon, "attention.png")
        self.assertIn("new activity", fake.label)
        indicator.set_attention(False)
        self.assertEqual(fake.icon, "normal.png")
        self.assertEqual(fake.label, "DeepSeek Harness")

    def test_attention_icon_asset_exists(self):
        self.assertTrue(paths.TRAY_ICON_PATH.is_file())
        self.assertTrue(paths.TRAY_ICON_ATTENTION_PATH.is_file())
        self.assertNotEqual(paths.TRAY_ICON_PATH, paths.TRAY_ICON_ATTENTION_PATH)
        self.assertGreater(paths.TRAY_ICON_ATTENTION_PATH.stat().st_size, 1000)

    def test_tray_icons_are_borderless_monochrome_assets(self):
        normal = (paths.ASSETS_DIR / "tray-icon.svg").read_text(encoding="utf-8")
        attention = (paths.ASSETS_DIR / "tray-icon-attention.svg").read_text(
            encoding="utf-8"
        )
        for svg in (normal, attention):
            self.assertIn("<path", svg)
            self.assertNotIn("<rect", svg, "the tray icon must have no background")
        self.assertIn('fill="#ffffff"', normal)
        self.assertIn('fill="#ffb020"', attention)


if __name__ == "__main__":
    unittest.main()
