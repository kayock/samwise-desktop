#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${HOME:?HOME is not set}"

case "$HOME_DIR" in
  *"|"*|*$'\n'*)
    echo "HOME contains unsupported characters for template substitution." >&2
    exit 1
    ;;
esac

APP_DIR="$HOME_DIR/.local/share/samwise-desktop"
BIN_DIR="$HOME_DIR/.local/bin"
APPS_DIR="$HOME_DIR/.local/share/applications"
DESKTOP_DIR="$HOME_DIR/Desktop"

render_template() {
  sed "s|@HOME@|$HOME_DIR|g" "$1"
}

install -d "$APP_DIR" "$BIN_DIR" "$APPS_DIR"
install -m 0755 "$SCRIPT_DIR/samwise_desktop.py" "$APP_DIR/samwise_desktop.py"

render_template "$SCRIPT_DIR/launcher/samwise-desktop.in" > "$BIN_DIR/samwise-desktop"
chmod 0755 "$BIN_DIR/samwise-desktop"

render_template "$SCRIPT_DIR/launcher/samwise-desktop.desktop.in" > "$APPS_DIR/samwise-desktop.desktop"
chmod 0644 "$APPS_DIR/samwise-desktop.desktop"

if [ -d "$DESKTOP_DIR" ]; then
  render_template "$SCRIPT_DIR/launcher/samwise-desktop.desktop.in" > "$DESKTOP_DIR/samwise-desktop.desktop"
  chmod 0755 "$DESKTOP_DIR/samwise-desktop.desktop"
fi

echo "Installed Samwise Desktop into $APP_DIR"
echo "Launch from the app grid or run: gtk-launch samwise-desktop"
