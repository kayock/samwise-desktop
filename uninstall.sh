#!/usr/bin/env bash
set -euo pipefail

HOME_DIR="${HOME:?HOME is not set}"

rm -rf "$HOME_DIR/.local/share/samwise-desktop"
rm -f "$HOME_DIR/.local/bin/samwise-desktop"
rm -f "$HOME_DIR/.local/share/applications/samwise-desktop.desktop"
rm -f "$HOME_DIR/Desktop/samwise-desktop.desktop"

echo "Removed Samwise Desktop app files. Local model and runtime files were not removed."
