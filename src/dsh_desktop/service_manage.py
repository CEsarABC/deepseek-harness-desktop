"""Install and control the optional systemd background host.

Both ``install.sh --with-service`` and the desktop app call this module, so the
same unit template, user unit path and systemctl sequences are used everywhere.
It never runs as root and never touches a Host that is not owned by the
``dsh-desktop-host.service`` unit.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .paths import ASSETS_DIR, PROJECT_ROOT
from .service_state import active_service, clear_state, read_state

SERVICE_NAME = "dsh-desktop-host.service"
UNIT_TEMPLATE_NAME = "dsh-desktop-host.service.in"
DEFAULT_WAIT_SECONDS = 15.0
SYSTEMCTL_TIMEOUT = 15.0


def systemd_user_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    return base / "systemd" / "user"


def unit_path() -> Path:
    return systemd_user_dir() / SERVICE_NAME


def unit_template_path() -> Path:
    return ASSETS_DIR / UNIT_TEMPLATE_NAME


def host_executable() -> Path:
    """The background-host launcher belonging to this app tree."""

    return PROJECT_ROOT / "bin" / "dsh-desktop-host"


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    output: str = ""
    returncode: int | None = None


@dataclass(frozen=True)
class ServiceStatus:
    installed: bool
    systemd_available: bool
    active: bool
    enabled: bool
    port: int | None = None
    profile: str | None = None
    external_host: bool = False

    @property
    def state(self) -> str:
        if not self.installed:
            return "not-installed"
        if not self.systemd_available:
            return "unavailable"
        if self.active:
            return "active" if self.port is not None else "starting"
        if self.external_host:
            return "external"
        return "stopped"

    @property
    def label(self) -> str:
        state = self.state
        if state == "not-installed":
            return "Not installed"
        if state == "unavailable":
            return "Installed; user systemd is unavailable"
        if state == "active":
            return f"Active on port {self.port}"
        if state == "starting":
            return "Active; waiting for the Host URL"
        if state == "external":
            return "Installed, stopped; another background host is running"
        return "Installed, stopped"


@dataclass(frozen=True)
class ServiceResult:
    ok: bool
    action: str
    message: str
    status: ServiceStatus
    hints: tuple[str, ...] = ()
    fatal: bool = False


def render_unit(executable: str, template_text: str | None = None) -> str:
    """Render the user unit for *executable*, escaping systemd metacharacters."""

    if not executable:
        raise ValueError("The service executable path is empty.")
    path = Path(executable).expanduser()
    if not path.is_absolute():
        raise ValueError("The service executable path must be absolute.")
    value = str(path)
    if any(character in value for character in "\n\r\x00\"\\"):
        raise ValueError(
            "The service executable path contains characters a systemd unit cannot quote safely."
        )
    escaped = value.replace("%", "%%").replace("$", "$$")
    if template_text is None:
        template_text = unit_template_path().read_text(encoding="utf-8")
    if "@EXEC@" not in template_text:
        raise ValueError("The systemd unit template has no @EXEC@ placeholder.")
    return template_text.replace("@EXEC@", escaped)


def install_unit(executable: str, *, template_text: str | None = None) -> Path:
    """Write the user unit atomically; returns its path."""

    destination = unit_path()
    text = render_unit(executable, template_text)
    destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if destination.is_symlink():
        raise OSError(f"Refusing to replace symlinked user unit: {destination}")
    temporary = destination.with_name(destination.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    try:
        os.chmod(temporary, 0o644)
    except OSError:
        pass
    os.replace(temporary, destination)
    return destination


def _run_systemctl(*args: str, timeout: float = SYSTEMCTL_TIMEOUT) -> CommandResult:
    command = ["systemctl", "--user", *args]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(False, f"systemctl {' '.join(args)} timed out", None)
    except OSError as exc:
        return CommandResult(False, str(exc), None)
    return CommandResult(
        completed.returncode == 0,
        (completed.stdout or "").strip(),
        completed.returncode,
    )


def systemd_available() -> tuple[bool, str]:
    if shutil.which("systemctl") is None:
        return False, "systemctl was not found on PATH."
    result = _run_systemctl("show-environment", timeout=5)
    if result.ok:
        return True, "The user systemd manager is available."
    return False, "The user systemd manager is not available (systemctl --user failed)."


def is_installed() -> bool:
    return unit_path().is_file()


def is_active() -> bool:
    return _run_systemctl("is-active", "--quiet", SERVICE_NAME).ok


def is_enabled() -> bool:
    return _run_systemctl("is-enabled", SERVICE_NAME).ok


def _current_host():
    try:
        return active_service()
    except Exception:
        return None


def service_status(*, check_systemd: bool = True) -> ServiceStatus:
    installed = is_installed()
    available, _reason = systemd_available() if check_systemd else (True, "")
    active = bool(available and is_active())
    enabled = bool(available and is_enabled())
    host = None
    external = False
    if active:
        hold = _current_host()
        host = hold if hold is not None else read_state()
    else:
        hold = _current_host()
        host = hold
        external = hold is not None
    return ServiceStatus(
        installed=installed,
        systemd_available=available,
        active=active,
        enabled=enabled,
        port=host.port if host is not None else None,
        profile=host.profile if host is not None else None,
        external_host=external,
    )


def systemd_hints() -> tuple[str, ...]:
    return (
        "systemctl --user status dsh-desktop-host.service",
        "journalctl --user -u dsh-desktop-host.service -n 50 --no-pager",
        "Check that no other DSH host is using port 3088, then try again.",
    )


def _readiness_message(reason: str) -> str:
    if reason == "inactive":
        return "The background host service did not stay running."
    return "The background host service did not become ready in time."


def _wait_ready(timeout: float) -> tuple[bool, str]:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not is_active():
            return False, "inactive"
        if read_state() is not None:
            return True, "ready"
        if time.monotonic() >= deadline:
            return False, "timeout"
        time.sleep(0.2)


def _wait_stopped(timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    while is_active():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    return True


def _failure(
    action: str,
    message: str,
    hints: tuple[str, ...] = (),
    *,
    fatal: bool = False,
) -> ServiceResult:
    return ServiceResult(
        ok=False,
        action=action,
        message=message,
        status=service_status(),
        hints=hints,
        fatal=fatal,
    )


def enable_service(
    executable: str,
    *,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    restart_if_active: bool = True,
) -> ServiceResult:
    """Install the unit, enable it at login, start it and wait for the Host."""

    launcher = Path(executable).expanduser()
    if not launcher.is_file():
        return _failure(
            "enable",
            f"The background host launcher was not found: {launcher}",
        )
    available, availability_message = systemd_available()
    try:
        unit = install_unit(str(launcher))
    except (OSError, ValueError) as exc:
        return _failure(
            "enable",
            f"Could not install the systemd user unit at {unit_path()}: {exc}",
            fatal=True,
        )
    if not available:
        return _failure(
            "enable",
            (
                f"{availability_message} The unit was installed at {unit}, but it "
                "could not be enabled or started."
            ),
        )
    active = is_active()
    if not active and _current_host() is not None:
        return _failure(
            "enable",
            (
                "A background host that is not managed by dsh-desktop-host.service "
                "is already running. Stop it before enabling the service."
            ),
            ("Stop the other background host, then try again.",),
        )
    _run_systemctl("daemon-reload")
    enabled = _run_systemctl("enable", SERVICE_NAME)
    if not enabled.ok:
        return _failure(
            "enable",
            "Could not enable dsh-desktop-host.service.",
            systemd_hints(),
        )
    if active and not restart_if_active:
        ready, reason = _wait_ready(wait_seconds)
        if ready:
            return ServiceResult(
                True,
                "enable",
                "The background host service is enabled and ready.",
                service_status(),
            )
        return _failure("enable", _readiness_message(reason), systemd_hints())

    # Force a fresh state file so "ready" means this service instance published
    # a URL, not that a stale file happened to exist.
    clear_state()
    verb = "restart" if active else "start"
    started = _run_systemctl(verb, SERVICE_NAME)
    if not started.ok:
        return _failure("enable", f"Could not {verb} dsh-desktop-host.service.", systemd_hints())
    ready, reason = _wait_ready(wait_seconds)
    if ready:
        return ServiceResult(
            True,
            "enable",
            "The background host service is enabled and ready.",
            service_status(),
        )
    return _failure("enable", _readiness_message(reason), systemd_hints())


def restart_service(*, wait_seconds: float = DEFAULT_WAIT_SECONDS) -> ServiceResult:
    if not is_installed():
        return _failure(
            "restart",
            "The background host service is not installed. Enable it first.",
        )
    available, availability_message = systemd_available()
    if not available:
        return _failure("restart", availability_message)
    if not is_active() and _current_host() is not None:
        return _failure(
            "restart",
            (
                "A background host that is not managed by dsh-desktop-host.service "
                "is already running. Stop it before restarting the service."
            ),
            ("Stop the other background host, then try again.",),
        )
    _run_systemctl("daemon-reload")
    clear_state()
    started = _run_systemctl("restart", SERVICE_NAME)
    if not started.ok:
        return _failure(
            "restart",
            "Could not restart dsh-desktop-host.service.",
            systemd_hints(),
        )
    ready, reason = _wait_ready(wait_seconds)
    if ready:
        return ServiceResult(
            True,
            "restart",
            "The background host service restarted and is ready.",
            service_status(),
        )
    return _failure("restart", _readiness_message(reason), systemd_hints())


def stop_service(*, wait_seconds: float = DEFAULT_WAIT_SECONDS) -> ServiceResult:
    """Stop the user unit without changing whether it starts at login."""

    available, availability_message = systemd_available()
    if not available:
        return _failure("stop", availability_message)
    if not is_installed():
        return _failure("stop", "The background host service is not installed.")
    result = _run_systemctl("stop", SERVICE_NAME)
    if not result.ok:
        return _failure(
            "stop",
            "Could not stop dsh-desktop-host.service.",
            systemd_hints(),
        )
    if not _wait_stopped(wait_seconds):
        return _failure(
            "stop",
            "The background host service is still running after the stop request.",
            systemd_hints(),
        )
    return ServiceResult(
        True,
        "stop",
        "The background host service is stopped.",
        service_status(),
    )


def disable_service(*, wait_seconds: float = DEFAULT_WAIT_SECONDS) -> ServiceResult:
    available, availability_message = systemd_available()
    if not available:
        return _failure("disable", availability_message)
    if not is_installed():
        return _failure("disable", "The background host service is not installed.")
    result = _run_systemctl("disable", "--now", SERVICE_NAME)
    if not result.ok:
        return _failure(
            "disable",
            "Could not stop and disable dsh-desktop-host.service.",
            systemd_hints(),
        )
    if not _wait_stopped(wait_seconds):
        return _failure(
            "disable",
            "The background host service is still running after the stop request.",
            systemd_hints(),
        )
    return ServiceResult(
        True,
        "disable",
        "The background host service is stopped and disabled.",
        service_status(),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m dsh_desktop.service_manage",
        description=(
            "Install and manage the optional dsh-desktop-host.service user unit. "
            "No root is needed."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    install = subparsers.add_parser(
        "install-service",
        help="Install the unit, enable it at login, start it and wait until it is ready.",
    )
    install.add_argument("--executable", required=True, help="Absolute path to bin/dsh-desktop-host.")
    install.add_argument(
        "--wait",
        type=float,
        default=DEFAULT_WAIT_SECONDS,
        metavar="SECONDS",
        help=f"Seconds to wait for the Host to publish its URL (default: {DEFAULT_WAIT_SECONDS:g}).",
    )
    install.add_argument(
        "--no-restart",
        action="store_true",
        help="If the service is already running, enable it without restarting it.",
    )

    disable = subparsers.add_parser("disable-service", help="Stop and disable the user unit.")
    disable.add_argument("--wait", type=float, default=DEFAULT_WAIT_SECONDS, metavar="SECONDS")

    restart = subparsers.add_parser("restart-service", help="Restart the user unit and wait until ready.")
    restart.add_argument("--wait", type=float, default=DEFAULT_WAIT_SECONDS, metavar="SECONDS")

    subparsers.add_parser("status", help="Print the background-host status.")
    return parser


def _print_status() -> int:
    status = service_status()
    print(f"Background host: {status.label}")
    print(f"User unit installed: {'yes' if status.installed else 'no'}")
    print(f"Enabled at login: {'yes' if status.enabled else 'no'}")
    print(f"User systemd available: {'yes' if status.systemd_available else 'no'}")
    if status.external_host:
        print("Another background host is running outside dsh-desktop-host.service.")
    print(f"User unit path: {unit_path()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return _print_status()
    if args.command == "install-service":
        result = enable_service(
            args.executable,
            wait_seconds=args.wait,
            restart_if_active=not args.no_restart,
        )
    elif args.command == "disable-service":
        result = disable_service(wait_seconds=args.wait)
    else:
        result = restart_service(wait_seconds=args.wait)
    print(result.message)
    for hint in result.hints:
        print(f"  {hint}")
    if args.command == "install-service":
        # install.sh historically warned and continued when systemd could not
        # become ready; only a unit-write failure is fatal for that path.
        return 1 if result.fatal else 0
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
