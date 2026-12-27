#!/usr/bin/env bash
# Remove the per-user application installed by install.sh.
# User settings and (especially) DSH profiles/data are intentionally kept.
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
INSTALL_DIR="$DATA_HOME/deepseek-harness-desktop"
DESKTOP_FILE="$DATA_HOME/applications/dev.harness.DshDesktop.desktop"
BIN_LINK="$BIN_HOME/dsh-desktop"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
HOST_UNIT="$SYSTEMD_USER_DIR/dsh-desktop-host.service"
AUTOSTART_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/dev.harness.DshDesktop.desktop"

# Refuse to remove anything that is not the directory this project installs.
case "$INSTALL_DIR" in
    "$DATA_HOME"/deepseek-harness-desktop) ;;
    *)
        echo "dsh-desktop: refusing unsafe install path: $INSTALL_DIR" >&2
        exit 1
        ;;
esac

# Stop the optional background host before its executable disappears.
if [ -f "$HOST_UNIT" ]; then
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now dsh-desktop-host.service >/dev/null 2>&1 || true
        systemctl --user daemon-reload >/dev/null 2>&1 || true
    fi
    rm -f -- "$HOST_UNIT"
fi

if [ -n "${DSH_DESKTOP_RUNTIME_DIR:-}" ]; then
    rm -f -- "$DSH_DESKTOP_RUNTIME_DIR/host.json"
elif [ -n "${XDG_RUNTIME_DIR:-}" ]; then
    rm -f -- "$XDG_RUNTIME_DIR/dsh-desktop/host.json"
elif [ -n "${XDG_STATE_HOME:-}" ]; then
    rm -f -- "$XDG_STATE_HOME/dsh-desktop/host.json"
else
    rm -f -- "$HOME/.local/state/dsh-desktop/host.json"
fi

if [ -L "$BIN_LINK" ]; then
    link_target="$(readlink -f -- "$BIN_LINK" 2>/dev/null || true)"
    if [ "$link_target" = "$(readlink -f -- "$INSTALL_DIR/bin/dsh-desktop" 2>/dev/null || true)" ]; then
        rm -f -- "$BIN_LINK"
    else
        echo "Note: $BIN_LINK points elsewhere; left untouched." >&2
    fi
fi

rm -f -- "$DESKTOP_FILE" \
    "$AUTOSTART_FILE" \
    "$DATA_HOME/icons/hicolor/scalable/apps/dsh-desktop.svg" \
    "$DATA_HOME/icons/hicolor/256x256/apps/dsh-desktop.png"
rm -rf -- "$INSTALL_DIR"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Removed DeepSeek Harness Desktop."
echo "Kept your settings (~/.config/dsh-desktop), WebKit profile (~/.local/share/dsh-desktop),"
echo "and DSH profiles/data."
