"""Long-running DSH Host for the optional systemd background service.

Run by ``dsh-desktop-host`` under a user systemd unit.  It owns one DSH Web
process, publishes its tokenized loopback URL in the per-user runtime state
file, and keeps running until stopped or until the managed process exits.
This module deliberately has no GTK/WebKit imports.
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .host import (
    DEFAULT_HOST_PORT,
    DEFAULT_PROFILE,
    DEFAULT_STARTUP_TIMEOUT,
    HostError,
    HostManager,
    HostSpec,
    redact_url,
)
from .service_state import (
    ServiceLockError,
    clear_state,
    effective_dsh_home,
    service_lock,
    state_path,
    write_state,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-desktop-host",
        description=(
            "Run a supervised DSH Web host for DeepSeek Harness Desktop. "
            "Normally started by dsh-desktop-host.service."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_HOST_PORT,
        metavar="PORT",
        help=(
            f"Loopback port for the host (default: {DEFAULT_HOST_PORT}). "
            "Pass 0 to let the OS choose one."
        ),
    )
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        help=f"DSH profile to serve (default: {DEFAULT_PROFILE}).",
    )
    parser.add_argument("--dsh", metavar="PATH", help="Path to the dsh executable.")
    parser.add_argument(
        "--cwd",
        metavar="DIR",
        default=str(Path.home()),
        help="Working directory for the DSH host (default: the user's home).",
    )
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=DEFAULT_STARTUP_TIMEOUT,
        metavar="SECONDS",
        help=f"Seconds to wait for the DSH Web URL (default: {DEFAULT_STARTUP_TIMEOUT:g}).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print extra diagnostics, including recent DSH output on failure.",
    )
    parser.add_argument("--version", action="version", version=f"dsh-desktop-host {__version__}")
    return parser


def _print_host_logs(manager: HostManager, limit: int = 30) -> None:
    lines = manager.logs.splitlines()
    if not lines:
        return
    print("dsh-desktop-host: recent host output:", file=sys.stderr)
    for line in lines[-limit:]:
        print(f"  {line}", file=sys.stderr)


def _start_with_cancellation(
    manager: HostManager,
    stop_event: threading.Event,
) -> tuple[str | None, BaseException | None, bool]:
    """Start the host without making shutdown wait for the startup timeout."""

    outcome: dict[str, object] = {}
    done = threading.Event()

    def worker() -> None:
        try:
            outcome["url"] = manager.start()
        except BaseException as exc:  # surfaced to the main thread below
            outcome["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=worker, name="dsh-host-start", daemon=True)
    thread.start()
    while not done.wait(0.1):
        if stop_event.is_set():
            # HostManager handles stop-during-start by aborting the process
            # group and unblocking its start() waiter.
            manager.stop()
            done.wait(5)
            return None, None, True
    if "error" in outcome:
        error = outcome["error"]
        return None, error if isinstance(error, BaseException) else HostError(str(error)), False
    return str(outcome.get("url") or ""), None, False


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    spec = HostSpec(
        profile=args.profile,
        port=args.port,
        dsh=args.dsh,
        cwd=Path(args.cwd).expanduser(),
        startup_timeout=args.startup_timeout,
    )
    manager = HostManager(spec)
    stop_event = threading.Event()

    def request_stop(_signum=None, _frame=None) -> None:
        stop_event.set()

    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(signum, request_stop)
        except (ValueError, OSError):
            pass

    try:
        with service_lock():
            try:
                clear_state()
                url, error, cancelled = _start_with_cancellation(manager, stop_event)
                if cancelled:
                    return 0
                if error is not None or not url:
                    message = str(error) if error is not None else "The host did not publish its Web URL."
                    print(f"dsh-desktop-host: {message}", file=sys.stderr, flush=True)
                    if args.debug:
                        _print_host_logs(manager)
                    return 1
                if stop_event.is_set():
                    return 0

                port = urlsplit(url).port or args.port
                try:
                    write_state(
                        url,
                        port,
                        profile=args.profile,
                        dsh_home=str(effective_dsh_home()),
                    )
                except (OSError, ValueError) as exc:
                    print(
                        f"dsh-desktop-host: could not publish state {state_path()}: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    return 1

                print(
                    f"dsh-desktop-host: DSH background host ready at {redact_url(url)}",
                    flush=True,
                )
                while not stop_event.wait(1.0):
                    if not manager.is_running():
                        print(
                            "dsh-desktop-host: the DSH process exited unexpectedly",
                            file=sys.stderr,
                            flush=True,
                        )
                        if args.debug:
                            _print_host_logs(manager)
                        return 1
                return 0
            finally:
                manager.stop()
                clear_state()
    except ServiceLockError as exc:
        print(f"dsh-desktop-host: {exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
