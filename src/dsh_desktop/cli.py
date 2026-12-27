"""Command line interface for the desktop shell."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .host import DEFAULT_HOST_PORT, DEFAULT_PROFILE, DEFAULT_STARTUP_TIMEOUT


@dataclass(frozen=True)
class Options:
    url: str | None
    profile: str
    port: int
    dsh: str | None
    cwd: Path
    startup_timeout: float
    debug: bool
    no_background: bool
    minimized: bool = False
    doctor: bool = False
    json: bool = False
    test_host: bool = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-desktop",
        description=(
            "DeepSeek Harness Desktop — run the full DeepSeek Harness Web UI in a "
            "dedicated native GTK window instead of a browser tab."
        ),
    )
    parser.add_argument(
        "--url",
        metavar="URL",
        help=(
            "Attach to an already running DSH Web host (for example "
            "http://127.0.0.1:3080/?token=...). The shell then starts no host of its own."
        ),
    )
    parser.add_argument(
        "--dsh",
        metavar="PATH",
        help="Path to the dsh executable. Default: dsh from PATH (also found in nvm/npx installs).",
    )
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        help=f"DSH profile whose web app to serve (default: {DEFAULT_PROFILE}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_HOST_PORT,
        metavar="PORT",
        help=(
            "Loopback port for the managed host (default: "
            f"{DEFAULT_HOST_PORT}). Pass 0 to let the OS choose a free port for "
            "this run."
        ),
    )
    parser.add_argument(
        "--cwd",
        metavar="DIR",
        help="Working directory of the managed dsh process (default: current directory).",
    )
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=DEFAULT_STARTUP_TIMEOUT,
        metavar="SECONDS",
        help=f"Seconds to wait for the host to publish its URL (default: {DEFAULT_STARTUP_TIMEOUT:g}).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print host diagnostics and enable WebKit's inspector.",
    )
    parser.add_argument(
        "--no-background",
        action="store_true",
        help=(
            "Ignore an active dsh-desktop background host and start a local "
            "host for this window. Pair with --port 0 if the background host "
            "still occupies the default port."
        ),
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help=(
            "Start with the window hidden in the tray. Has no effect when the "
            "tray is disabled or unavailable, so the app can never become "
            "unreachable."
        ),
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help=(
            "Check the prerequisites for running the app, print one result per "
            "line with a fix, and exit. Uses no display and changes no DSH data."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            "With --doctor, print a machine-readable support report. Launch "
            "URLs and tokens are redacted."
        ),
    )
    parser.add_argument(
        "--test-host",
        action="store_true",
        help=(
            "With --doctor, also start the configured profile on an ephemeral "
            "loopback port, wait for its launch URL, then stop it. The normal "
            "3088 host is never touched."
        ),
    )
    parser.add_argument("--version", action="version", version=f"dsh-desktop {__version__}")
    return parser


def parse_args(argv: list[str] | None = None) -> Options:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.json and not args.doctor:
        parser.error("--json requires --doctor")
    if args.test_host and not args.doctor:
        parser.error("--test-host requires --doctor")
    return Options(
        url=args.url,
        profile=args.profile,
        port=args.port,
        dsh=args.dsh,
        cwd=Path(args.cwd).expanduser() if args.cwd else Path.cwd(),
        startup_timeout=args.startup_timeout,
        debug=args.debug,
        no_background=args.no_background,
        minimized=args.minimized,
        doctor=args.doctor,
        json=args.json,
        test_host=args.test_host,
    )
