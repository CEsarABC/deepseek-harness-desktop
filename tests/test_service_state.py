from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsh_desktop.service_state import (
    ServiceLockError,
    active_service,
    clear_state,
    lock_path,
    read_state,
    runtime_dir,
    service_lock,
    state_path,
    write_state,
)


class ServiceStateTests(unittest.TestCase):
    URL = "http://127.0.0.1:3088/?token=background-secret"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime = Path(self.tmp.name) / "runtime"
        patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.runtime)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_runtime_path_uses_per_user_runtime_dir(self):
        self.assertEqual(runtime_dir(), self.runtime / "dsh-desktop")
        self.assertEqual(state_path(), self.runtime / "dsh-desktop" / "host.json")
        self.assertEqual(lock_path(), self.runtime / "dsh-desktop" / "host.lock")

    def test_state_round_trip_is_private(self):
        write_state(
            self.URL, 3088, profile="web", dsh_home="/tmp/dsh-home",
            service_pid=123, started_at=456.0,
        )
        state = read_state()
        self.assertIsNotNone(state)
        assert state is not None
        self.assertEqual(state.url, self.URL)
        self.assertEqual(state.port, 3088)
        self.assertEqual(state.profile, "web")
        self.assertEqual(state.dsh_home, "/tmp/dsh-home")
        self.assertEqual(state.service_pid, 123)
        self.assertEqual(state.started_at, 456.0)
        self.assertEqual(state_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(runtime_dir().stat().st_mode & 0o777, 0o700)

    def test_state_is_removed(self):
        write_state(self.URL, 3088, profile="web", dsh_home="/tmp/dsh-home")
        clear_state()
        self.assertIsNone(read_state())
        clear_state()

    def test_state_rejects_world_readable_and_invalid_files(self):
        write_state(self.URL, 3088, profile="web", dsh_home="/tmp/dsh-home")
        state_path().chmod(0o644)
        self.assertIsNone(read_state())
        write_state(self.URL, 3088, profile="web", dsh_home="/tmp/dsh-home")
        state_path().write_text("{not json", encoding="utf-8")
        self.assertIsNone(read_state())
        state_path().write_text(
            json.dumps({"version": 99, "url": self.URL, "port": 3088}), encoding="utf-8"
        )
        self.assertIsNone(read_state())
        state_path().write_text(
            json.dumps({"version": 1, "url": "file:///tmp/x", "port": 3088, "service_pid": 1, "started_at": 1}),
            encoding="utf-8",
        )
        state_path().chmod(0o600)
        self.assertIsNone(read_state())

    def test_active_service_requires_the_lock(self):
        with service_lock():
            write_state(self.URL, 3088, profile="web", dsh_home="/tmp/dsh-home")
            state = active_service()
            self.assertIsNotNone(state)
            assert state is not None
            self.assertEqual(state.url, self.URL)
        # The state file is intentionally left behind if a service dies.  Once
        # the lock is free it must not be treated as a live host.
        self.assertIsNone(active_service())
        clear_state()

    def test_a_second_service_instance_is_rejected(self):
        with service_lock():
            with self.assertRaises(ServiceLockError):
                with service_lock():
                    pass

    def test_fallback_directory_when_runtime_dir_is_unset(self):
        with mock.patch.dict(
            os.environ,
            {"XDG_RUNTIME_DIR": "", "XDG_STATE_HOME": str(self.runtime)},
            clear=False,
        ):
            self.assertEqual(runtime_dir(), self.runtime / "dsh-desktop")

    def test_explicit_runtime_override(self):
        override = str(self.runtime / "custom-runtime")
        with mock.patch.dict(os.environ, {"DSH_DESKTOP_RUNTIME_DIR": override}):
            self.assertEqual(runtime_dir(), Path(override))

    def test_invalid_url_is_rejected(self):
        with self.assertRaises(ValueError):
            write_state("file:///tmp/x", 3088, profile="web", dsh_home="/tmp/dsh-home")


if __name__ == "__main__":
    unittest.main()
