"""Per-user markers for the desktop shell and its visible window.

The optional DSH notification plugin must not duplicate notifications while a
desktop window is showing.  The shell writes its PID while the window is mapped
and removes it when the window is hidden (for example, minimised to the tray)
or quits.  The plugin checks that the marker names a live ``dsh_desktop``
process before suppressing its own notifications; a window hidden in the tray
therefore still gets the plugin's background notifications.

The shell also publishes ``app.pid`` for the lifetime of its desktop window,
whether or not that window is visible.  The plugin uses that marker only to
decide whether a tray icon exists to receive an attention signal.  Writing it
from the window avoids a second, short-lived launcher overwriting the primary
instance's marker.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .service_state import runtime_dir

PRESENCE_NAME = "shell.pid"
APP_PRESENCE_NAME = "app.pid"


def shell_presence_path() -> Path:
    return runtime_dir() / PRESENCE_NAME


def app_presence_path() -> Path:
    return runtime_dir() / APP_PRESENCE_NAME


def _write_pid_marker(
    name: str, kind: str, pid: int | None = None
) -> Path | None:
    """Atomically publish this process under *name*; return None on failure."""

    directory = runtime_dir()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink():
            return None
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        destination = directory / name
        if destination.is_symlink():
            return None
        fd, temporary = tempfile.mkstemp(
            prefix=f".{kind}-", suffix=".tmp", dir=directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid() if pid is None else int(pid)}\n")
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, destination)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except (OSError, ValueError):
        return None
    return destination


def _clear_pid_marker(name: str, pid: int | None = None) -> None:
    """Remove *name* only when it still belongs to *pid* or the caller."""

    expected = str(os.getpid() if pid is None else int(pid))
    path = runtime_dir() / name
    try:
        if path.is_symlink():
            return
        if path.read_text(encoding="utf-8").strip() != expected:
            return
        path.unlink()
    except OSError:
        pass


def write_shell_presence(pid: int | None = None) -> Path | None:
    """Publish this process as the visible shell; return None when it cannot."""

    return _write_pid_marker(PRESENCE_NAME, "shell", pid)


def write_app_presence(pid: int | None = None) -> Path | None:
    """Publish this process as the running desktop app for its whole lifetime."""

    return _write_pid_marker(APP_PRESENCE_NAME, "app", pid)


def clear_shell_presence(pid: int | None = None) -> None:
    _clear_pid_marker(PRESENCE_NAME, pid)


def clear_app_presence(pid: int | None = None) -> None:
    _clear_pid_marker(APP_PRESENCE_NAME, pid)
