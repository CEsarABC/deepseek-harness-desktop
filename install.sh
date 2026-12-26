#!/usr/bin/env bash
# Install DeepSeek Harness Desktop for the current user.
# The checkout is copied into $XDG_DATA_HOME/deepseek-harness-desktop; no root
# is needed. WebKit's own profile lives separately in $XDG_DATA_HOME/dsh-desktop.
set -euo pipefail

WITH_SERVICE=0
usage() {
    cat <<'EOF'
Usage: ./install.sh [--with-service]

Install DeepSeek Harness Desktop for the current user. With --with-service,
also install and start the optional systemd user unit that keeps the DSH host
running after the desktop window is closed.
EOF
}
while [ "$#" -gt 0 ]; do
    case "$1" in
        --with-service) WITH_SERVICE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "dsh-desktop: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
INSTALL_DIR="$DATA_HOME/deepseek-harness-desktop"
STAGING_DIR="$INSTALL_DIR.tmp"
APPS_DIR="$DATA_HOME/applications"
ICONS_DIR="$DATA_HOME/icons/hicolor"
DESKTOP_FILE="$APPS_DIR/dev.harness.DshDesktop.desktop"
BIN_LINK="$BIN_HOME/dsh-desktop"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
HOST_UNIT="$SYSTEMD_USER_DIR/dsh-desktop-host.service"
if [ -n "${DSH_DESKTOP_RUNTIME_DIR:-}" ]; then
    HOST_STATE_DIR="$DSH_DESKTOP_RUNTIME_DIR"
elif [ -n "${XDG_RUNTIME_DIR:-}" ]; then
    HOST_STATE_DIR="$XDG_RUNTIME_DIR/dsh-desktop"
else
    HOST_STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/dsh-desktop"
fi
HOST_STATE_FILE="$HOST_STATE_DIR/host.json"

for file in bin/dsh-desktop bin/dsh-desktop-host run.sh src/dsh_desktop assets/icon.svg assets/icon-256.png assets/style.css README.md LICENSE NOTICE Makefile docs tools tests assets/dev.harness.DshDesktop.desktop.in assets/dsh-desktop-host.service.in; do
    if [ ! -e "$DIR/$file" ]; then
        echo "dsh-desktop: source file missing: $DIR/$file" >&2
        exit 1
    fi
done

echo "Installing DeepSeek Harness Desktop to $INSTALL_DIR"
rm -rf -- "$STAGING_DIR"
mkdir -p -- "$STAGING_DIR"
cp -a -- "$DIR/bin" "$DIR/run.sh" "$DIR/src" "$DIR/assets" "$DIR/README.md" "$DIR/LICENSE" "$DIR/NOTICE" "$DIR/Makefile" "$DIR/docs" "$DIR/tools" "$DIR/tests" "$STAGING_DIR/"
find "$STAGING_DIR" -type d -name '__pycache__' -prune -exec rm -rf -- {} +
rm -rf -- "$INSTALL_DIR"
mv -- "$STAGING_DIR" "$INSTALL_DIR"

mkdir -p -- "$BIN_HOME"
if [ -e "$BIN_LINK" ] && [ ! -L "$BIN_LINK" ]; then
    echo "Note: $BIN_LINK already exists and is not a symlink; left untouched." >&2
else
    ln -sfn -- "$INSTALL_DIR/bin/dsh-desktop" "$BIN_LINK"
fi

mkdir -p -- "$APPS_DIR" "$ICONS_DIR/scalable/apps" "$ICONS_DIR/256x256/apps"
install -m 644 "$DIR/assets/icon.svg" "$ICONS_DIR/scalable/apps/dsh-desktop.svg"
install -m 644 "$DIR/assets/icon-256.png" "$ICONS_DIR/256x256/apps/dsh-desktop.png"

python3 - "$DIR/assets/dev.harness.DshDesktop.desktop.in" "$DESKTOP_FILE" "$INSTALL_DIR/bin/dsh-desktop" "$HOME" <<'PY'
import pathlib
import sys

template, destination, executable, home = sys.argv[1:5]
text = pathlib.Path(template).read_text(encoding="utf-8")
text = text.replace("@EXEC@", executable)
text = text.replace("@HOME@", home)
pathlib.Path(destination).write_text(text, encoding="utf-8")
PY
chmod 644 "$DESKTOP_FILE"

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$ICONS_DIR" >/dev/null 2>&1 || true
command -v kbuildsycoca6 >/dev/null 2>&1 && kbuildsycoca6 --noincremental >/dev/null 2>&1 || true

if command -v python3 >/dev/null 2>&1; then
    if ! python3 - <<'PY' >/dev/null 2>&1
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gtk, WebKit2
PY
    then
        echo "Warning: GTK 3 / PyGObject / WebKitGTK 4.1 were not found. The app needs them to run." >&2
        echo "  Fedora: sudo dnf install python3-gobject gtk3 webkit2gtk4.1" >&2
        echo "  Debian: sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1" >&2
    fi
fi
if ! command -v dsh >/dev/null 2>&1; then
    echo "Note: the dsh command was not found on PATH. Install it with:" >&2
    echo "  npm install -g @deepseek-ai/dsh" >&2
    echo "The app also checks common nvm/npx install locations." >&2
fi

if [ "$WITH_SERVICE" -eq 1 ]; then
    mkdir -p -- "$SYSTEMD_USER_DIR"
    python3 - "$DIR/assets/dsh-desktop-host.service.in" "$HOST_UNIT" "$INSTALL_DIR/bin/dsh-desktop-host" <<'PY'
import pathlib
import sys

template, destination, executable = sys.argv[1:4]
text = pathlib.Path(template).read_text(encoding="utf-8")
text = text.replace("@EXEC@", executable)
pathlib.Path(destination).write_text(text, encoding="utf-8")
PY
    chmod 644 "$HOST_UNIT"
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload >/dev/null 2>&1 || true
        if systemctl --user enable dsh-desktop-host.service >/dev/null 2>&1; then
            # Force a fresh state file so "ready" means this service instance
            # published a URL, not that a stale file happened to exist.
            rm -f -- "$HOST_STATE_FILE"
            if systemctl --user is-active --quiet dsh-desktop-host.service; then
                systemctl --user restart dsh-desktop-host.service || true
            else
                systemctl --user start dsh-desktop-host.service || true
            fi
            ready=0
            for _ in $(seq 1 60); do
                if systemctl --user is-active --quiet dsh-desktop-host.service \
                    && [ -f "$HOST_STATE_FILE" ]; then
                    ready=1
                    break
                fi
                if ! systemctl --user is-active --quiet dsh-desktop-host.service; then
                    break
                fi
                sleep 0.25
            done
            if [ "$ready" -eq 1 ]; then
                echo "Background host service is enabled and ready."
            else
                echo "Warning: the background host service did not become ready. Check:" >&2
                echo "  systemctl --user status dsh-desktop-host.service" >&2
                echo "  If a DeepSeek Harness Desktop window is already open, close it and restart the service." >&2
            fi
        else
            echo "Warning: could not enable dsh-desktop-host.service." >&2
        fi
    else
        echo "Warning: systemctl was not found; $HOST_UNIT is installed but not enabled." >&2
    fi
fi

echo
echo "Installed:"
echo "  $INSTALL_DIR"
echo "  $BIN_LINK"
echo "  $DESKTOP_FILE"
echo "  $ICONS_DIR/scalable/apps/dsh-desktop.svg"
if [ "$WITH_SERVICE" -eq 1 ]; then
    echo "  $HOST_UNIT"
fi
echo
echo "Look for \"DeepSeek Harness Desktop\" in your application menu."
echo "You can also run: $BIN_HOME/dsh-desktop"
if [ "$WITH_SERVICE" -eq 1 ]; then
    echo "The background host is managed with:"
    echo "  systemctl --user status dsh-desktop-host"
    echo "  systemctl --user restart dsh-desktop-host"
    echo "  systemctl --user stop dsh-desktop-host"
fi
