# Credits & Third-Party Licenses

This project bundles code from two open-source Elden Ring save tools. Please
respect their terms.

## engine_alf/ — alfizari / Elden-Ring-Save-Editor  (MIT)
- Source: https://github.com/alfizari/Elden-Ring-Save-Editor
- License: **MIT** (see `engine_alf/LICENSE`, © 2024 Ahmed)
- Used for: adding real weapons / armor / talismans / ashes of war (the proper
  GaItem inventory structures) and the bundled item-ID databases
  (`engine_alf/Resources/Json/`).
- We import its `Final.py` headlessly (GUI stubbed) rather than modifying it.

## engine/ — Ariescyn / EldenRing-Save-Manager  (NO LICENSE — see below)
- Source: https://github.com/Ariescyn/EldenRing-Save-Manager
- License: **None declared.** As of this writing the upstream repository has no
  LICENSE file, which under default copyright means "all rights reserved."
- Used for: save-slot parsing, MD5 checksum recalculation, stat editing, and
  inventory read/quantity helpers (`hexedit.py` and its data modules).

  ⚠️ **Redistribution caveat:** because upstream declared no license, bundling
  this folder in a *public* repository is legally ambiguous. Options:
    1. Keep your repository **private** (personal use).
    2. Ask the upstream author for permission / an explicit license.
    3. Remove `engine/` and fetch it at setup time from the original repo
       instead of committing it (keeps this repo license-clean).
  This project's own MIT license does **not** cover `engine/`.

## Build/loadout data
- Meta build lists compiled from public guides: RoyalCDKeys, Fextralife,
  MMOGah (2025 Elden Ring build guides).

## Disclaimer
Not affiliated with FromSoftware or Bandai Namco. "Elden Ring" is a trademark
of its respective owners. This is a fan-made, single-player save editor. Editing
saves can trip anti-cheat (EAC) — use offline only, and back up your saves.
