#!/usr/bin/env bash
# Desktop launcher: start the editor server if it isn't running, then open
# the page in the default browser. Safe to click repeatedly.
DIR="$(cd "$(dirname "$0")" && pwd)"
URL="http://127.0.0.1:8765"

open_browser() {
    if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL"
    else python3 -m webbrowser "$URL"; fi
}

# Already up? just open the tab.
if curl -s --max-time 2 "$URL/api/status" >/dev/null 2>&1; then
    open_browser
    exit 0
fi

# Start it detached so it survives this launcher exiting.
cd "$DIR"
ELDEN_NO_BROWSER=1 setsid python3 app.py >/tmp/elden-rune-editor.log 2>&1 &

# Wait (up to ~6s) for it to answer, then open.
for _ in $(seq 1 20); do
    curl -s --max-time 1 "$URL/api/status" >/dev/null 2>&1 && break
    sleep 0.3
done
open_browser
