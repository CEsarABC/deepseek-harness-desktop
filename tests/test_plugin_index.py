from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs" / "plugin-index" / "index.json"
PLUGIN_INDEX_URL = (
    "https://cesarabc.github.io/deepseek-harness-desktop/plugin-index/index.json"
)


class PluginIndexTests(unittest.TestCase):
    def test_format_one_index_lists_reviewed_plugins_with_local_icons(self):
        data = json.loads(INDEX.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], 1)
        self.assertIn("en", data["title"])
        plugins = data["plugins"]
        self.assertTrue(plugins)
        names = [plugin["name"] for plugin in plugins]
        self.assertEqual(len(names), len(set(names)))
        for plugin in plugins:
            self.assertTrue(plugin["name"])
            self.assertIn("en", plugin["title"])
            self.assertIn("en", plugin["description"])
            self.assertTrue(plugin.get("homepage", "").startswith("https://"))
            self.assertIn("versions", plugin)
            self.assertTrue(plugin["versions"])
            icon = plugin.get("icon", "")
            if icon and not icon.startswith(("data:", "http://", "https://")):
                self.assertTrue((INDEX.parent / icon).is_file(), icon)
            for version in plugin["versions"]:
                self.assertRegex(version["version"], r"^\d+\.\d+\.\d+$")
                self.assertIsInstance(version["publishTimestamp"], int)
                self.assertGreater(version["publishTimestamp"], 0)
                source = version["source"]
                if source["type"] == "git":
                    self.assertTrue(source["url"].startswith("https://"))
                    self.assertRegex(source["commit"], r"^[0-9a-f]{40}$")
                else:
                    self.assertEqual(source["type"], "npm")
                self.assertIn("dsh", version.get("engines", {}))

    def test_listed_notification_plugin_points_at_its_repository(self):
        data = json.loads(INDEX.read_text(encoding="utf-8"))
        plugin = next(
            item
            for item in data["plugins"]
            if item["name"] == "@cesarabc/dsh-desktop-notifications"
        )
        self.assertEqual(
            plugin["repository"]["url"],
            "https://github.com/CEsarABC/dsh-desktop-notifications",
        )
        self.assertEqual(
            plugin["versions"][0]["engines"]["dsh"],
            "^0.3.0-rc.4",
        )

    def test_readme_and_app_name_the_same_index_url(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(PLUGIN_INDEX_URL, readme)
        app = (ROOT / "src" / "dsh_desktop" / "app.py").read_text(encoding="utf-8")
        self.assertIn(PLUGIN_INDEX_URL, app)


if __name__ == "__main__":
    unittest.main()
