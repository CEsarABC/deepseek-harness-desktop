"""Filesystem locations used by the desktop client."""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parents[1]
ASSETS_DIR = Path(os.environ.get("DSH_DESKTOP_ASSETS", PROJECT_ROOT / "assets"))
ICON_PATH = ASSETS_DIR / "icon.svg"
TRAY_ICON_PATH = ASSETS_DIR / "tray-icon-256.png"
TRAY_ICON_ATTENTION_PATH = ASSETS_DIR / "tray-icon-256-attention.png"
STYLE_PATH = ASSETS_DIR / "style.css"
