#!/usr/bin/env bash
# Just run this file:  ./start.sh   (or double-click and pick "Run").
# Prefers the bundled standalone binary (no Python needed). Falls back to
# system python3 if the binary won't run on your distro.
cd "$(dirname "$0")"

echo "Starting the editor... a browser tab will open at http://127.0.0.1:8765"

if [ -x "./elden-rune-editor" ]; then
    exec ./elden-rune-editor
elif command -v python3 >/dev/null 2>&1; then
    exec python3 app.py
else
    echo "No bundled binary and no python3 found."
    echo "Install Python 3 (e.g. 'sudo dnf install python3') and re-run."
    exit 1
fi
