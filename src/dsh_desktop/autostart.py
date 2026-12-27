"""Opt-in XDG autostart entry for the desktop shell (tray mode)."""
from __future__ import annotations

import os
from pathlib import Path

from .paths import PROJECT_ROOT

DESKTOP_FILE_NAME = "dev.harness.DshDesktop.desktop"


def autostart_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    return base / "autostart"


def autostart_path() -> Path:
    return autostart_dir() / DESKTOP_FILE_NAME


def desktop_launcher() -> Path:
    return PROJECT_ROOT / "bin" / "dsh-desktop"


def _quote_exec(value: str) -> str:
    value = value.replace("%", "%%")
    value = value.replace("\\", "\\\\")
    value = value.replace('"', '\\"')
    value = value.replace("`", "\\`")
    value = value.replace("$", "\\$")
    return f'"{value}"'


def render_autostart(executable: str) -> str:
    path = Path(executable).expanduser()
    if not path.is_absolute():
        raise ValueError("The autostart executable path must be absolute.")
    value = str(path)
    if any(character in value for character in "\n\r\x00"):
        raise ValueError("The autostart executable path contains a control character.")
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=DeepSeek Harness Desktop\n"
        "Comment=Start DeepSeek Harness Desktop minimized to the tray\n"
        f"Exec={_quote_exec(value)} --minimized\n"
        "Icon=dsh-desktop\n"
        "Terminal=false\n"
        "Categories=Development;\n"
        "StartupNotify=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def install_autostart(executable: str | None = None) -> Path:
    target = autostart_path()
    text = render_autostart(str(executable) if executable is not None else str(desktop_launcher()))
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if target.is_symlink():
        raise OSError(f"Refusing to replace symlinked autostart entry: {target}")
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    try:
        os.chmod(temporary, 0o644)
    except OSError:
        pass
    os.replace(temporary, target)
    return target


def remove_autostart() -> None:
    target = autostart_path()
    try:
        if target.is_symlink() or target.is_file():
            target.unlink()
    except OSError:
        pass


def is_autostart_installed() -> bool:
    return autostart_path().is_file()
