"""Small persisted UI preferences (window size, maximized state and zoom)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


def default_state_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    return base / "dsh-desktop" / "state.json"


@dataclass
class UiState:
    width: int = 1440
    height: int = 900
    maximized: bool = False
    zoom: float = 1.0
    setup_complete: bool = False
    tray_enabled: bool = False
    close_to_tray: bool = False
    start_at_login: bool = False
    notifications_enabled: bool = True

    def normalized(self) -> "UiState":
        """Clamp values loaded from an older or hand-edited state file."""

        return UiState(
            width=max(820, min(int(self.width), 7680)),
            height=max(520, min(int(self.height), 4320)),
            maximized=bool(self.maximized),
            zoom=max(0.5, min(float(self.zoom), 2.0)),
            setup_complete=bool(self.setup_complete),
            tray_enabled=bool(self.tray_enabled),
            close_to_tray=bool(self.close_to_tray),
            start_at_login=bool(self.start_at_login),
            notifications_enabled=bool(self.notifications_enabled),
        )

    @classmethod
    def load(cls, path: Path) -> "UiState":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        try:
            return cls(
                width=data.get("width", 1440),
                height=data.get("height", 900),
                maximized=data.get("maximized", False),
                zoom=data.get("zoom", 1.0),
                # Older releases wrote this file after a successful run and
                # have no setup marker; do not send those users through the
                # first-run screen again unless a required check is failing.
                setup_complete=data.get("setup_complete", True),
                tray_enabled=data.get("tray_enabled", False),
                close_to_tray=data.get("close_to_tray", False),
                start_at_login=data.get("start_at_login", False),
                notifications_enabled=data.get("notifications_enabled", True),
            ).normalized()
        except (TypeError, ValueError):
            return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
