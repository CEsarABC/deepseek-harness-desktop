"""Entry point for ``python -m dsh_desktop``."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from .cli import parse_args


def _show_desktop_error(title: str, message: str) -> None:
    """Surface a startup error when there is no terminal to print it to."""

    if sys.stderr.isatty():
        return
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return
    candidates = [
        ("zenity", ["zenity", "--error", "--title", title, "--text", message, "--no-wrap"]),
        ("kdialog", ["kdialog", "--title", title, "--error", message]),
        ("xmessage", ["xmessage", "-center", "-title", title, message]),
    ]
    for program, argv in candidates:
        if shutil.which(program) is None:
            continue
        try:
            subprocess.run(argv, stdin=subprocess.DEVNULL, check=False)
        except OSError:
            continue
        return


def _missing_gui_report(exc: BaseException) -> tuple[str, str]:
    """Build the visible message and the full doctor report for a missing GTK."""

    try:
        from .doctor import failure_report, format_text, run_checks, write_launcher_log
    except Exception:  # pragma: no cover - the package itself is unreadable
        return (
            "DeepSeek Harness Desktop needs GTK 3, PyGObject and WebKitGTK 4.1.\n"
            f"Details: {exc}",
            "",
        )
    try:
        report = run_checks()
    except Exception as check_exc:
        report = failure_report(str(check_exc))
    report_text = format_text(report)
    check = next((item for item in report.checks if item.id == "gtk"), None)
    fix = (
        check.fix
        if check is not None and check.fix
        else "Install PyGObject, GTK 3 and WebKitGTK 4.1 for your distribution."
    )
    log_path = write_launcher_log(
        f"{report_text}\n\nLauncher error: {type(exc).__name__}: {exc}"
    )
    lines = [
        "DeepSeek Harness Desktop cannot start because GTK 3, PyGObject and "
        "WebKitGTK 4.1 are not available.",
        "",
        f"Fix: {fix}",
        "",
        "Run `dsh-desktop --doctor` in a terminal for the full prerequisite report.",
    ]
    if log_path is not None:
        lines.append(f"Diagnostic log: {log_path}")
    return "\n".join(lines), report_text


def main(argv: list[str] | None = None) -> int:
    options = parse_args(argv)

    if options.doctor:
        from .doctor import main as doctor_main

        return doctor_main(options)

    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import GLib

        from .app import run
    except (ImportError, ValueError) as exc:
        message, report_text = _missing_gui_report(exc)
        if report_text:
            print(report_text, file=sys.stderr)
            print("", file=sys.stderr)
        print(message, file=sys.stderr)
        _show_desktop_error("DeepSeek Harness Desktop could not start", message)
        return 1

    GLib.set_prgname("dsh-desktop")
    GLib.set_application_name("DeepSeek Harness Desktop")
    try:
        return run(options)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover - exercised by the executable
    raise SystemExit(main())
