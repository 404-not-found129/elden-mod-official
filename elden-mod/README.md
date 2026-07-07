# ⚔ Elden Mod — Rune & Loadout Editor

A local, click-to-use save editor for Elden Ring (PC). Runs in your browser off
a tiny built-in server — set runes, apply meta build stat spreads, edit stats by
hand, add real weapons/armor/talismans/ashes of war, spawn any item, and mint
smithing stones. Every change makes a timestamped backup first. Cross-platform
(Windows 10/11 and Linux).

> ⚠️ **Single-player only.** Editing your save can flag Easy Anti-Cheat. Keep
> edited characters **offline**. Not affiliated with FromSoftware / Bandai Namco.

## Quick start

**Grab-and-go package:** the [`elden mod/`](./elden%20mod) folder is a
self-contained bundle.
- **Windows:** double-click `START.bat` (auto-fetches a private Python if you
  don't have one — no install/admin).
- **Linux:** run `./start.sh` (ships a standalone binary — no Python needed).

Then a browser tab opens at <http://127.0.0.1:8765>.

**From source (either OS):**
```bash
python3 app.py        # opens the browser automatically
```

## Before you edit — important
- **Quit Elden Ring to the desktop first.** The game overwrites its save while
  running; edits only stick when it's closed. The app detects the game and
  blocks edits until you quit.
- On next launch, if Steam asks about a save conflict, choose the **local** copy.
- Backups (`ER0000.sl2.bak-<timestamp>`) are written next to your save on every
  change. To revert, copy one back over `ER0000.sl2`.

## Features
- **Runes** — set to any value up to 999,999,999.
- **Loadouts** — top-10 meta builds; one click applies the stat spread + level.
- **Edit stats** — manual editor; you pick the 8 attributes, level updates live.
- **Add gear** — real weapon, armor set, talismans, ash of war per build.
- **Item spawner** — search the full item database (~3,800 items) and add any
  weapon / armor / talisman / ash / good, with quantities.
- **Materials** — convert spare crafting junk into 999 smithing stones etc.
- Corrupt slots are detected and skipped; nothing touches stats unless you ask.

## Repository layout
```
app.py, gear_engine.py, builds.py, builds_gear.py   original code (MIT)
engine/           save parse/checksum/stat helpers   (Ariescyn — see CREDITS.md)
engine_alf/       weapon/armor spawn engine + item DB (alfizari — MIT)
elden mod/        ready-to-share bundle (both launchers + Linux binary)
build_linux.sh / build_windows.bat                  build a standalone binary/exe
.github/workflows/build.yml                         cloud-build Win .exe + Linux bin
```

## Building a standalone executable
- Linux: `./build_linux.sh` → `dist/elden-rune-editor`.
- Windows: run `build_windows.bat` (needs Python to build; the `.exe` doesn't).
- No Windows PC? Push to GitHub and run the **Build standalone executables**
  Action — it cross-builds the Windows `.exe` and Linux binary as artifacts.

## Licenses / credits
Original code is MIT (see `LICENSE`). Bundled tools have their own terms — see
[`CREDITS.md`](./CREDITS.md). **Note:** `engine/` (Ariescyn) is unlicensed
upstream; review CREDITS.md before making a public repo.
