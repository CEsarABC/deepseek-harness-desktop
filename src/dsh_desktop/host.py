"""Lifecycle of the local DeepSeek Harness Web host used by the desktop shell.

The shell deliberately reuses the Web UI and the real DSH host.  This module
owns the process boundary: it finds the ``dsh`` executable, starts the Web
profile without opening a browser, extracts the tokenized launch URL from its
output, and shuts it down again.  It has no GTK/WebKit imports so it can be
tested on its own.
"""
from __future__ import annotations

import errno
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DEFAULT_PROFILE = "web"
DEFAULT_STARTUP_TIMEOUT = 90.0
DEFAULT_SHUTDOWN_TIMEOUT = 10.0
# DSH's Web profile defaults to 3080 (the usual browser host).  The desktop
# uses a nearby, stable loopback port so that browser localStorage keys (panel
# widths, keybindings, notices, ...) stay attached to a stable origin across
# app restarts without colliding with a normal `dsh web` instance.
DEFAULT_HOST_PORT = 3088

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_TOKEN_KEYS = frozenset({"token", "access_token", "auth_token", "api_key", "key"})
_SECRET_RE = re.compile(
    r"(?i)((?:api[_-]?key|secret|password|token)\s*[=:]\s*)([^\s,;]+)"
)
_PREFIXED_SECRET_RE = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b")


class HostError(RuntimeError):
    """The managed Host could not be started or the requested URL is invalid."""


@dataclass(frozen=True)
class HostSpec:
    """How the shell should obtain a DSH Web URL.

    A ``url`` selects attach mode: no process is started and the shell simply
    displays that already-running Host.  Otherwise the shell manages a local
    ``dsh --profile <profile> --no-open --port <port>`` process.
    """

    url: str | None = None
    profile: str = DEFAULT_PROFILE
    port: int = 0
    dsh: str | None = None
    cwd: Path = field(default_factory=Path.cwd)
    extra_args: tuple[str, ...] = ()
    startup_timeout: float = DEFAULT_STARTUP_TIMEOUT
    shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def redact_url(url: str) -> str:
    """Return *url* with token-like query values replaced by ``<redacted>``."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid URL>"
    if not parts.query:
        return url
    query = [
        (key, "<redacted>" if key.lower() in _TOKEN_KEYS else value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def redact_text(text: str) -> str:
    """Remove credentials from diagnostic text without touching normal prose."""

    def url_replacement(match: re.Match[str]) -> str:
        return redact_url(match.group(0))

    text = _URL_RE.sub(url_replacement, text)
    text = _SECRET_RE.sub(r"\1<redacted>", text)
    text = _PREFIXED_SECRET_RE.sub("<redacted>", text)
    return text


def extract_launch_url(line: str) -> str | None:
    """Extract a DSH Web entry URL from one line of host output.

    DSH prints one or more labelled entry URLs; the browser entry carries the
    launch token in its query string.  Prefer a token-bearing URL, and only
    fall back to a ``dsh web:``-labelled URL if the format changes.
    """

    clean = _strip_ansi(line).strip()
    if not clean:
        return None
    candidates = [m.group(0).rstrip(".,);") for m in _URL_RE.finditer(clean)]
    for candidate in candidates:
        try:
            query = parse_qsl(urlsplit(candidate).query)
        except ValueError:
            continue
        if any(key == "token" for key, _value in query):
            return candidate
    match = re.match(r"^dsh web:\s+(https?://\S+)", clean)
    if match:
        return match.group(1).rstrip(".,);")
    return None


def validate_url(url: str) -> str:
    """Validate an attach URL and return it normalized (minus surrounding space)."""

    value = url.strip()
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise HostError(f"Invalid host URL: {value!r}") from exc
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise HostError(
            "The host URL must start with http:// or https:// and include a host name."
        )
    return value


def assert_port_available(port: int) -> None:
    """Fail with an actionable message before Node tries to bind a busy port."""

    if port == 0:
        return
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # A previous Host's WebSocket connections can leave the port in
        # TIME_WAIT.  Node binds its listener with SO_REUSEADDR, so our
        # preflight must do the same or it will reject a perfectly reusable
        # port between back-to-back launches.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise HostError(
                    f"Port {port} on 127.0.0.1 is already in use. Close the other "
                    "service, or use --port 0 / another free port for this run."
                ) from exc
            raise HostError(f"Could not check port {port}: {exc}") from exc


def _version_key(path: Path) -> tuple[tuple[int, object], ...]:
    """Sort version-like directory names newest-first without external deps."""

    def pieces(name: str) -> tuple[tuple[int, object], ...]:
        result: list[tuple[int, object]] = []
        for part in re.split(r"[._-]", name.lstrip("v")):
            if part.isdigit():
                result.append((1, int(part)))
            else:
                result.append((0, part))
        return tuple(result)

    return pieces(path.name)


def _path_candidates(home: Path) -> list[Path]:
    """Directories that commonly hold Node and a desktop user's tools."""

    candidates: list[Path] = [
        home / ".local" / "bin",
        home / "bin",
        home / ".volta" / "bin",
        home / ".local" / "share" / "pnpm",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ]
    nvm_root = home / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        versions = sorted(
            (p for p in nvm_root.iterdir() if p.is_dir()),
            key=_version_key,
            reverse=True,
        )
        candidates.extend(version / "bin" for version in versions)
    for root in (
        home / ".local" / "share" / "fnm" / "node-versions",
        home / ".fnm" / "node-versions",
    ):
        if root.is_dir():
            candidates.extend(
                entry / "installation" / "bin"
                for entry in sorted(root.iterdir(), reverse=True)
                if entry.is_dir()
            )
    return candidates


def search_path_dirs(extra: list[Path] | None = None) -> list[str]:
    """Build a PATH that works for GUI launches where shell init never ran."""

    home = Path.home()
    ordered: list[Path] = []
    ordered.extend(extra or [])
    ordered.append(Path.cwd() / "node_modules" / ".bin")
    ordered.extend(_path_candidates(home))
    existing = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    ordered.extend(existing)
    seen: set[str] = set()
    result: list[str] = []
    for path in ordered:
        value = str(path)
        if value in seen or not path.is_dir():
            continue
        seen.add(value)
        result.append(value)
    return result


def _npx_candidates(home: Path) -> list[Path]:
    cache = home / ".npm" / "_npx"
    if not cache.is_dir():
        return []
    candidates = list(cache.glob("*/node_modules/.bin/dsh"))
    candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    return candidates


def resolve_dsh(explicit: str | None = None) -> str | None:
    """Find the ``dsh`` executable, including npm/nvm installs hidden from GUI PATH."""

    value = explicit or os.environ.get("DSH_DESKTOP_DSH")
    if value:
        expanded = Path(value).expanduser()
        if expanded.parent != Path(""):
            if expanded.is_file() and os.access(expanded, os.X_OK):
                return str(expanded.resolve())
            found = shutil.which(value)
            return found
        found = shutil.which(value)
        return found

    env_path = os.pathsep.join(search_path_dirs())
    found = shutil.which("dsh", path=env_path)
    if found:
        return found
    home = Path.home()
    for candidate in (
        home / ".local" / "bin" / "dsh",
        home / ".npm-global" / "bin" / "dsh",
        home / "node_modules" / ".bin" / "dsh",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    for candidate in _npx_candidates(home):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


class HostManager:
    """Start, observe, and stop one DSH Web host (or attach to an existing one)."""

    def __init__(self, spec: HostSpec):
        self.spec = spec
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._url: str | None = None
        self._error: str | None = None
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._logs: deque[str] = deque(maxlen=300)
        self._readers: list[threading.Thread] = []
        self._resolved_command: list[str] = []
        self._resolved_dsh: str | None = None
        self._environment: dict[str, str] | None = None
        self._aborted = threading.Event()

    # ------------------------------------------------------------------ state
    @property
    def managed(self) -> bool:
        return self.spec.url is None

    @property
    def url(self) -> str | None:
        with self._lock:
            return self._url

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    @property
    def logs(self) -> str:
        with self._lock:
            return "\n".join(self._logs)

    @property
    def command(self) -> list[str]:
        with self._lock:
            return list(self._resolved_command)

    @property
    def dsh_path(self) -> str | None:
        with self._lock:
            return self._resolved_dsh

    @property
    def pid(self) -> int | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc.pid
            return None

    def is_running(self) -> bool:
        if not self.managed:
            return self._url is not None
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    # ----------------------------------------------------------------- start
    def start(self) -> str:
        """Start the managed host, or return an attached URL, waiting until ready."""

        if self._aborted.is_set():
            raise HostError("The host start was cancelled before it began.")
        if not self.managed:
            self._url = validate_url(self.spec.url or "")
            return self._url

        dsh = resolve_dsh(self.spec.dsh)
        if not dsh:
            raise HostError(
                "Could not find the `dsh` command. Install DeepSeek Harness with "
                "`npm install -g @deepseek-ai/dsh`, or pass --dsh /path/to/dsh."
            )
        cwd = Path(self.spec.cwd).expanduser()
        try:
            cwd = cwd.resolve()
        except OSError:
            pass
        if not cwd.is_dir():
            raise HostError(f"Working directory does not exist: {cwd}")
        if not (0 <= self.spec.port <= 65535):
            raise HostError(f"Port must be between 0 and 65535, got {self.spec.port}")
        assert_port_available(self.spec.port)

        extra = [str(arg) for arg in self.spec.extra_args]
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join(
            search_path_dirs([Path(dsh).parent, cwd / "node_modules" / ".bin"])
        )
        self._environment = env
        command = [
            dsh,
            "--profile",
            self.spec.profile,
            "--no-open",
            "--port",
            str(self.spec.port),
            *extra,
        ]

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise HostError("A harness host is already running for this shell.")
            self._resolved_dsh = dsh
            self._resolved_command = command
            self._error = None
            self._url = None
            self._logs.clear()
            self._ready.clear()
            self._stop_requested.clear()

        self._append_log(f"Starting: {' '.join(command)} (cwd {cwd})")
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            raise HostError(f"Could not run {dsh}: {exc}") from exc

        with self._lock:
            self._proc = proc
            self._readers = [
                threading.Thread(
                    target=self._drain,
                    args=(proc.stdout, "stdout"),
                    name="dsh-host-stdout",
                    daemon=True,
                ),
                threading.Thread(
                    target=self._drain,
                    args=(proc.stderr, "stderr"),
                    name="dsh-host-stderr",
                    daemon=True,
                ),
            ]
        for reader in self._readers:
            reader.start()

        if self._aborted.is_set():
            self._terminate(proc, graceful=True)
            with self._lock:
                self._proc = None
            raise HostError("The host start was cancelled.")

        ready = self._ready.wait(self.spec.startup_timeout)
        if ready and self.url:
            return self.url

        # Failure: make sure no half-started host is left around.
        proc = None
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                proc = self._proc
            self._error = self._error or "The DeepSeek Harness host did not start."
            failure = self._error
        self._terminate(proc, graceful=True)
        with self._lock:
            self._proc = None
        if failure == "The DeepSeek Harness host did not start." and not ready:
            failure = (
                f"Timed out after {self.spec.startup_timeout:g}s waiting for the "
                "DeepSeek Harness host."
            )
            self._error = failure
        raise HostError(failure)

    def _drain(self, stream, source: str) -> None:
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = _strip_ansi(raw_line).rstrip("\r\n")
                if not line:
                    continue
                self._append_log(redact_text(line))
                if source != "stdout" or self._url is not None:
                    continue
                found = extract_launch_url(line)
                if found:
                    with self._lock:
                        if self._url is None:
                            self._url = found
                    self._ready.set()
        except (OSError, ValueError) as exc:
            self._append_log(f"Host {source} reader stopped: {exc}")
        finally:
            try:
                stream.close()
            except Exception:
                pass
            if source == "stdout":
                with self._lock:
                    if self._url is None:
                        if self._error is None:
                            self._error = (
                                "The harness host exited before publishing its Web "
                                "address. Check the diagnostics below."
                            )
                        self._ready.set()

    def _append_log(self, line: str) -> None:
        if len(line) > 600:
            line = line[:597] + "..."
        with self._lock:
            self._logs.append(line)

    # ------------------------------------------------------------------ stop
    def stop(self) -> None:
        """Stop the managed host and reap its process group."""

        if not self.managed:
            self._aborted.set()
            self._url = None
            return
        self._aborted.set()
        self._stop_requested.set()
        with self._lock:
            proc = self._proc
            self._proc = None
        self._terminate(proc, graceful=True)
        with self._lock:
            self._url = None

    def _terminate(self, proc: subprocess.Popen[str] | None, *, graceful: bool) -> None:
        if proc is None:
            return
        if proc.poll() is None and graceful:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=self.spec.shutdown_timeout)
            except subprocess.TimeoutExpired:
                self._append_log(
                    "Host did not stop in time; sending SIGKILL to its process group."
                )
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        for reader in self._readers:
            reader.join(timeout=1)

    def with_spec(self, **changes) -> "HostManager":
        """Create a fresh manager.  Mainly useful for retries and tests."""

        return HostManager(replace(self.spec, **changes))
