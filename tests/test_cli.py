from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path

from dsh_desktop.cli import parse_args
from dsh_desktop.host import DEFAULT_HOST_PORT


class CliTests(unittest.TestCase):
    def test_defaults(self):
        options = parse_args([])
        self.assertIsNone(options.url)
        self.assertEqual(options.profile, "web")
        self.assertEqual(options.port, DEFAULT_HOST_PORT)
        self.assertEqual(options.port, 3088)
        self.assertFalse(options.no_background)
        self.assertFalse(options.debug)
        self.assertFalse(options.minimized)
        self.assertFalse(options.doctor)
        self.assertFalse(options.json)
        self.assertFalse(options.test_host)
        self.assertEqual(options.cwd, Path.cwd())

    def test_attach_and_custom_options(self):
        options = parse_args(
            [
                "--url",
                "http://127.0.0.1:3080/?token=abc",
                "--profile",
                "work",
                "--port",
                "8080",
                "--dsh",
                "/opt/dsh",
                "--cwd",
                "~/projects",
                "--startup-timeout",
                "12.5",
                "--debug",
                "--no-background",
            ]
        )
        self.assertEqual(options.url, "http://127.0.0.1:3080/?token=abc")
        self.assertEqual(options.profile, "work")
        self.assertEqual(options.port, 8080)
        self.assertEqual(options.dsh, "/opt/dsh")
        self.assertEqual(options.cwd, Path("~/projects").expanduser())
        self.assertEqual(options.startup_timeout, 12.5)
        self.assertTrue(options.debug)
        self.assertTrue(options.no_background)

    def test_doctor_options(self):
        options = parse_args(["--doctor", "--json", "--test-host"])
        self.assertTrue(options.doctor)
        self.assertTrue(options.json)
        self.assertTrue(options.test_host)

    def test_minimized_option(self):
        self.assertTrue(parse_args(["--minimized"]).minimized)

    def test_json_and_test_host_require_doctor(self):
        for flag in ("--json", "--test-host"):
            with self.subTest(flag=flag), self.assertRaises(SystemExit) as caught:
                with contextlib.redirect_stderr(io.StringIO()):
                    parse_args([flag])
            self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
