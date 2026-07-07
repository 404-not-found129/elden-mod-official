==========================================================
        ELDEN MOD  —  Rune & Loadout Save Editor
==========================================================

  >>> WINDOWS 10 / 11  :  double-click   START.bat
  >>> LINUX            :  run            ./start.sh

That's it. A browser tab opens the editor at
http://127.0.0.1:8765 . Keep the launcher window/terminal
open while using it; close it to stop.

  - Windows: if you don't have Python, START.bat downloads a
    private copy automatically (no install, no admin).
  - Linux: a standalone binary is bundled, so no Python is
    needed. (It falls back to python3 if that binary won't
    run on your distro.)

For more detail see:
  README_Windows.txt   or   README_Linux.txt

----------------------------------------------------------
BEFORE YOU EDIT — READ THIS
  * QUIT Elden Ring to the desktop first. The game overwrites
    its save while running, so edits only stick when it is
    closed. The editor blocks edits while the game is open.
  * If Steam asks about a save conflict next launch, choose
    the LOCAL copy.
  * Keep edited characters OFFLINE — save edits can trip
    anti-cheat (EAC).
  * Every change writes a timestamped .bak backup first.
----------------------------------------------------------

WHAT IT DOES
  - Set runes (money) up to 999,999,999
  - Apply any of the top-10 meta build stat spreads
  - Edit stats / level by hand (you choose the numbers)
  - Add real weapons, armor, talismans, ashes of war
  - Item spawner: search & add ANY item, with quantities
  - Convert spare crafting junk into 999 smithing stones

Files in this folder:
  START.bat / start.sh ... the launchers (run these)
  build_exe.bat .......... optional: make a single Windows .exe
  elden-rune-editor ...... bundled Linux binary
  app.py, engine/, engine_alf/, *.py ... the program itself
