"""Headless prerequisite checks and support reports for ``--doctor``.

This module deliberately imports no GTK/WebKit modules.  The shell can run it
before it has created a window (or from a terminal when GTK is missing), and
the unit tests can exercise the checks without a display.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit

from . import __version__
from .host import (
    DEFAULT_PROFILE,
    DEFAULT_STARTUP_TIMEOUT,
    HostManager,
    HostSpec,
    redact_text,
    redact_url,
    resolve_dsh,
    search_path_dirs,
)

MIN_PYTHON = (3, 10)
OK = "ok"
FAIL = "fail"
WARN = "warn"
DSH_INSTALL_COMMAND = "npm install -g @deepseek-ai/dsh"
GENERIC_REQUIREMENTS_URL = "https://github.com/CEsarABC/deepseek-harness-desktop#requirements"


@dataclass(frozen=True)
class DistroInfo:
    """The small part of ``/etc/os-release`` that package hints need."""

    id: str = ""
    name: str = ""
    id_like: tuple[str, ...] = ()
    family: str | None = None

    @property
    def label(self) -> str:
        return self.name or self.id or "unknown Linux distribution"


_FAMILY_IDS = {
    "fedora": "fedora",
    "rhel": "fedora",
    "centos": "fedora",
    "rocky": "fedora",
    "almalinux": "fedora",
    "debian": "debian",
    "ubuntu": "debian",
    "linuxmint": "debian",
    "elementary": "debian",
    "pop": "debian",
    "arch": "arch",
    "manjaro": "arch",
    "endeavouros": "arch",
    "opensuse": "suse",
    "opensuse-leap": "suse",
    "opensuse-tumbleweed": "suse",
    "sles": "suse",
    "sled": "suse",
    "suse": "suse",
}

_FAMILY_NAMES = {
    "fedora": "Fedora",
    "debian": "Debian/Ubuntu",
    "arch": "Arch",
    "suse": "openSUSE",
}

# Package names are the runtime pieces the app imports (PyGObject + GTK 3 +
# WebKitGTK 4.1).  The commands are shown, never executed by the app.
_PACKAGE_COMMANDS = {
    "python": {
        "fedora": "sudo dnf install python3",
        "debian": "sudo apt install python3",
        "arch": "sudo pacman -S python",
        "suse": "sudo zypper install python3",
    },
    "gtk": {
        "fedora": "sudo dnf install python3-gobject gtk3 webkit2gtk4.1",
        "debian": "sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1",
        "arch": "sudo pacman -S python-gobject gtk3 webkit2gtk-4.1",
        "suse": (
            "sudo zypper install python3-gobject gtk3 libwebkit2gtk-4_1-0 "
            "typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1"
        ),
    },
    "node": {
        "fedora": "sudo dnf install nodejs npm",
        "debian": "sudo apt install nodejs npm",
        "arch": "sudo pacman -S nodejs npm",
        "suse": "sudo zypper install nodejs npm",
    },
}


def parse_os_release(text: str) -> dict[str, str]:
    """Parse the simple KEY=VALUE form used by ``/etc/os-release``."""

    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def distro_family(identifier: str, id_like: Iterable[str] = ()) -> str | None:
    """Map a distro id (or one of its ``ID_LIKE`` entries) to a hint family."""

    candidates = [identifier.strip().lower()]
    candidates.extend(str(item).strip().lower() for item in id_like if str(item).strip())
    for candidate in candidates:
        family = _FAMILY_IDS.get(candidate)
        if family:
            return family
    return None


def detect_distro(path: str | Path = "/etc/os-release") -> DistroInfo:
    """Read the distro identity; an unreadable file is not an error."""

    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    values = parse_os_release(text)
    identifier = values.get("ID", "")
    id_like = tuple(part for part in values.get("ID_LIKE", "").split() if part)
    return DistroInfo(
        id=identifier,
        name=values.get("PRETTY_NAME") or values.get("NAME") or identifier,
        id_like=id_like,
        family=distro_family(identifier, id_like),
    )


def family_name(family: str | None) -> str:
    return _FAMILY_NAMES.get(family or "", "generic")


def install_command(kind: str, distro: DistroInfo) -> str | None:
    """Return the copyable install command for *kind* on this distro."""

    return _PACKAGE_COMMANDS.get(kind, {}).get(distro.family or "")


def _fix_for(kind: str, distro: DistroInfo, fallback_noun: str) -> str:
    command = install_command(kind, distro)
    if command:
        return f"{command}  (for {family_name(distro.family)}; then run this check again)"
    return (
        f"Install {fallback_noun} for your distribution; see the README Requirements "
        f"at {GENERIC_REQUIREMENTS_URL}."
    )


@dataclass(frozen=True)
class CheckResult:
    id: str
    title: str
    status: str
    required: bool
    message: str
    fix: str | None = None
    detail: str | None = None

    @property
    def failed(self) -> bool:
        return self.status == FAIL


@dataclass(frozen=True)
class DoctorReport:
    checks: tuple[CheckResult, ...]
    distro: DistroInfo
    app_version: str = __version__
    generated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    @property
    def ok(self) -> bool:
        return not any(check.required and check.status == FAIL for check in self.checks)

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1

    @property
    def counts(self) -> tuple[int, int, int]:
        passed = sum(1 for check in self.checks if check.status == OK)
        failed = sum(1 for check in self.checks if check.status == FAIL)
        warnings = sum(1 for check in self.checks if check.status == WARN)
        return passed, failed, warnings


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    output: str = ""
    returncode: int | None = None


def _one_line(text: str, *, limit: int = 800) -> str:
    value = " ".join(str(text).split())
    if len(value) > limit:
        value = value[: limit - 3] + "..."
    return value


def _first_line(text: str) -> str:
    for line in str(text).splitlines():
        line = line.strip()
        if line:
            return _one_line(line, limit=240)
    return ""


def _result(
    identifier: str,
    title: str,
    status: str,
    required: bool,
    message: str,
    *,
    fix: str | None = None,
    detail: str | None = None,
) -> CheckResult:
    """Create a result with every user-visible string redacted and one-lined."""

    return CheckResult(
        id=identifier,
        title=title,
        status=status,
        required=required,
        message=_one_line(redact_text(message)),
        fix=_one_line(redact_text(fix)) if fix else None,
        detail=redact_text(str(detail)) if detail else None,
    )


# ---------------------------------------------------------------- probes
def _run_command(
    argv: list[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
) -> CommandResult:
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(False, f"timed out after {timeout:g}s", None)
    except OSError as exc:
        return CommandResult(False, str(exc), None)
    output = (completed.stdout or "").strip()
    if len(output) > 4000:
        output = output[-4000:]
    return CommandResult(completed.returncode == 0, output, completed.returncode)


def _probe_gtk() -> tuple[bool, str]:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gtk, WebKit2  # noqa: F401
    except (ImportError, ValueError, OSError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return True, "PyGObject, GTK 3 and WebKitGTK 4.1 are importable"


def _resolve_dsh(explicit: str | None) -> str | None:
    return resolve_dsh(explicit)


def _probe_node() -> str | None:
    path = os.pathsep.join(search_path_dirs())
    return shutil.which("node", path=path) or shutil.which("node")


def _probe_systemd() -> tuple[bool, str]:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return False, "systemctl was not found"
    result = _run_command(
        [systemctl, "--user", "show-environment"],
        timeout=5,
    )
    if result.ok:
        return True, "the user systemd manager is available"
    return False, "the user systemd manager did not respond"


def _command_env(executable: str) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(search_path_dirs([Path(executable).parent]))
    return env


# ---------------------------------------------------------------- checks
def check_python(
    distro: DistroInfo,
    *,
    version: tuple[int, int] | None = None,
) -> CheckResult:
    version = version or (sys.version_info.major, sys.version_info.minor)
    version_text = platform.python_version()
    if version >= MIN_PYTHON:
        return _result(
            "python",
            "Python 3.10+",
            OK,
            True,
            f"Python {version_text} is available.",
        )
    return _result(
        "python",
        "Python 3.10+",
        FAIL,
        True,
        f"Python {version[0]}.{version[1]} is too old; Python 3.10 or newer is required.",
        fix=_fix_for("python", distro, "Python 3.10 or newer"),
    )


def check_gtk(
    distro: DistroInfo,
    *,
    probe: Callable[[], tuple[bool, str]] | None = None,
) -> CheckResult:
    probe = probe or _probe_gtk
    try:
        ok, detail = probe()
    except Exception as exc:  # a probe should not crash the report
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    if ok:
        return _result(
            "gtk",
            "PyGObject, GTK 3 and WebKitGTK 4.1",
            OK,
            True,
            detail,
        )
    return _result(
        "gtk",
        "PyGObject, GTK 3 and WebKitGTK 4.1",
        FAIL,
        True,
        "GTK 3 and WebKitGTK 4.1 are not importable in this Python.",
        fix=_fix_for(
            "gtk",
            distro,
            "PyGObject, GTK 3 and WebKitGTK 4.1",
        ),
        detail=detail,
    )


def check_dsh(
    distro: DistroInfo,
    explicit: str | None = None,
    *,
    resolve: Callable[[str | None], str | None] | None = None,
    run: Callable[..., CommandResult] | None = None,
) -> CheckResult:
    resolve = resolve or _resolve_dsh
    run = run or _run_command
    path = resolve(explicit)
    if not path:
        return _result(
            "dsh",
            "DeepSeek Harness CLI (dsh)",
            FAIL,
            True,
            "The `dsh` command was not found on PATH or in the usual npm/nvm/npx locations.",
            fix=(
                f"Install DeepSeek Harness: {DSH_INSTALL_COMMAND} "
                "(or pass --dsh /path/to/dsh, then run this check again)."
            ),
        )
    result = run([path, "--version"], timeout=20, env=_command_env(path))
    if result.ok and result.output.strip():
        return _result(
            "dsh",
            "DeepSeek Harness CLI (dsh)",
            OK,
            True,
            f"{_first_line(result.output)} ({path})",
            detail=result.output,
        )
    return _result(
        "dsh",
        "DeepSeek Harness CLI (dsh)",
        FAIL,
        True,
        f"`dsh` was found at {path}, but `dsh --version` failed.",
        fix=(
            "Check that Node.js is installed, then run `dsh --version` in a terminal "
            "and fix the error it reports."
        ),
        detail=result.output or f"exit status {result.returncode}",
    )


def check_node(
    distro: DistroInfo,
    *,
    resolve: Callable[[], str | None] | None = None,
    run: Callable[..., CommandResult] | None = None,
) -> CheckResult:
    resolve = resolve or _probe_node
    run = run or _run_command
    path = resolve()
    if not path:
        return _result(
            "node",
            "Node.js",
            FAIL,
            True,
            "Node.js was not found, but the DSH CLI runs on Node.js.",
            fix=_fix_for("node", distro, "Node.js"),
        )
    result = run([path, "--version"], timeout=15, env=_command_env(path))
    if result.ok and result.output.strip():
        return _result(
            "node",
            "Node.js",
            OK,
            True,
            f"{_first_line(result.output)} ({path})",
            detail=result.output,
        )
    return _result(
        "node",
        "Node.js",
        FAIL,
        True,
        f"Node.js was found at {path}, but `node --version` failed.",
        fix=_fix_for("node", distro, "Node.js"),
        detail=result.output or f"exit status {result.returncode}",
    )


def check_systemd(
    *,
    probe: Callable[[], tuple[bool, str]] | None = None,
) -> CheckResult:
    probe = probe or _probe_systemd
    try:
        available, detail = probe()
    except Exception as exc:
        available, detail = False, f"{type(exc).__name__}: {exc}"
    if available:
        return _result(
            "systemd",
            "systemd user manager (optional)",
            OK,
            False,
            detail or "The user systemd manager is available.",
        )
    return _result(
        "systemd",
        "systemd user manager (optional)",
        WARN,
        False,
        (
            f"{detail or 'The user systemd manager is not available'}; the optional "
            "background host cannot start at login, but the app still works in managed mode."
        ),
        fix=(
            "Log in to a normal graphical user session (or start a user systemd manager) "
            "and run this check again."
        ),
    )


def check_host(
    profile: str = DEFAULT_PROFILE,
    *,
    dsh: str | None = None,
    cwd: Path | str | None = None,
    startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
    manager_factory: Callable[[HostSpec], HostManager] | None = None,
) -> CheckResult:
    """Start the configured Web host on an ephemeral port and stop it again.

    Port 0 is always used here, so the check never touches the canonical 3088
    host.  The result intentionally contains no launch URL; only the port and
    redacted diagnostics are reported.
    """

    factory = manager_factory or HostManager
    spec = HostSpec(
        profile=profile,
        port=0,
        dsh=dsh,
        cwd=Path(cwd).expanduser() if cwd is not None else Path.cwd(),
        startup_timeout=startup_timeout,
    )
    manager = factory(spec)
    url: str | None = None
    error: str | None = None
    try:
        url = manager.start()
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            manager.stop()
        except Exception:
            pass
    logs = getattr(manager, "logs", "")
    if error or not url:
        return _result(
            "host",
            "Host start test (ephemeral port)",
            FAIL,
            True,
            f"The Host did not start on an ephemeral loopback port: {error or 'no launch URL was published'}",
            fix=(
                f"Run `dsh --profile {profile} --no-open --port 0` in a terminal "
                "and fix the error it reports."
            ),
            detail=logs,
        )
    port: int | None = None
    try:
        port = urlsplit(url).port
    except ValueError:
        port = None
    return _result(
        "host",
        "Host start test (ephemeral port)",
        OK,
        True,
        (
            "The Host started and published a launch URL"
            + (f" on port {port}" if port else "")
            + ", then stopped cleanly."
        ),
        detail=f"Launch URL (token redacted): {redact_url(url)}",
    )


# ---------------------------------------------------------------- report
def run_checks(
    *,
    profile: str = DEFAULT_PROFILE,
    dsh: str | None = None,
    cwd: Path | str | None = None,
    startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
    include_host: bool = False,
    include_host_runtime: bool = True,
    distro: DistroInfo | None = None,
) -> DoctorReport:
    """Run all prerequisites checks and return a redacted report."""

    info = distro or detect_distro()
    checks: list[CheckResult] = [
        check_python(info),
        check_gtk(info),
    ]
    if include_host_runtime:
        checks.extend(
            [
                check_dsh(info, dsh),
                check_node(info),
            ]
        )
    checks.append(check_systemd())
    if include_host:
        checks.append(
            check_host(
                profile,
                dsh=dsh,
                cwd=cwd,
                startup_timeout=startup_timeout,
            )
        )
    return DoctorReport(checks=tuple(checks), distro=info)


def failure_report(message: str, *, distro: DistroInfo | None = None) -> DoctorReport:
    """Represent an unexpected exception from the checks as a failed report."""

    info = distro or detect_distro()
    check = _result(
        "doctor",
        "Prerequisite check",
        FAIL,
        True,
        f"The prerequisite check did not complete: {message}",
        fix="Run `dsh-desktop --doctor` in a terminal to see the full report.",
    )
    return DoctorReport(checks=(check,), distro=info)


def format_text(report: DoctorReport) -> str:
    """Render the terminal report: one check per line plus an inline fix."""

    lines = [
        f"DeepSeek Harness Desktop {report.app_version} — prerequisite report",
        f"Detected: {report.distro.label}"
        + (
            f" ({family_name(report.distro.family)})"
            if report.distro.family
            else " (using generic package hints)"
        ),
        "",
    ]
    tags = {OK: "PASS", FAIL: "FAIL", WARN: "WARN"}
    for check in report.checks:
        line = f"{tags.get(check.status, check.status.upper()):4} {check.title} — {check.message}"
        if check.fix and check.status != OK:
            line += f" Fix: {check.fix}"
        lines.append(_one_line(line, limit=2000))
    passed, failed, warnings = report.counts
    lines.append("")
    lines.append(
        f"Result: {passed} passed, {failed} failed, {warnings} warning"
        f"{'s' if warnings != 1 else ''}."
    )
    if report.ok:
        lines.append("All required checks passed.")
    else:
        lines.append("One or more required checks failed; fix them and run this check again.")
    return redact_text("\n".join(lines))


def _redact_json_value(value):
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {key: _redact_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_json_value(item) for item in value]
    return value


def to_json(report: DoctorReport) -> str:
    """Return a support-friendly JSON report with every token-length string redacted."""

    passed, failed, warnings = report.counts
    payload = {
        "report": "dsh-desktop-doctor",
        "app_version": report.app_version,
        "generated_at": report.generated_at,
        "ok": report.ok,
        "exit_code": report.exit_code,
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "distro": {
            "id": report.distro.id,
            "name": report.distro.name,
            "family": report.distro.family,
        },
        "summary": {"passed": passed, "failed": failed, "warnings": warnings},
        "checks": [
            {
                "id": check.id,
                "title": check.title,
                "status": check.status,
                "required": check.required,
                "message": check.message,
                "fix": check.fix,
                "detail": check.detail,
            }
            for check in report.checks
        ],
    }
    return json.dumps(_redact_json_value(payload), indent=2, sort_keys=True)


def launcher_log_path() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    return base / "dsh-desktop" / "launcher.log"


def write_launcher_log(content: str) -> Path | None:
    """Write a private, redacted launcher diagnostic; return None on failure."""

    path = launcher_log_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(redact_text(content) + "\n", encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
        return path
    except OSError:
        return None


def main(options) -> int:
    """Entry point used by ``main.py`` for ``--doctor`` (no GTK needed)."""

    try:
        report = run_checks(
            profile=options.profile,
            dsh=options.dsh,
            cwd=options.cwd,
            startup_timeout=options.startup_timeout,
            include_host=options.test_host,
        )
    except Exception as exc:
        report = failure_report(str(exc))
    if options.json:
        print(to_json(report))
    else:
        print(format_text(report))
    return report.exit_code
