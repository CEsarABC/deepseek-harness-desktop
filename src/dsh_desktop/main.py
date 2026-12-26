"""Entry point for ``python -m dsh_desktop``."""

from __future__ import annotations

import sys

from .cli import parse_args


def main(argv: list[str] | None = None) -> int:
    options = parse_args(argv)

    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import GLib

        from .app import run
    except (ImportError, ValueError) as exc:
        print(
            "dsh-desktop needs GTK 3, PyGObject and WebKitGTK 4.1.\n"
            "  Fedora:  sudo dnf install python3-gobject gtk3 webkit2gtk4.1\n"
            "  Debian:  sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1\n"
            f"Details: {exc}",
            file=sys.stderr,
        )
        return 1

    GLib.set_prgname("dsh-desktop")
    GLib.set_application_name("DeepSeek Harness Desktop")
    try:
        return run(options)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover - exercised by the executable
    raise SystemExit(main())
