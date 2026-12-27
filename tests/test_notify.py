from __future__ import annotations

import unittest

from dsh_desktop.notify import (
    FALLBACK_TITLE,
    MAX_BODY_CHARS,
    MAX_TITLE_CHARS,
    clean_text,
    notification_payload,
)


class NotificationTextTests(unittest.TestCase):
    def test_redacts_urls_and_tokens(self):
        title, body = notification_payload(
            "Turn completed at http://127.0.0.1:9/?token=supersecret",
            "api_key=sk-1234567890abcdef token=another",
        )
        self.assertNotIn("supersecret", title)
        self.assertNotIn("sk-1234567890abcdef", body)
        self.assertNotIn("another", body)
        self.assertIn("<redacted>", body)

    def test_collapses_whitespace_and_bounds_length(self):
        self.assertEqual(clean_text("one\n\ntwo   three", limit=100), "one two three")
        value = clean_text("x" * (MAX_BODY_CHARS + 50), limit=MAX_BODY_CHARS)
        self.assertEqual(len(value), MAX_BODY_CHARS)
        self.assertTrue(value.endswith("…"))
        title = clean_text("y" * (MAX_TITLE_CHARS + 50), limit=MAX_TITLE_CHARS)
        self.assertEqual(len(title), MAX_TITLE_CHARS)

    def test_empty_title_falls_back(self):
        title, body = notification_payload("   ", "")
        self.assertEqual(title, FALLBACK_TITLE)
        self.assertEqual(body, "")


if __name__ == "__main__":
    unittest.main()
