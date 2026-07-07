========================================================
  Elden Ring Rune & Loadout Editor  —  WINDOWS 10 / 11
========================================================

>>> HOW TO USE <<<
1. Double-click  START.bat
2. Wait a few seconds. Your web browser opens the editor.
   (First run only: if you don't have Python, it downloads a
    small private copy automatically — no install, no admin.)
3. Keep the little black window open while you use the editor.
   Close that window to stop it.

If no browser tab opens, go to:  http://127.0.0.1:8765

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

Your save is auto-found at:
  %APPDATA%\EldenRing\<your-SteamID>\ER0000.sl2

WANT A TRUE ONE-FILE .EXE (no black window)?
  Run  build_exe.bat  once (needs Python). It produces
  dist\elden-rune-editor.exe that you can run on its own.

TROUBLE?
  - "Windows protected your PC" popup: click More info -> Run anyway
    (it's an unsigned local script, not malware).
  - Download blocked: install Python from python.org (tick
    "Add python.exe to PATH"), then double-click START.bat again.
