#!/usr/bin/env python3
"""Check the Electron-to-GTK integration points DSH needs from a browser.

The Web UI attaches files with an <input type="file"> and saves files with
anchor downloads.  Both normally open native file dialogs.  This smoke test
replaces only the dialog widget with a deterministic stub, then drives the real
WebKit page and verifies that:

* an anchor download reaches the app's download handler, is saved, and has the
  expected bytes;
* clicking a file input causes the app's file-chooser handler to hand the file
  to WebKit, while a weak reference to the asynchronous dialog proves the app
  retains it until its response arrives.

Run from a graphical session:

    GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/native_dialogs_smoke.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import weakref
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")

from gi.repository import GLib, GObject, Gtk  # noqa: E402

import dsh_desktop.app as appmod  # noqa: E402
from dsh_desktop.cli import parse_args  # noqa: E402


class FakeFileChooser(GObject.Object):
    """Stand-in for Gtk.FileChooserNative used by the app's dialog handlers."""

    __gsignals__ = {
        "response": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    upload_path: str = ""
    download_path: str = ""
    _pending: "weakref.WeakSet[FakeFileChooser]" = weakref.WeakSet()

    def __init__(self, action):
        super().__init__()
        self.action = action

    @classmethod
    def new(cls, _title, _parent, action, _accept_label=None, _cancel_label=None):
        return cls(action)

    def set_select_multiple(self, _value):
        pass

    def set_modal(self, _value):
        pass

    def add_filter(self, _filter):
        pass

    def set_do_overwrite_confirmation(self, _value):
        pass

    def set_current_name(self, _value):
        pass

    def set_current_folder(self, _value):
        pass

    def run(self):
        return Gtk.ResponseType.ACCEPT

    def get_filename(self):
        return self.download_path

    def get_filenames(self):
        return [self.upload_path]

    def show(self):
        FakeFileChooser._pending.add(self)
        GLib.timeout_add(600, FakeFileChooser._respond_pending)

    @classmethod
    def _respond_pending(cls):
        for dialog in list(cls._pending):
            dialog.emit("response", Gtk.ResponseType.ACCEPT)
        return False

    def destroy(self):
        pass


class DialogSmoke:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.config_home = Path(self.tmp.name) / "config"
        runtime = Path(self.tmp.name) / "runtime"
        runtime.mkdir()
        state_dir = self.config_home / "dsh-desktop"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(
            json.dumps({"setup_complete": True}) + "\n", encoding="utf-8"
        )
        self.original_config_home = os.environ.get("XDG_CONFIG_HOME")
        self.original_runtime_env = {
            key: os.environ.get(key)
            for key in ("XDG_RUNTIME_DIR", "DSH_DESKTOP_RUNTIME_DIR")
        }
        os.environ["XDG_CONFIG_HOME"] = str(self.config_home)
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
        os.environ["DSH_DESKTOP_RUNTIME_DIR"] = str(runtime)
        appmod.APP_ID = f"dev.harness.DshDesktop.Smoke{os.getpid()}"
        self.upload = Path(self.tmp.name) / "dsh-upload-probe.txt"
        self.download = Path(self.tmp.name) / "dsh-download-probe.txt"
        self.upload.write_text("upload body", encoding="utf-8")
        FakeFileChooser.upload_path = str(self.upload)
        FakeFileChooser.download_path = str(self.download)
        self.original_chooser = Gtk.FileChooserNative
        Gtk.FileChooserNative = FakeFileChooser

        self.app = appmod.HarnessApplication(
            parse_args(["--cwd", "/tmp", "--no-background", "--port", "0"])
        )
        self.phase = 0
        self.started = False
        self.failed = False
        self.done = False
        self.upload_state = None

    # ----------------------------------------------------------------- utils
    def _say(self, message: str) -> None:
        print(f"[dialog-smoke] {message}", flush=True)

    def _check(self, condition: bool, label: str) -> None:
        self._say(f"{'ok  ' if condition else 'FAIL'} {label}")
        if not condition:
            self.failed = True

    def _eval(self, code: str, callback) -> None:
        def finished(view, result, _data=None):
            try:
                value = view.evaluate_javascript_finish(result)
                callback(value.to_string() if value is not None else None)
            except Exception as exc:  # noqa: BLE001
                self._check(False, f"JavaScript failed: {exc!r}")
                self._finish()

        self.app.window.webview.evaluate_javascript(code, -1, None, None, None, finished, None)

    def _finish(self) -> None:
        if self.done:
            return
        self.done = True
        GLib.timeout_add(300, self.app.quit)

    # -------------------------------------------------------------- sequence
    def run(self) -> int:
        GLib.timeout_add(250, self._wait_ready)
        GLib.timeout_add_seconds(60, self._timeout)
        code = int(self.app.run([sys.argv[0]]) or 0)
        Gtk.FileChooserNative = self.original_chooser
        if self.original_config_home is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.original_config_home
        for key, value in self.original_runtime_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()
        if self.failed or code != 0:
            print("[dialog-smoke] FAILED", flush=True)
            return 1
        print("[dialog-smoke] PASS", flush=True)
        return 0

    def _timeout(self):
        if not self.done:
            self._check(False, "global timeout")
            self._finish()
        return False

    def _wait_ready(self):
        window = self.app.window
        if window is None:
            return True
        page = window.stack.get_visible_child_name()
        if page == "error":
            self._check(False, f"harness error: {window.error_title.get_text()}")
            self._finish()
            return False
        if page != "web" or window._starting:
            return True
        if not self.started:
            self.started = True
            GLib.timeout_add_seconds(2, self._download)
        return False

    def _download(self):
        self._eval(
            "(function(){"
            "const a=document.createElement('a');"
            "const b=new Blob(['download body'],{type:'text/plain'});"
            "a.href=URL.createObjectURL(b);"
            "a.download='dsh-download-probe.txt';"
            "document.body.appendChild(a);a.click();a.remove();"
            "return 'clicked';"
            "})()",
            lambda _value: GLib.timeout_add(1200, self._check_download),
        )
        return False

    def _check_download(self):
        self._check(self.download.exists(), "anchor download was handled by the app")
        if self.download.exists():
            self._check(self.download.read_text(encoding="utf-8") == "download body", "saved bytes are correct")
        self._upload_input()
        return False

    def _upload_input(self):
        self._eval(
            "(function(){"
            "const i=document.createElement('input');"
            "i.type='file';i.id='dsh-dialog-smoke-upload';i.style.display='none';"
            "i.addEventListener('change',()=>{"
            "  window.__dshDialogSmokeUpload = i.files[0] ? i.files[0].name : null;"
            "});"
            "document.body.appendChild(i);i.click();"
            "return 'clicked';"
            "})()",
            lambda _value: GLib.timeout_add(1200, self._check_upload),
        )

    def _check_upload(self):
        self._eval(
            "JSON.stringify({name:window.__dshDialogSmokeUpload||null,"
            "count:document.getElementById('dsh-dialog-smoke-upload')?.files?.length||0})",
            self._on_upload_state,
        )

    def _on_upload_state(self, value: str | None):
        try:
            self.upload_state = json.loads(value or "{}")
        except ValueError:
            self.upload_state = {}
        self._check(self.upload_state.get("name") == self.upload.name, "file input received the selected file")
        self._check(self.upload_state.get("count") == 1, "file chooser delivered exactly one file")
        self._finish()


if __name__ == "__main__":
    raise SystemExit(DialogSmoke().run())
