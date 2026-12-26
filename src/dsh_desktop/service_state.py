"""Secure runtime discovery for the optional systemd background host.

The background host and the desktop app share a small state file in the
per-user runtime directory.  A file lock held for the lifetime of the service
distinguishes a live host from a stale state file after a crash or reboot.
The state contains the loopback launch URL (and therefore its launch token),
so it is created with mode 0600 inside a mode 0700 directory and is removed
when the service stops normally.
"""
from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

STATE_VERSION = 2
STATE_NAME = "host.json"
LOCK_NAME = "host.lock"


@dataclass(frozen=True)
class BackgroundHost:
    url: str
    port: int
    profile: str
    dsh_home: str
    service_pid: int
    started_at: float


class ServiceLockError(RuntimeError):
    """Another background host already holds the service lock."""


def runtime_dir() -> Path:
    """Directory shared by the desktop app and the user systemd service."""

    override = os.environ.get("DSH_DESKTOP_RUNTIME_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base) / "dsh-desktop"
    fallback = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(fallback).expanduser() / "dsh-desktop"


def effective_dsh_home() -> Path:
    """The DSH data root that both the service and the app would use."""

    return Path(os.environ.get("DSH_HOME") or "~/.dsh").expanduser().resolve()


def state_path() -> Path:
    return runtime_dir() / STATE_NAME


def lock_path() -> Path:
    return runtime_dir() / LOCK_NAME


def _ensure_runtime_dir() -> Path:
    directory = runtime_dir()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise ServiceLockError(f"Could not create the runtime directory {directory}: {exc}") from exc
    if directory.is_symlink():
        raise ServiceLockError(f"Refusing symlinked runtime directory: {directory}")
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory


def _valid_url(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return url


def write_state(
    url: str,
    port: int,
    *,
    profile: str,
    dsh_home: str,
    service_pid: int | None = None,
    started_at: float | None = None,
) -> None:
    """Atomically publish the running host's launch URL with private modes."""

    if _valid_url(url) is None:
        raise ValueError("background host URL must be an http(s) URL with a host")
    directory = _ensure_runtime_dir()
    destination = state_path()
    if destination.is_symlink():
        raise OSError(f"Refusing to replace symlinked state file: {destination}")
    payload = {
        "version": STATE_VERSION,
        "url": url,
        "port": int(port),
        "profile": profile,
        "dsh_home": dsh_home,
        "service_pid": int(service_pid if service_pid is not None else os.getpid()),
        "started_at": float(started_at if started_at is not None else time.time()),
    }
    fd, temporary = tempfile.mkstemp(prefix=".host-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_state() -> BackgroundHost | None:
    """Read the published state, rejecting insecure or malformed files."""

    path = state_path()
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        return None
    if stat.S_IMODE(info.st_mode) & 0o077:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        return None
    url = _valid_url(data.get("url"))
    try:
        port = int(data["port"])
        profile = data["profile"]
        dsh_home = data["dsh_home"]
        service_pid = int(data["service_pid"])
        started_at = float(data["started_at"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        url is None
        or service_pid <= 0
        or not isinstance(profile, str)
        or not profile
        or not isinstance(dsh_home, str)
        or not dsh_home
    ):
        return None
    return BackgroundHost(
        url=url,
        port=port,
        profile=profile,
        dsh_home=dsh_home,
        service_pid=service_pid,
        started_at=started_at,
    )


def clear_state() -> None:
    """Remove the published state; a crash leaves a lock-protected stale file."""

    try:
        state_path().unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


@contextmanager
def service_lock():
    """Hold the exclusive service lock for the lifetime of the background host."""

    _ensure_runtime_dir()
    path = lock_path()
    if path.is_symlink():
        raise ServiceLockError(f"Refusing symlinked lock file: {path}")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    handle = os.fdopen(fd, "r+")
    try:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ServiceLockError("A background DeepSeek Harness host is already running.") from exc
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def active_service() -> BackgroundHost | None:
    """Return the background host only while its service still holds the lock."""

    state_file = state_path()
    lock_file = lock_path()
    if not state_file.exists() or not lock_file.exists():
        return None
    try:
        fd = os.open(lock_file, os.O_RDWR)
    except OSError:
        return None
    with os.fdopen(fd, "r+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # The service holds the lock for its whole lifetime.
            return read_state()
        except OSError:
            return None
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        return None
