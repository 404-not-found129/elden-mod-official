========================================================
  Elden Ring Rune & Loadout Editor  —  LINUX
========================================================

>>> HOW TO USE <<<
Option A (terminal):
    ./start.sh
Option B (file manager):
    Right-click start.sh -> Properties -> allow "Execute",
    then double-click it and choose "Run".

A browser tab opens the editor. If it doesn't, go to:
    http://127.0.0.1:8765
Keep the terminal open while using it; Ctrl+C stops it.

This folder includes a bundled standalone binary
(elden-rune-editor), so NO Python install is needed.
If that binary won't run on your distro, start.sh
automatically falls back to:  python3 app.py

--------------------------------------------------------
IMPORTANT — before editing anything:
  * QUIT Elden Ring to the desktop first. The game overwrites
    its save while running, so edits only stick when it's closed.
    The editor detects the game and blocks edits until you quit.
  * If Steam asks about a save conflict next launch, choose the
    LOCAL copy.
  * Keep edited characters OFFLINE (save edits can trip anti-cheat).
--------------------------------------------------------

WHAT IT DOES
  - Set runes (money) to any amount, up to 999,999,999
  - Apply any of the top-10 meta build stat spreads
  - Edit stats/level by hand (you choose the numbers)
  - Add real weapons, armor, talismans, ashes of war
  - Item spawner: search & add ANY item, with quantities
  - Convert spare junk into 999 smithing stones
  Every change makes a timestamped .bak backup first.

Your save is auto-found under your Steam/Proton prefix:
  ~/.local/share/Steam/steamapps/compatdata/1245620/pfx/
     drive_c/users/steamuser/AppData/Roaming/EldenRing/
     <your-SteamID>/ER0000.sl2
