"""Sticky per-user attention marker for the tray icon.

The optional DSH notification plugin writes this marker after it shows a
notification while the desktop app process is running but its window is not
visible.  The shell watches the marker, switches its tray icon to the
attention variant, and removes the marker when the window becomes visible.
The marker carries no notification content.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from .service_state import runtime_dir

ATTENTION_NAME = "attention"


def attention_path() -> Path:
    return runtime_dir() / ATTENTION_NAME


def has_attention() -> bool:
    path = attention_path()
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def mark_attention() -> Path | None:
    """Publish an attention request; return None when it cannot be written."""

    directory = runtime_dir()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink():
            return None
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        destination = attention_path()
        if destination.is_symlink():
            return None
        fd, temporary = tempfile.mkstemp(
            prefix=".attention-", suffix=".tmp", dir=directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{int(time.time())}\n")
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


def clear_attention() -> None:
    path = attention_path()
    try:
        if path.is_symlink():
            return
        path.unlink()
    except OSError:
        pass
