"""Per-user marker for a visible desktop shell window.

The optional DSH notification plugin must not duplicate notifications while a
desktop window is showing.  The shell writes its PID while the window is mapped
and removes it when the window is hidden (for example, minimised to the tray)
or quits.  The plugin checks that the marker names a live ``dsh_desktop``
process before suppressing its own notifications; a window hidden in the tray
therefore still gets the plugin's background notifications.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .service_state import runtime_dir

PRESENCE_NAME = "shell.pid"


def shell_presence_path() -> Path:
    return runtime_dir() / PRESENCE_NAME


def write_shell_presence(pid: int | None = None) -> Path | None:
    """Publish this process as the running shell; return None when it cannot."""

    directory = runtime_dir()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink():
            return None
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        destination = shell_presence_path()
        if destination.is_symlink():
            return None
        fd, temporary = tempfile.mkstemp(prefix=".shell-", suffix=".tmp", dir=directory)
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


def clear_shell_presence(pid: int | None = None) -> None:
    """Remove the marker, but only when it still belongs to *pid* or the caller."""

    expected = str(os.getpid() if pid is None else int(pid))
    path = shell_presence_path()
    try:
        if path.is_symlink():
            return
        if path.read_text(encoding="utf-8").strip() != expected:
            return
        path.unlink()
    except OSError:
        pass
