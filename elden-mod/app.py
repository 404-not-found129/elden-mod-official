#!/usr/bin/env python3
"""
Elden Mod — a zero-dependency local web app.

Click-to-edit runes (and level/stats-safe rune setting) for any character
slot in your ER0000.sl2 save. Edits the SAVE FILE on disk, so:

  * Fully quit Elden Ring (or sit at the Main Menu) before applying — the game
    only reads the save when it loads a character, and will overwrite disk
    edits while you're in-world.
  * Every apply makes a timestamped .bak first. Nothing is destructive.
  * File edits are lower anti-cheat risk than live memory edits, but ANY save
    edit can still flag EAC. Keep edited characters OFFLINE to be safe.

Run:  python3 app.py       then open http://127.0.0.1:8765
"""
import http.server
import socketserver
import json
import os
import sys
import glob
import shutil
import datetime
import tempfile
import threading
import time
import urllib.parse
import webbrowser

from builds import BUILDS
from builds_gear import GEAR
import gear_engine
import livemem

# --- locate the bundled save-editing engine (hexedit.py) --------------------
HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "engine")
sys.path.insert(0, ENGINE)
import hexedit  # noqa: E402
from hexedit import (  # noqa: E402
    l_endian, get_slot_ls, get_slot_slices, get_names, get_levels,
    recalc_checksum,
)

PORT = 8765
MAX_RUNES = 999_999_999  # in-game cap

IS_WINDOWS = os.name == "nt"

# Save locations: native Windows first, then Linux/Proton.
def _save_globs():
    globs = []
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            globs.append(os.path.join(appdata, "EldenRing", "*", "ER0000.sl2"))
        # Nightreign / co-op variants live alongside, harmless if absent
    else:
        globs += [
            os.path.expanduser(
                "~/.local/share/Steam/steamapps/compatdata/1245620/pfx/drive_c/"
                "users/steamuser/AppData/Roaming/EldenRing/*/ER0000.sl2"),
            os.path.expanduser(
                "~/.local/share/Steam/steamapps/compatdata/1245620/pfx/drive_c/"
                "users/steamuser/Application Data/EldenRing/*/ER0000.sl2"),
            os.path.expanduser(
                "~/.steam/steam/steamapps/compatdata/1245620/pfx/drive_c/"
                "users/steamuser/AppData/Roaming/EldenRing/*/ER0000.sl2"),
            os.path.expanduser("~/EldenRing/*/ER0000.sl2"),
        ]
    return globs

SAVE_GLOBS = _save_globs()


def find_saves():
    found = []
    for pat in SAVE_GLOBS:
        found.extend(glob.glob(pat))
    # de-dup, keep real files only
    return sorted({p for p in found if os.path.isfile(p)})


def find_stat_ind(slot_data, lv):
    """Locate the 8-u32 attribute block by level-consistency (same method the
    upstream Save Manager uses). Returns index or None."""
    for ind in range(120000):
        stats = [l_endian(slot_data[ind + i * 4: ind + i * 4 + 1]) for i in range(8)]
        if sum(stats) == lv + 79 and l_endian(slot_data[ind + 44: ind + 46]) == lv:
            return ind
    return None


def read_characters(path):
    names = get_names(path)
    lvls = get_levels(path)
    slots = get_slot_ls(path)
    chars = []
    for i in range(10):
        if not names[i]:
            continue
        ind = find_stat_ind(slots[i], lvls[i])
        if ind is None:
            chars.append({"slot": i + 1, "name": names[i], "level": lvls[i],
                          "runes": None, "earned": None, "editable": False})
            continue
        held = l_endian(slots[i][ind + 48: ind + 52])
        earned = l_endian(slots[i][ind + 52: ind + 56])
        stats = [l_endian(slots[i][ind + j * 4: ind + j * 4 + 1]) for j in range(8)]
        chars.append({"slot": i + 1, "name": names[i], "level": lvls[i],
                      "runes": held, "earned": earned, "stats": stats,
                      "editable": True})
    return chars


STAT_NAMES = ["VIG", "MIND", "END", "STR", "DEX", "INT", "FAI", "ARC"]


def set_character_stats(path, slot_num, stats):
    """Manually set the 8 attributes (user-supplied). Level = sum-79 auto."""
    names = get_names(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    if get_levels(path)[i] > 900:
        raise ValueError("slot looks corrupt (bad level) — refusing to edit")
    if len(stats) != 8:
        raise ValueError("need all 8 attributes")
    clamped = [max(1, min(int(s), 99)) for s in stats]   # in-game per-stat cap
    hexedit.set_stats(path, slot_num, clamped)            # recomputes level
    return {"slot": slot_num, "name": names[i], "stats": clamped,
            "level": sum(clamped) - 79}


def backup(path):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = f"{path}.bak-{stamp}"
    shutil.copy2(path, dst)
    return dst


# Every save-mutating request goes through this single lock, so concurrent GUI
# clicks can never race on the 29 MB save file. (Unsynchronised concurrent
# writes were truncating/wiping saves — a rapid burst of clicks produced a
# torn 2.6 MB file that zeroed every character.)
_EDIT_LOCK = threading.Lock()

# --- live in-game memory editing state (no save-file writes) -----------------
# Holds the current value-scan between requests, Cheat-Engine style.
_LIVE = {"pid": None, "candidates": None}
_LIVE_LOCK = threading.Lock()
# Require the candidate list to be this small before we'll write, so a broad
# first scan can't splatter a value across thousands of unrelated addresses.
LIVE_WRITE_MAX = 40


def live_attach():
    pid = livemem.find_game_pid()
    _LIVE["pid"] = pid
    _LIVE["candidates"] = None
    if not pid:
        raise ValueError("Elden Ring is not running — launch it first (offline).")
    return {"pid": pid}


def live_scan(value, narrow):
    pid = _LIVE["pid"] or livemem.find_game_pid()
    if not pid:
        raise ValueError("Elden Ring is not running — launch it first (offline).")
    _LIVE["pid"] = pid
    prev = _LIVE["candidates"] if narrow else None
    if narrow and not prev:
        raise ValueError("Do a first scan before narrowing.")
    hits = livemem.scan(pid, int(value), candidates=prev)
    _LIVE["candidates"] = hits
    return {"pid": pid, "value": int(value), "matches": len(hits),
            "can_write": 0 < len(hits) <= LIVE_WRITE_MAX}


def live_write(value):
    pid = _LIVE["pid"]
    cands = _LIVE["candidates"]
    cur = livemem.find_game_pid()
    if not cur:
        raise ValueError("Elden Ring is not running.")
    if pid != cur:
        # game was restarted since the scan — old addresses are meaningless
        _LIVE["pid"], _LIVE["candidates"] = cur, None
        raise ValueError("The game was restarted — scan for your runes again.")
    if not cands:
        raise ValueError("No scan results — scan for your current runes first.")
    if len(cands) > LIVE_WRITE_MAX:
        raise ValueError(
            f"{len(cands)} matches is too many to safely write. Change your "
            "runes in game (spend/pick up a few), enter the new number and "
            "hit Narrow until it's a handful.")
    ok = livemem.write_many(pid, cands, int(value))
    return {"written": ok, "of": len(cands), "value": int(value)}


# --- WeMod-style one-click trainer -------------------------------------------
# Auto-locates the live player structure using the save's stat block as a
# fingerprint, so buttons "just apply" with no manual scanning.

def _save_fingerprint(path, slot_num):
    """Read a character's (stats, level, held, earned) straight from the save."""
    names = get_names(path)
    lvls = get_levels(path)
    slots = get_slot_ls(path)
    i = slot_num - 1
    if i < 0 or i >= len(names) or not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    ind = find_stat_ind(slots[i], lvls[i])
    if ind is None:
        raise ValueError("could not read that character from the save.")
    sd = slots[i]
    stats = [l_endian(sd[ind + j * 4: ind + j * 4 + 1]) for j in range(8)]
    return {"name": names[i], "stats": stats, "level": lvls[i],
            "held": l_endian(sd[ind + 48: ind + 52]),
            "earned": l_endian(sd[ind + 52: ind + 56])}


def _locate(path, slot_num):
    """Find the live structure(s) for a character. Returns (pid, fp, matches)."""
    pid = livemem.find_game_pid()
    if not pid:
        raise ValueError("Elden Ring is not running — launch it (offline) and "
                         "load this character first.")
    fp = _save_fingerprint(path, slot_num)
    matches = livemem.locate_gamedata(pid, fp["stats"], fp["level"], fp["held"])
    _LIVE["pid"] = pid
    return pid, fp, matches


def _locate_live(path, slot_num, tries=4):
    """_locate with a few quick retries. The stat fingerprint can momentarily
    miss right after a load screen or area transition while the game rewrites
    that memory, so one empty result isn't final — retry briefly before giving
    up. Raises (game-not-running / bad slot) propagate immediately."""
    pid = fp = None
    matches = []
    for i in range(max(1, tries)):
        pid, fp, matches = _locate(path, slot_num)
        if matches:
            break
        if i < tries - 1:
            time.sleep(0.2)
    return pid, fp, matches


def live_poll(path, slot_num):
    """Non-throwing live status for the UI's background poller: is the game up,
    did we find THIS character in memory, and their current rune count. Never
    raises, so the poller can run every couple seconds without spamming errors."""
    try:
        pid = livemem.find_game_pid()
    except Exception:
        pid = None
    if not pid:
        return {"running": False, "found": False}
    _LIVE["pid"] = pid
    try:
        fp = _save_fingerprint(path, slot_num)
    except Exception:
        return {"running": True, "found": False,
                "hint": "pick a character that exists in this save"}
    try:
        matches = livemem.locate_gamedata(pid, fp["stats"], fp["level"], fp["held"])
    except Exception:
        matches = []
    return {"running": True, "found": bool(matches), "name": fp["name"],
            "runes": matches[0]["held"] if matches else None,
            "hint": None if matches else
            "load THIS character in game (past the title screen) to edit it live"}


def live_locate(path, slot_num):
    pid, fp, matches = _locate_live(path, slot_num)
    return {"name": fp["name"], "found": len(matches),
            "current_runes": matches[0]["held"] if matches else None,
            "hint": None if matches else
            "Couldn't find this character in memory. Make sure it's the one "
            "you have LOADED in game (not just at the menu), then try again — "
            "or use Manual scan below."}


def live_max_runes(path, slot_num, value):
    pid, fp, matches = _locate_live(path, slot_num)
    if not matches:
        raise ValueError("Couldn't find this character live — load it in game "
                         "first, or use Manual scan below.")
    val = max(0, min(int(value), MAX_RUNES))
    ok = 0
    for m in matches:
        try:
            if livemem.write(pid, m["runes_addr"], val):
                ok += 1
        except OSError:
            pass
    return {"name": fp["name"], "applied": ok, "value": val}


def live_apply_stats(path, slot_num, stats):
    if len(stats) != 8:
        raise ValueError("need all 8 attributes")
    clamped = [max(1, min(int(s), 99)) for s in stats]
    pid, fp, matches = _locate_live(path, slot_num)
    if not matches:
        raise ValueError("Couldn't find this character live — load it in game "
                         "first.")
    new_level = sum(clamped) - 79
    for m in matches:
        for addr, v in zip(m["stat_addrs"], clamped):
            try:
                livemem.write(pid, addr, v)
            except OSError:
                pass
        try:
            livemem.write_u16(pid, m["level_addr"], new_level)
        except OSError:
            pass
    return {"name": fp["name"], "stats": clamped, "level": new_level,
            "applied": len(matches)}


def live_spawn(path, slot_num, items):
    """Add items to a character's inventory via the save (Main-Menu method)."""
    res = _run_edit(path, lambda: spawn_items(path, int(slot_num), items))
    res["note"] = ("Be at the MAIN MENU (title screen) when you add items — not "
                   "in-world — then LOAD the character to see them.")
    return res


def _byte_runs(a, b):
    """Contiguous [start,end) ranges where byte strings a and b differ."""
    n = min(len(a), len(b))
    runs, i = [], 0
    while i < n:
        if a[i] != b[i]:
            j = i
            while j < n and a[j] != b[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def _live_inventory_ok(live_slot, save_slot):
    """Confirm a chunk read from live memory really is this character's
    inventory before we write into it — the mapped region must parse as
    inventory AND share most of the goods the save records. If it doesn't, the
    mapping is wrong and we must NOT write (would corrupt live memory)."""
    try:
        L = gear_engine.goods_ids(live_slot)
        S = gear_engine.goods_ids(save_slot)
    except Exception:
        return False
    if len(L) < 3:
        return False
    if not S:
        return True
    return len(L & S) >= max(3, len(S) // 2)


def live_spawn_inworld(path, slot_num, items):
    """Add items to the LIVE, running game while you're playing — memory only,
    the on-disk save is never touched.

    How it works (this is the reliable path, not the old blind transplant):
      1. Locate the character's live data by its stat fingerprint.
      2. Map slot offsets to live addresses via the stat block (base - ind) and
         READ the character's actual live inventory out of memory.
      3. Verify the mapping (stat block sits at the same offset AND the mapped
         region really is this character's inventory).
      4. Run the SAME proven spawn engine on those *live* bytes, then write back
         only the handful of changed bytes (the new 12-byte item entry + the
         inventory counters, or just the quantity for a stack you already have).

    Because the edit is computed from the *live* inventory (not the stale save),
    the counters are incremented correctly — so the item lands as a full, usable
    stack instead of the old "shows up but only usable once" breakage. Every
    write is verified against the exact bytes we read, so a wrong guess is
    skipped, never clobbered. If the mapping can't be confirmed on any copy,
    nothing is written and the caller falls back to the Title-screen method.
    """
    pid = livemem.find_game_pid()
    if not pid:
        raise ValueError("Elden Ring is not running.")
    i = int(slot_num) - 1
    names, lvls, slots = get_names(path), get_levels(path), get_slot_ls(path)
    if i < 0 or i >= len(names) or not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    save_slot, lv = slots[i], lvls[i]
    ind = find_stat_ind(save_slot, lv)
    if ind is None:
        raise ValueError("could not read that character from the save.")
    stats8 = [l_endian(save_slot[ind + j * 4: ind + j * 4 + 1]) for j in range(8)]
    held = l_endian(save_slot[ind + 48: ind + 52])
    matches = livemem.locate_gamedata(pid, stats8, lv, held)
    if not matches:
        raise ValueError(
            "Couldn't find this character live — make sure it's the one you have "
            "LOADED in game (past the title screen), then try again.")

    specs = [(s["item"], s["kind"], int(s.get("qty", 1))) for s in items]
    granted, skipped, applied_copies, reason = [], [], 0, None
    for m in matches:
        slot_addr = m["base"] - ind
        try:
            live_slot = livemem.read_region(pid, slot_addr, len(save_slot))
        except OSError:
            reason = "couldn't read live memory"
            continue
        if find_stat_ind(live_slot, lv) != ind or not _live_inventory_ok(live_slot, save_slot):
            reason = "live inventory layout didn't match"
            continue
        try:
            new_slot, g, sk = gear_engine.spawn_on_slot(live_slot, specs)
        except Exception as e:
            reason = str(e)
            continue
        granted, skipped = g, sk
        if not g:
            break                      # inventory full etc. — nothing to write
        runs = _byte_runs(live_slot, new_slot)
        wrote = sum(1 for (a, b) in runs
                    if livemem.write_verified(pid, slot_addr + a,
                                              live_slot[a:b], new_slot[a:b]))
        if wrote == len(runs):
            applied_copies += 1

    if not granted:
        raise ValueError("couldn't place that item live: " +
                         (skipped[0]["reason"] if skipped else (reason or "unknown")))
    if applied_copies == 0:
        raise ValueError(
            "couldn't safely write it live (" + (reason or "layout mismatch") +
            ") — use the Title-screen method instead (it always works).")
    return {"applied": applied_copies, "granted": granted, "skipped": skipped,
            "note": "Added live — open your inventory in game to see the full stack."}


# --- one-click quick-fill presets -------------------------------------------
MAX_STONE_NAMES = [
    "Smithing Stone [1]", "Smithing Stone [2]", "Smithing Stone [3]", "Smithing Stone [4]",
    "Smithing Stone [5]", "Smithing Stone [6]", "Smithing Stone [7]", "Smithing Stone [8]",
    "Ancient Dragon Smithing Stone",
    "Somber Smithing Stone [1]", "Somber Smithing Stone [2]", "Somber Smithing Stone [3]",
    "Somber Smithing Stone [4]", "Somber Smithing Stone [5]", "Somber Smithing Stone [6]",
    "Somber Smithing Stone [7]", "Somber Smithing Stone [8]", "Somber Smithing Stone [9]",
    "Somber Ancient Dragon Smithing Stone",
]
FLASK_MAT_NAMES = ["Golden Seed", "Sacred Tear"]
PRESETS = {"stones": MAX_STONE_NAMES, "flask": FLASK_MAT_NAMES}


def live_preset(path, slot_num, preset, inworld=True, qty=99):
    """Bulk one-click fill: give 99 of every upgrade stone (or all flask mats).
    Routes through the exact same reliable spawn paths as a single add, so it
    works live in-world (with automatic verification) or via the save."""
    names = PRESETS.get(preset)
    if not names:
        raise ValueError(f"unknown preset {preset!r}")
    qty = max(1, min(int(qty), 999))
    items = [{"item": n, "kind": "goods", "qty": qty} for n in names]
    res = (live_spawn_inworld(path, int(slot_num), items) if inworld
           else live_spawn(path, int(slot_num), items))
    res["preset"] = preset
    res["count"] = len(res.get("granted", []))
    return res


def _run_edit(path, fn):
    """Serialize + verify a save-mutating operation.

    Holds the global write lock for the whole op, backs the save up first,
    runs fn(), then verifies the result is structurally intact (unchanged
    length, character data not wiped). If the write produced a corrupt file it
    is restored from the pre-edit backup automatically and an error is raised,
    so a buggy or torn write can never leave you with a corrupt save.
    """
    with _EDIT_LOCK:
        orig_size = os.path.getsize(path)
        bkp = backup(path)
        try:
            res = fn()
        except Exception:
            if os.path.getsize(path) != orig_size:   # roll back a mangled file
                shutil.copy2(bkp, path)
            raise
        with open(path, "rb") as fh:
            d = fh.read()
        char_nz = sum(1 for b in d[0x310:0x19003B0] if b)
        if len(d) != orig_size or char_nz < 1000:
            shutil.copy2(bkp, path)
            raise ValueError(
                "edit was rolled back — the write produced a corrupt save, so "
                "your backup was restored automatically. Apply one change at a "
                "time and wait for the ✓ before clicking again.")
        res["backup"] = os.path.basename(bkp)
        return res


def set_runes(path, slot_num, new_val):
    new_val = max(0, min(int(new_val), MAX_RUNES))
    names = get_names(path)
    lvls = get_levels(path)
    slots = get_slot_ls(path)
    slices = get_slot_slices(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    slot_data = slots[i]
    ind = find_stat_ind(slot_data, lvls[i])
    if ind is None:
        raise ValueError("could not locate stat block (corrupt/modded slot?)")
    held = l_endian(slot_data[ind + 48: ind + 52])
    earned = l_endian(slot_data[ind + 52: ind + 56])
    new_earned = max(earned, new_val)
    patched = (
        slot_data[: ind + 48]
        + new_val.to_bytes(4, "little")
        + new_earned.to_bytes(4, "little")
        + slot_data[ind + 56:]
    )
    with open(path, "wb") as fh:
        fh.write(slices[i][0] + patched + slices[i][1])
    recalc_checksum(path)
    return {"slot": slot_num, "name": names[i], "old": held, "new": new_val,
            "earned_old": earned, "earned_new": new_earned}


def apply_build(path, slot_num, build_idx):
    """Apply a build's stat spread + level to a character slot."""
    b = BUILDS[build_idx]
    names = get_names(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    if get_levels(path)[i] > 900:
        raise ValueError("slot looks corrupt (bad level) — refusing to edit")
    spread = [int(x) for x in b["stats"]]
    hexedit.set_stats(path, slot_num, spread)   # also recomputes level
    new_level = sum(spread) - 79
    return {"slot": slot_num, "name": names[i], "build": b["name"],
            "stats": spread, "level": new_level}


# Spare items safe to convert into upgrade materials (common crafting junk).
DONOR_NAMES = {
    "Rowa Fruit", "Thin Beast Bones", "Turtle Neck Meat", "Root Resin",
    "Gold-Tinged Excrement", "Lump of Flesh", "Erdleaf Flower", "Ruin Fragment",
    "Beast Blood", "Sliver of Meat", "Smoldering Butterfly", "Miquella's Lily",
    "Golden Centipede", "Dewkissed Herba", "Herba", "Rowa Raisin",
    "Fire Blossom", "Toxic Mushroom", "Poison Mushroom", "Mushroom",
    "Trina's Lily", "Tarnished Golden Sunflower", "Arteria Leaf", "String",
    # broadened: common cookbook/crafting materials + expendables
    "Crab Eggs", "Four-Toed Fowl Foot", "Land Octopus Ovary", "Silver Firefly",
    "Cave Moss", "Budding Cave Moss", "Golden Sunflower", "Melted Mushroom",
    "Sacramental Bud", "Blood Tapestry Grease", "Volcanic Stone", "Sanctuary Stone",
    "Old Fang", "Fine Fang", "Great Fang", "Slumbering Egg", "Formic Rock",
    "Crystal Cave Moss", "Nascent Butterfly", "Aeonian Butterfly", "Eye of Yelough",
    "Yellow Ember", "Root Resin", "Blood-Tainted Excrement", "Living Jar Shard",
    "Kukri", "Bewitching Branch", "Warming Stone", "Fan Daggers", "Throwing Dagger",
    "Explosive Stone", "Explosive Greatbolt", "Bone Arrow", "Bone Arrow (Fletched)",
    "Bone Bolt", "Iron Cracked Pot", "Ritual Pot", "Perfume Bottle",
    "Rainbow Stone", "Stormhawk Feather", "Smoldering Butterfly", "Trina's Lily",
    "Mushroom", "Miquella's Lily", "Errdtree's Favor",
}
# Upgrade materials we can grant, in priority order: [name, [id0,id1], qty]
# 999 is the in-game hold cap for these materials.
MAX_STONES = 999
MATERIALS = [
    ("Smithing Stone [1]", [116, 39], MAX_STONES), ("Smithing Stone [2]", [117, 39], MAX_STONES),
    ("Smithing Stone [3]", [118, 39], MAX_STONES), ("Smithing Stone [4]", [119, 39], MAX_STONES),
    ("Smithing Stone [5]", [120, 39], MAX_STONES), ("Smithing Stone [6]", [121, 39], MAX_STONES),
    ("Smithing Stone [7]", [122, 39], MAX_STONES), ("Smithing Stone [8]", [123, 39], MAX_STONES),
    ("Ancient Dragon Smithing Stone", [156, 39], MAX_STONES),
    ("Somber Smithing Stone [1]", [176, 39], MAX_STONES), ("Somber Smithing Stone [2]", [177, 39], MAX_STONES),
    ("Somber Smithing Stone [3]", [178, 39], MAX_STONES), ("Somber Smithing Stone [4]", [179, 39], MAX_STONES),
    ("Somber Smithing Stone [5]", [180, 39], MAX_STONES), ("Somber Smithing Stone [6]", [181, 39], MAX_STONES),
    ("Somber Smithing Stone [7]", [182, 39], MAX_STONES), ("Somber Smithing Stone [8]", [183, 39], MAX_STONES),
    ("Somber Smithing Stone [9]", [216, 39], MAX_STONES),
    ("Somber Ancient Dragon Smithing Stone", [184, 39], MAX_STONES),
    ("Larval Tear", [249, 31], MAX_STONES),
]


def grant_materials(path, slot_num):
    """Give a full set of upgrade materials in one shot — 99 of every Smithing &
    Somber Smithing Stone (incl. both Ancient Dragon stones) plus 99 Golden Seeds
    and 99 Sacred Tears — straight into the inventory via the item-spawn engine.
    INVENTORY ONLY, never touches stats. No donor junk needed."""
    names = get_names(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    if get_levels(path)[i] > 900:
        raise ValueError("slot looks corrupt (bad level) — refusing to edit")
    items = [{"item": n, "kind": "goods", "qty": 99}
             for n in MAX_STONE_NAMES + FLASK_MAT_NAMES]
    res = spawn_items(path, slot_num, items)
    return {"slot": slot_num, "name": names[i],
            "granted": res.get("granted", []), "skipped": res.get("skipped", [])}


def apply_gear(path, slot_num, build_idx):
    """Add a build's actual weapons/armor/talismans/ashes to a slot.
    INVENTORY/GA only — never touches stats."""
    b = BUILDS[build_idx]
    names = get_names(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    if get_levels(path)[i] > 900:
        raise ValueError("slot looks corrupt (bad level) — refusing to edit")
    items = [tuple(x) for x in GEAR.get(b["name"], [])]
    if not items:
        raise ValueError("no gear list for this build")
    res = gear_engine.add_gear(path, slot_num, items)
    return {"slot": slot_num, "name": names[i], "build": b["name"],
            "granted": res["granted"], "skipped": res["skipped"]}


def spawn_items(path, slot_num, specs):
    """Add arbitrary items (from the spawner UI) to a slot. Inventory only."""
    names = get_names(path)
    i = slot_num - 1
    if not names[i]:
        raise ValueError(f"slot {slot_num} is empty")
    if get_levels(path)[i] > 900:
        raise ValueError("slot looks corrupt (bad level) — refusing to edit")
    clean = [(s["item"], s["kind"], int(s.get("qty", 1))) for s in specs]
    res = gear_engine.add_items(path, slot_num, clean)
    return {"slot": slot_num, "name": names[i],
            "granted": res["granted"], "skipped": res["skipped"]}


def game_running():
    """True if an eldenring.exe process is alive (edits won't stick then).
    Works on Linux/Proton (via /proc) and Windows (via tasklist)."""
    if IS_WINDOWS:
        try:
            import subprocess
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq eldenring.exe", "/NH"],
                capture_output=True, text=True, timeout=5,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            ).stdout.lower()
            return "eldenring.exe" in out
        except Exception:
            return False
    # Linux / Proton
    if not os.path.isdir("/proc"):
        return False
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cl = fh.read().decode("utf-8", "ignore").lower()
            if "eldenring.exe" in cl:
                return True
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return False


# ---------------------------------------------------------------------------
PAGE = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Elden Mod</title>
<style>
:root{color-scheme:dark}
body{font:15px/1.5 system-ui,sans-serif;background:#14100a;color:#e8dcc0;margin:0;padding:24px;max-width:820px;margin:auto}
h1{font-weight:600;letter-spacing:.5px;color:#d4af37;margin:0 0 4px}
.sub{color:#9a8f78;margin:0 0 20px;font-size:13px}
.warn{background:#2a1d0d;border:1px solid #6b4e1e;border-radius:8px;padding:10px 14px;font-size:13px;color:#e6cf9a;margin-bottom:18px}
select,input,button{font:inherit}
.savebar{display:flex;gap:8px;align-items:center;margin-bottom:18px;flex-wrap:wrap}
select,input[type=number]{background:#231a0e;color:#e8dcc0;border:1px solid #4a3a1c;border-radius:6px;padding:7px 9px}
.card{background:#1d160c;border:1px solid #3a2d16;border-radius:10px;padding:14px 16px;margin-bottom:12px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.name{font-size:17px;font-weight:600}
.meta{color:#9a8f78;font-size:13px}
.runes{color:#d4af37;font-variant-numeric:tabular-nums}
.actions{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
button{background:#3a2d16;color:#f0e2bf;border:1px solid #5a451f;border-radius:6px;padding:7px 12px;cursor:pointer}
button:hover{background:#4a3a1c}
button.max{background:#6b4e1e;border-color:#8a6626;font-weight:600}
button:disabled{opacity:.4;cursor:not-allowed}
.custom{width:120px}
.bad{color:#c97a5a;font-size:13px}
.toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:#2a3a1d;border:1px solid #5a7a2e;color:#d8f0b8;padding:12px 18px;border-radius:8px;opacity:0;transition:.3s;pointer-events:none}
.toast.show{opacity:1}
.running{background:#3a1414;border:1px solid #8a2e2e;color:#f0b8b8;border-radius:8px;padding:10px 14px;font-size:13px;margin-bottom:14px;font-weight:600}
.loadouts{margin-top:8px;border-top:1px solid #3a2d16;padding-top:10px;display:none}
.loadouts.open{display:block}
.build{background:#241a0d;border:1px solid #3a2d16;border-radius:8px;padding:10px 12px;margin:8px 0}
.bhead{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.btitle{font-weight:600;color:#e8d18a}
.btype{color:#9a8f78;font-size:12px}
.spread{font-size:12px;color:#c9b48a;font-variant-numeric:tabular-nums;margin:4px 0}
.gear{font-size:12.5px;color:#c8bda0;margin-top:4px;line-height:1.45}
.gear b{color:#d4af37;font-weight:600}
.toggle{font-size:13px}
.spawner{margin-top:8px;border-top:1px solid #3a2d16;padding-top:10px;display:none;width:100%}
.spawner.open{display:block}
.sprow{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px}
.spawner select,.spawner input{background:#231a0e;color:#e8dcc0;border:1px solid #4a3a1c;border-radius:6px;padding:6px 8px}
.spsearch{flex:1;min-width:160px}
.spqty{width:70px}
.spresults{max-height:230px;overflow:auto;border:1px solid #3a2d16;border-radius:6px}
.spitem{display:flex;justify-content:space-between;align-items:center;padding:5px 10px;border-bottom:1px solid #2a2113;cursor:pointer}
.spitem:hover{background:#2c2110}
.spitem:last-child{border-bottom:none}
.spitem span{font-size:13px}
.spadd{background:#3a2d16;border:1px solid #5a451f;color:#f0e2bf;border-radius:5px;padding:3px 10px;font-size:12px;cursor:pointer}
.spmeta{color:#9a8f78;font-size:12px;padding:4px 2px}
.statsed{margin-top:8px;border-top:1px solid #3a2d16;padding-top:10px;display:none;width:100%}
.statsed.open{display:block}
.statgrid{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px}
.statbox{display:flex;flex-direction:column;align-items:center;background:#241a0d;border:1px solid #3a2d16;border-radius:6px;padding:5px 8px}
.statbox label{font-size:11px;color:#9a8f78}
.statbox input{width:52px;text-align:center;background:#231a0e;color:#e8dcc0;border:1px solid #4a3a1c;border-radius:5px;padding:4px}
.statlevel{color:#d4af37;font-weight:600;margin-left:6px}
.live{background:#132018;border:1px solid #2e6b4e;border-radius:10px;padding:12px 16px;margin-bottom:18px;display:none}
.live.open{display:block}
.livehead{color:#8ae0b0;font-size:15px}
.livepid{color:#6a9a80;font-size:12px;font-weight:400;margin-left:6px}
.livereadout{font-size:13px;font-weight:600;padding:3px 8px;border-radius:4px;background:#22331f;border:1px solid #3a5a2e;color:#a8d18a}
.livereadout.wait{background:#33301f;border-color:#5a552e;color:#d1c78a}
.livereadout.off{background:#2a2320;border-color:#4a3a2e;color:#c99}
.livesub{color:#8fb3a0;font-size:12.5px;margin:6px 0 10px}
.liverow{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.liverow input[type=number]{width:190px}
.live button{background:#1e4a34;border:1px solid #2e6b4e;color:#d8f0e2}
.live button:hover{background:#2a5c42}
.live button:disabled{opacity:.4;cursor:not-allowed}
.livematches{color:#8ae0b0;font-size:13px;font-variant-numeric:tabular-nums}
.livenote{color:#6a9a80;font-size:11.5px;margin-top:4px}
.live .applybtn{background:#2e8a52;border-color:#3fb069;color:#eafff2;font-weight:600}
.live .applybtn:hover{background:#37a862}
.live select{background:#173226;border:1px solid #2e6b4e;color:#d8f0e2;border-radius:6px;padding:6px 8px}
.live .statbox{background:#173226;border-color:#2e6b4e}
.liveadv{margin-top:10px;border-top:1px solid #2e6b4e;padding-top:6px}
.liveadv summary{color:#8fb3a0;font-size:12.5px;cursor:pointer}
.livespawn{margin-top:10px;border-top:1px solid #2e6b4e;padding-top:8px}
.quickrow{display:flex;gap:8px;flex-wrap:wrap;margin:2px 0 10px}
.live .quickbtn{background:#3a2f12;border:1px solid #d4af37;color:#f0dfa8;font-weight:600;border-radius:7px;padding:7px 12px}
.live .quickbtn:hover{background:#4d3f18}
.livespawn select,.livespawn input{background:#173226;border:1px solid #2e6b4e;color:#d8f0e2;border-radius:6px;padding:6px 8px}
.livespawn .spresults{max-height:200px;overflow:auto;border:1px solid #2e6b4e;border-radius:6px;margin-top:2px}
.livespawn .spitem{border-bottom:1px solid #1c3a2b}
.livespawn .spadd{background:#2e8a52;border:1px solid #3fb069;color:#eafff2;border-radius:5px;padding:3px 10px;font-size:12px;cursor:pointer}
</style></head><body>
<h1>⚔ Elden Mod — Rune & Loadout Editor</h1>
<p class=sub>Set runes or apply a top-10 meta build's stats in one click. Auto-backs-up before every change.</p>
<div id=running class=running style=display:none></div>
<div class=warn><b>Before applying:</b> quit Elden Ring or sit at the Main Menu, then click. Load the character afterwards to see the change. Keep edited characters offline (anti-cheat).</div>

<div class=live id=livepanel>
  <div class=livehead>🎮 <b>Live trainer — no need to close the game</b> <span id=livepid class=livepid></span></div>
  <p class=livesub>Load your character in game, pick it below, and press Apply. No scanning — it finds your character automatically.</p>
  <div class=liverow>
    <label>Loaded character:</label>
    <select id=livechar></select>
    <span id=livestatus class=livematches></span>
  </div>
  <div class=liverow><span id=livereadout class=livereadout>Checking game…</span></div>
  <div class=liverow>
    <input id=liverunes type=number value=999999999 />
    <button class=applybtn onclick="liveRunes()">⚡ Apply Runes</button>
  </div>
  <div class=liverow id=livestatrow></div>
  <div class=liverow>
    <button class=applybtn onclick="liveStats()">⚡ Apply Stats</button>
    <span class=livenote id=livelvl></span>
  </div>
  <div class=livespawn>
    <div class=livehead style=font-size:14px>⚡ Quick fill <span class=livenote>— one click, 99 of each</span></div>
    <div class=quickrow>
      <button class=quickbtn onclick="livePreset('stones')" title="99 of every Smithing & Somber Smithing Stone (incl. Ancient Dragon)">⚒ Max Upgrade Stones</button>
      <button class=quickbtn onclick="livePreset('flask')" title="99 Golden Seeds + 99 Sacred Tears (flask upgrades)">🧪 Max Flask Mats</button>
    </div>
    <div class=livehead style=font-size:14px>🎒 Add items <span class=livenote>— any weapon, armor, talisman, ash of war, or good</span></div>
    <div class=liverow>
      <select id=spkind onchange=liveSearch()>
        <option value=goods selected>Goods / Materials</option>
        <option value=weapons>Weapons</option>
        <option value=armors>Armor</option>
        <option value=talisman>Talismans</option>
        <option value=aow>Ashes of War</option>
      </select>
      <input id=spq class=spsearch type=text placeholder="search e.g. Smithing Stone, Golden Seed, Moonveil" oninput=liveSearch()>
      <input id=spqty class=spqty type=number value=99 min=1 max=999 title="how many to add">
      <button onclick="document.getElementById('spqty').value=1">1</button>
      <button onclick="document.getElementById('spqty').value=99">99</button>
      <button onclick="document.getElementById('spqty').value=999">999</button>
    </div>
    <div class=liverow>
      <label class=livenote><input type=checkbox id=spinworld checked> Add live while playing (writes a full usable stack into the running game — no menu, no reload)</label>
    </div>
    <div id=spresults class=spresults></div>
    <div class=livenote><b>Live add</b> (box ticked) writes the item straight into your running game as a full, usable stack — open your inventory to see it, no menu or reload needed. It only works on the character you have <b>loaded</b> in game. If your live layout can't be verified it won't risk a bad write — it offers the <b>Title-screen</b> method instead (untick the box, be at the title screen or game closed, click Add, then Load), which always works.</div>
  </div>
  <div class=livenote>Run the game OFFLINE / anti-cheat off. Single-player only — keep edited characters offline. Open your inventory/menu in game to refresh the on-screen numbers.</div>
  <details class=liveadv>
    <summary>Advanced: manual value scan (if auto-detect can't find it)</summary>
    <p class=livesub>Type the rune count you see on screen and Scan; if there are several matches, spend or pick up a few runes, type the new number and Narrow — then Set.</p>
    <div class=liverow>
      <input id=liveval type=number placeholder="runes shown on screen" />
      <button onclick="liveScan(false)">🔍 Scan</button>
      <button onclick="liveScan(true)">➜ Narrow</button>
      <span id=livematches class=livematches></span>
    </div>
    <div class=liverow>
      <input id=livenew type=number placeholder="set runes to…" value=999999999 />
      <button id=livewrite onclick="liveWrite()" disabled>✍ Set live</button>
    </div>
  </details>
</div>

<div class=savebar>
  <label>Save file:</label>
  <select id=save></select>
  <button onclick=reloadChars()>↻ Refresh</button>
</div>
<div id=list></div>
<div id=toast class=toast></div>
<script>
let saves=[], current=null, BUILDS=[], CHARS=[];
const PRESETS=[100000,1000000,50000000,999999999];
const STATN=['VIG','MIND','END','STR','DEX','INT','FAI','ARC'];
const fmt=n=>n==null?'—':n.toLocaleString();
function toast(msg,bad){const t=document.getElementById('toast');t.textContent=msg;t.style.borderColor=bad?'#7a3e2e':'#5a7a2e';t.style.background=bad?'#3a1d1d':'#2a3a1d';t.className='toast show';setTimeout(()=>t.className='toast',2800);}
let liveAttached=false;
async function checkStatus(){
  let s;
  try{ s=await(await fetch('/api/status')).json(); }catch(e){ return; }
  const el=document.getElementById('running');
  const lp=document.getElementById('livepanel');
  if(s.game_running){
    el.style.display='block';
    el.innerHTML='⚠ Elden Ring is RUNNING — save-file edits below are blocked (the game would overwrite them). Use the green <b>Live edit</b> panel above to change runes without closing the game.';
    lp.classList.add('open');
    if(!liveAttached){liveAttached=true;
      try{const r=await(await fetch('/api/live/attach',{method:'POST'})).json();
        if(r.pid)document.getElementById('livepid').textContent='(attached to pid '+r.pid+')';}catch(e){}}
  }else{
    el.style.display='none';
    lp.classList.remove('open');
    liveAttached=false;document.getElementById('livepid').textContent='';
  }
  livePoll();
}
async function livePost(url,body){
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
  return r.json();
}
let livePollBusy=false;
async function livePoll(){
  const lp=document.getElementById('livepanel');const out=document.getElementById('livereadout');
  if(!out)return;
  if(!lp.classList.contains('open')){out.className='livereadout off';out.textContent='Game not running — start Elden Ring (offline) to edit live.';return;}
  const c=liveSelChar();
  if(!c){out.className='livereadout wait';out.textContent='Pick your loaded character above.';return;}
  if(livePollBusy)return;livePollBusy=true;
  let r;try{r=await livePost('/api/live/poll',{path:current,slot:c.slot});}catch(e){livePollBusy=false;return;}
  livePollBusy=false;
  if(!r||!r.running){out.className='livereadout off';out.textContent='Game not running.';return;}
  if(r.found){out.className='livereadout';out.textContent='✓ '+r.name+' found in game — '+(r.runes!=null?Number(r.runes).toLocaleString()+' runes':'live')+' • ready to Apply';}
  else{out.className='livereadout wait';out.textContent='⏳ '+(r.hint||'load this character in game to edit it live');}
}
async function liveScan(narrow){
  const v=parseInt(document.getElementById('liveval').value,10);
  if(!(v>=0)){toast('Type the rune count shown on your screen first.',true);return;}
  document.getElementById('livematches').textContent='scanning…';
  let r;try{r=await livePost('/api/live/scan',{value:v,narrow:narrow});}catch(e){toast('Scan failed: '+e,true);return;}
  if(r.error){document.getElementById('livematches').textContent='';toast(r.error,true);return;}
  const m=document.getElementById('livematches');
  m.textContent=r.matches+' match'+(r.matches==1?'':'es')+(r.can_write?' — ready to Set ✓':(r.matches>0?' — Narrow it down':' — nothing found, re-check the number'));
  document.getElementById('livewrite').disabled=!r.can_write;
}
async function liveWrite(){
  const nv=parseInt(document.getElementById('livenew').value,10);
  if(!(nv>=0)){toast('Enter a value to set.',true);return;}
  let r;try{r=await livePost('/api/live/write',{value:nv});}catch(e){toast('Write failed: '+e,true);return;}
  if(r.error){toast(r.error,true);return;}
  toast('Set '+r.written+' live to '+nv.toLocaleString()+' — open your inventory/menu in game to refresh the counter ✓');
}
function populateLiveChars(){
  const sel=document.getElementById('livechar');if(!sel)return;
  const prev=sel.value;                       // remember what was picked
  const ed=CHARS.filter(c=>c.editable);
  sel.innerHTML=ed.map(c=>`<option value="${c.slot}">${c.name} — Lv ${c.level} (slot ${c.slot})</option>`).join('');
  if(prev && ed.some(c=>String(c.slot)===String(prev))) sel.value=prev;   // keep the selection
  renderLiveStats();
  sel.onchange=()=>{renderLiveStats();livePoll();};
  livePoll();
}
function liveSelChar(){const s=document.getElementById('livechar');return CHARS.find(c=>c.slot==(s&&s.value));}
function renderLiveStats(){
  const row=document.getElementById('livestatrow');if(!row)return;
  const c=liveSelChar();if(!c||!c.stats){row.innerHTML='';return;}
  row.innerHTML=STATN.map((n,i)=>
    `<div class=statbox><label>${n}</label><input type=number min=1 max=99 id=lst${i} value=${c.stats[i]} oninput=liveLvl()></div>`).join('');
  liveLvl();
}
function liveLvl(){
  let sum=0;for(let i=0;i<8;i++){const e=document.getElementById('lst'+i);if(e)sum+=Math.max(1,Math.min(99,+e.value||1));}
  const el=document.getElementById('livelvl');if(el)el.textContent='Level updates automatically → '+(sum-79);
}
async function liveRunes(){
  const c=liveSelChar();if(!c){toast('Pick your loaded character first.',true);return;}
  const v=parseInt(document.getElementById('liverunes').value,10);
  if(!(v>=0)){toast('Enter a rune amount.',true);return;}
  document.getElementById('livestatus').textContent='finding character in game…';
  let r;try{r=await livePost('/api/live/runes',{path:current,slot:c.slot,value:v});}catch(e){toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.error){toast(r.error,true);return;}
  toast(r.name+': runes set to '+r.value.toLocaleString()+' live ✓ (open a menu in game to refresh)');
  livePoll();
}
async function liveStats(){
  const c=liveSelChar();if(!c){toast('Pick your loaded character first.',true);return;}
  const stats=[];for(let i=0;i<8;i++){stats.push(Math.max(1,Math.min(99,+document.getElementById('lst'+i).value||1)));}
  document.getElementById('livestatus').textContent='finding character in game…';
  let r;try{r=await livePost('/api/live/stats',{path:current,slot:c.slot,stats});}catch(e){toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.error){toast(r.error,true);return;}
  toast(r.name+': stats applied live, level '+r.level+' ✓ (open a menu in game to refresh)');
  livePoll();
}
let liveSearchT=null;
function liveSearch(){
  clearTimeout(liveSearchT);
  liveSearchT=setTimeout(async()=>{
    const kind=document.getElementById('spkind').value;
    const q=document.getElementById('spq').value.trim();
    const box=document.getElementById('spresults');
    if(q.length<1){box.innerHTML='<div class=spmeta>Type to search '+kind+'…</div>';return;}
    let data;try{data=await(await fetch('/api/catalog?kind='+kind+'&q='+encodeURIComponent(q))).json();}catch(e){return;}
    const items=(data[kind]&&data[kind].items)||[];
    if(!items.length){box.innerHTML='<div class=spmeta>No matches.</div>';return;}
    box.innerHTML=items.slice(0,60).map(n=>
      `<div class=spitem><span>${n}</span><button class=spadd onclick='liveAddItem(${JSON.stringify(n)},${JSON.stringify(kind)})'>+ Add</button></div>`).join('');
  },180);
}
async function spawnToSave(name,kind,qty,c){
  document.getElementById('livestatus').textContent='adding '+name+'…';
  let r;try{r=await livePost('/api/live/spawn',{path:current,slot:c.slot,items:[{item:name,kind:kind,qty:qty}]});}
  catch(e){document.getElementById('livestatus').textContent='';toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.error){toast(r.error,true);return;}
  if(r.granted&&r.granted.length){
    toast('Added '+qty+'x '+name+' to '+c.name+' with a full stack — go to the TITLE screen and LOAD to see it.');
  }else{toast('Could not add '+name+(r.skipped&&r.skipped[0]?': '+r.skipped[0].reason:''),true);}
}
async function liveAddItem(name,kind){
  const c=liveSelChar();if(!c){toast('Pick a character first.',true);return;}
  const qty=Math.max(1,Math.min(999,+document.getElementById('spqty').value||1));
  const inworld=document.getElementById('spinworld').checked;
  if(!inworld){
    if(!confirm('Add '+qty+'x '+name+' to '+c.name+'?  Be at the Elden Ring TITLE screen (or game closed) now, NOT in a loaded game. After it is added, LOAD this character and the full stack will be there.')) return;
    return spawnToSave(name,kind,qty,c);
  }
  document.getElementById('livestatus').textContent='adding '+name+' live…';
  let r;try{r=await livePost('/api/live/spawn_inworld',{path:current,slot:c.slot,items:[{item:name,kind:kind,qty:qty}]});}
  catch(e){document.getElementById('livestatus').textContent='';toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.granted&&r.granted.length&&!r.error){
    toast('Added '+qty+'x '+name+' to '+c.name+' LIVE — open your inventory in game to see it');livePoll();return;
  }
  if(confirm('Live in-world add did not stick for '+name+' (brand-new items cannot be safely injected mid-session). Use the reliable method instead? Go to the Elden Ring TITLE screen, then click OK to write it to your save with a full stack, ready when you LOAD.')){
    return spawnToSave(name,kind,qty,c);
  }
}
async function presetToSave(preset,c,label){
  document.getElementById('livestatus').textContent='adding '+label+'…';
  let r;try{r=await livePost('/api/live/preset',{path:current,slot:c.slot,preset:preset,inworld:false});}
  catch(e){document.getElementById('livestatus').textContent='';toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.error){toast(r.error,true);return;}
  if(r.granted&&r.granted.length){toast('Added '+r.count+' stacks ('+label+') to '+c.name+' — go to the TITLE screen and LOAD to see them.');}
  else{toast('Could not add '+label+(r.skipped&&r.skipped[0]?': '+r.skipped[0].reason:''),true);}
}
async function livePreset(preset){
  const c=liveSelChar();if(!c){toast('Pick your loaded character first.',true);return;}
  const inworld=document.getElementById('spinworld').checked;
  const label=preset==='stones'?'all upgrade stones, 99 each':'flask mats (99 seeds + 99 tears)';
  if(!inworld){
    if(!confirm('Add '+label+' to '+c.name+'?  Be at the Elden Ring TITLE screen (or game closed) now. After it is added, LOAD this character.')) return;
    return presetToSave(preset,c,label);
  }
  document.getElementById('livestatus').textContent='adding '+label+' live…';
  let r;try{r=await livePost('/api/live/preset',{path:current,slot:c.slot,preset:preset,inworld:true});}
  catch(e){document.getElementById('livestatus').textContent='';toast('Failed: '+e,true);return;}
  document.getElementById('livestatus').textContent='';
  if(r.granted&&r.granted.length&&!r.error){
    toast('Added '+r.count+' stacks ('+label+') to '+c.name+' LIVE — open your inventory in game to see them');livePoll();return;
  }
  if(confirm('Live add could not be verified ('+((r&&r.error)||'layout mismatch')+'). Use the reliable method instead? Go to the Elden Ring TITLE screen, then click OK to write '+label+' to your save, ready when you LOAD.')){
    return presetToSave(preset,c,label);
  }
}
async function init(){
  try{
    BUILDS=await(await fetch('/api/builds')).json();
    saves=await(await fetch('/api/saves')).json();
  }catch(e){
    document.getElementById('list').innerHTML='<p class=bad>Could not reach the editor server. '+
      'Start it with <code>./run.sh</code> and reload this page.</p>';
    return;
  }
  const sel=document.getElementById('save');
  sel.innerHTML=saves.map((s,i)=>`<option value="${i}">${s.replace(/^.*EldenRing\\//,'…/')}</option>`).join('');
  sel.onchange=reloadChars;
  checkStatus();setInterval(checkStatus,5000);
  if(saves.length){reloadChars();}else{document.getElementById('list').innerHTML='<p class=bad>No ER0000.sl2 save found in the usual Steam/Proton location.</p>';}
}
function buildsHtml(slot){
  return BUILDS.map((b,bi)=>{
    const sp=b.stats.map((v,i)=>`${STATN[i]} ${v}`).join('  ');
    const lvl=b.stats.reduce((a,c)=>a+c,0)-79;
    const tals=b.talismans.join(', ');
    return `<div class=build><div class=bhead>
      <div><span class=btitle>${b.name}</span> <span class=btype>· ${b.type}</span></div>
      <div style="display:flex;gap:6px">
      <button onclick="applyBuild(${slot},${bi})">Apply stats (Lv ${lvl})</button>
      <button class=max onclick="applyGear(${slot},${bi})" title="Adds the real weapon, armor set, talismans and ash of war to inventory. Does not change stats.">⚔ Add gear</button>
      </div></div>
      <div class=spread>${sp}</div>
      <div class=gear><b>Weapon:</b> ${b.weapon} &nbsp; <b>Skill:</b> ${b.ash}<br>
      <b>Talismans:</b> ${tals}<br><b>Armor:</b> ${b.armor}<br>
      <b>Get it:</b> ${b.where}</div></div>`;
  }).join('');
}
async function reloadChars(){
  const idx=document.getElementById('save').value;current=saves[idx];
  const listEl=document.getElementById('list');
  listEl.innerHTML='<p class=meta>Loading…</p>';
  let chars;
  try{
    const r=await fetch('/api/chars?path='+encodeURIComponent(current));
    chars=await r.json();
  }catch(e){
    listEl.innerHTML='<p class=bad>Could not reach the editor server. Is it still running? '+
      'Re-run <code>./run.sh</code> in a terminal, then reload this page.</p>';
    return;
  }
  if(chars.error){listEl.innerHTML='<p class=bad>'+chars.error+'</p>';return;}
  CHARS=chars;populateLiveChars();
  listEl.innerHTML=chars.map(c=>{
    const btns=c.editable?PRESETS.map(p=>`<button class="${p===999999999?'max':''}" onclick="setRunes(${c.slot},${p})">${p>=1e6?(p/1e6)+'M':(p/1e3)+'k'}</button>`).join('')
      +` <input class=custom type=number min=0 max=999999999 placeholder=custom id=cst${c.slot}><button onclick="setRunes(${c.slot},+document.getElementById('cst${c.slot}').value)">Set</button>`
      +` <button class=toggle onclick="grantMats(${c.slot})" title="Gives 99 of every smithing & somber stone + 99 Golden Seeds + 99 Sacred Tears. Does not touch stats.">⛏ Materials</button>`
      +` <button class=toggle onclick="toggleStats(${c.slot})" title="Manually set this character's attributes. You choose the values.">📊 Edit stats</button>`
      +` <button class=toggle onclick="toggleSpawner(${c.slot})" title="Search and add any weapon, armor, talisman, ash of war, or good.">🔍 Spawn item</button>`
      +` <button class=toggle onclick="document.getElementById('lo${c.slot}').classList.toggle('open')">Loadouts ▾</button>`
      :'<span class=bad>not editable (corrupt/modded slot)</span>';
    const st=c.editable?statsHtml(c.slot,c.stats):'';
    const sp=c.editable?spawnerHtml(c.slot):'';
    const lo=c.editable?`<div class=loadouts id=lo${c.slot}>${buildsHtml(c.slot)}</div>`:'';
    return `<div class=card><div style=flex:1><div class=name>${c.name}</div>
      <div class=meta>Slot ${c.slot} · Level ${c.level} · Runes <span class=runes>${fmt(c.runes)}</span></div></div>
      <div class=actions>${btns}</div>${st}${sp}${lo}</div>`;
  }).join('');
}
const STAT_LABELS=['VIG','MIND','END','STR','DEX','INT','FAI','ARC'];
function statsHtml(slot,stats){
  const boxes=STAT_LABELS.map((n,i)=>
    `<div class=statbox><label>${n}</label>
     <input type=number min=1 max=99 id=st${slot}_${i} value=${stats[i]} oninput="updLevel(${slot})"></div>`
  ).join('');
  const lvl=stats.reduce((a,c)=>a+c,0)-79;
  return `<div class=statsed id=se${slot}>
    <div class=statgrid>${boxes}</div>
    <div class=spmeta>Resulting level: <span class=statlevel id=stl${slot}>${lvl}</span>
      &nbsp; <button class=max onclick="applyStats(${slot})">Apply my stats</button></div>
  </div>`;
}
function toggleStats(slot){document.getElementById('se'+slot).classList.toggle('open');}
function updLevel(slot){
  let sum=0;for(let i=0;i<8;i++){sum+=Math.max(1,Math.min(99,+document.getElementById(`st${slot}_${i}`).value||1));}
  document.getElementById('stl'+slot).textContent=sum-79;
}
async function applyStats(slot){
  const stats=[];for(let i=0;i<8;i++){stats.push(Math.max(1,Math.min(99,+document.getElementById(`st${slot}_${i}`).value||1)));}
  const res=await(await fetch('/api/stats',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot,stats})})).json();
  if(res.error){toast(res.error,true);return;}
  toast(`${res.name}: stats set, level ${res.level} ✓`);
  reloadChars();
}
function spawnerHtml(slot){
  return `<div class=spawner id=sp${slot}>
    <div class=sprow>
      <select id=spk${slot} onchange="searchItems(${slot})">
        <option value=weapons>Weapons</option>
        <option value=armors>Armor</option>
        <option value=talisman>Talismans</option>
        <option value=aow>Ashes of War</option>
        <option value=goods>Goods / Magic</option>
      </select>
      <input class=spsearch id=spq${slot} placeholder="Search items…" oninput="searchItems(${slot})">
      <input class=spqty type=number id=spn${slot} value=1 min=1 max=999 title="Quantity (goods only)">
    </div>
    <div class=spmeta id=spm${slot}>Type to search.</div>
    <div class=spresults id=spr${slot}></div>
  </div>`;
}
let spTimer={};
function toggleSpawner(slot){
  const el=document.getElementById('sp'+slot);
  el.classList.toggle('open');
  if(el.classList.contains('open')) searchItems(slot);
}
async function searchItems(slot){
  const kind=document.getElementById('spk'+slot).value;
  const q=document.getElementById('spq'+slot).value;
  clearTimeout(spTimer[slot]);
  spTimer[slot]=setTimeout(async()=>{
    const cat=await(await fetch(`/api/catalog?kind=${kind}&q=${encodeURIComponent(q)}`)).json();
    const c=cat[kind];
    document.getElementById('spm'+slot).textContent=`${c.count} match${c.count===1?'':'es'}`+(c.count>c.items.length?` (showing first ${c.items.length})`:'');
    document.getElementById('spr'+slot).innerHTML=c.items.map(n=>
      `<div class=spitem><span>${n.replace(/</g,'&lt;')}</span><button class=spadd onclick='spawnItem(${slot},${JSON.stringify(n)},${JSON.stringify(kind)})'>+ add</button></div>`
    ).join('')||'<div class=spmeta>No matches.</div>';
  },180);
}
async function spawnItem(slot,name,kind){
  const qty=+document.getElementById('spn'+slot).value||1;
  toast(`Adding ${name}…`);
  const res=await(await fetch('/api/spawn',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot,items:[{item:name,kind,qty}]})})).json();
  if(res.error){toast(res.error,true);return;}
  if(res.granted.length){const g=res.granted[0];toast(`${res.name}: added ${g.item}${g.qty>1?' x'+g.qty:''} ✓`);}
  else{toast(`Could not add ${name}: ${(res.skipped[0]||{}).reason||'unknown'}`,true);}
}
async function setRunes(slot,val){
  if(!(val>=0)){toast('enter a number',true);return;}
  const res=await(await fetch('/api/set',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot,value:val})})).json();
  if(res.error){toast(res.error,true);return;}
  toast(`${res.name}: ${res.old.toLocaleString()} → ${res.new.toLocaleString()} runes ✓`);
  reloadChars();
}
async function applyBuild(slot,bi){
  const res=await(await fetch('/api/build',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot,build:bi})})).json();
  if(res.error){toast(res.error,true);return;}
  toast(`${res.name}: ${res.build} stats applied (Lv ${res.level}) ✓`);
  reloadChars();
}
async function applyGear(slot,bi){
  toast('Adding gear… (this takes a few seconds)');
  const res=await(await fetch('/api/gear',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot,build:bi})})).json();
  if(res.error){toast(res.error,true);return;}
  const g=res.granted.length, s=res.skipped.length;
  toast(`${res.name}: added ${g} items to inventory`+(s?` (${s} skipped)`:'')+` ✓`);
  reloadChars();
}
async function grantMats(slot){
  const res=await(await fetch('/api/materials',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({path:current,slot})})).json();
  if(res.error){toast(res.error,true);return;}
  const g=res.granted.length;
  if(g===0){toast(`${res.name}: could not add materials`+(res.skipped&&res.skipped[0]?' — '+res.skipped[0].reason:''),true);return;}
  const sk=res.skipped&&res.skipped.length?` (${res.skipped.length} skipped — inventory near full)`:'';
  toast(`${res.name}: added ${g} material stacks — 99 of every stone + Golden Seeds + Sacred Tears ✓${sk}`);
  reloadChars();
}
init();
</script></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if u.path == "/api/saves":
            return self._send(200, json.dumps(find_saves()))
        if u.path == "/api/status":
            return self._send(200, json.dumps({"game_running": game_running()}))
        if u.path == "/api/builds":
            return self._send(200, json.dumps(BUILDS))
        if u.path == "/api/catalog":
            q = urllib.parse.parse_qs(u.query)
            kind = q.get("kind", [None])[0]
            query = q.get("q", [""])[0]
            return self._send(200, json.dumps(gear_engine.catalog(kind, query)))
        if u.path == "/api/chars":
            q = urllib.parse.parse_qs(u.query)
            path = q.get("path", [""])[0]
            try:
                return self._send(200, json.dumps(read_characters(path)))
            except Exception as e:
                return self._send(200, json.dumps({"error": str(e)}))
        return self._send(404, "{}")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        n = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(n) or b"{}") if n else {}
        if path in ("/api/set", "/api/build", "/api/materials", "/api/gear",
                    "/api/spawn", "/api/stats") and game_running():
            return self._send(200, json.dumps({"error":
                "Elden Ring is running — close it to the DESKTOP first, or the "
                "game will overwrite this edit. Then click again."}))
        edits = {
            "/api/set": lambda p: set_runes(p, int(data["slot"]), int(data["value"])),
            "/api/build": lambda p: apply_build(p, int(data["slot"]), int(data["build"])),
            "/api/materials": lambda p: grant_materials(p, int(data["slot"])),
            "/api/gear": lambda p: apply_gear(p, int(data["slot"]), int(data["build"])),
            "/api/spawn": lambda p: spawn_items(p, int(data["slot"]), data["items"]),
            "/api/stats": lambda p: set_character_stats(p, int(data["slot"]), data["stats"]),
        }
        if path in edits:
            try:
                res = _run_edit(data["path"], lambda: edits[path](data["path"]))
                return self._send(200, json.dumps(res))
            except Exception as e:
                return self._send(200, json.dumps({"error": str(e)}))
        # --- live in-game memory editing (requires the game to be RUNNING) ---
        live = {
            "/api/live/attach": lambda: live_attach(),
            "/api/live/poll": lambda: live_poll(data["path"], int(data["slot"])),
            "/api/live/scan": lambda: live_scan(data["value"], data.get("narrow", False)),
            "/api/live/write": lambda: live_write(data["value"]),
            "/api/live/locate": lambda: live_locate(data["path"], int(data["slot"])),
            "/api/live/runes": lambda: live_max_runes(data["path"], int(data["slot"]), int(data["value"])),
            "/api/live/stats": lambda: live_apply_stats(data["path"], int(data["slot"]), data["stats"]),
            "/api/live/spawn": lambda: live_spawn(data["path"], int(data["slot"]), data["items"]),
            "/api/live/spawn_inworld": lambda: live_spawn_inworld(data["path"], int(data["slot"]), data["items"]),
            "/api/live/preset": lambda: live_preset(data["path"], int(data["slot"]), data["preset"], data.get("inworld", True), data.get("qty", 99)),
        }
        if path in live:
            try:
                with _LIVE_LOCK:
                    return self._send(200, json.dumps(live[path]()))
            except Exception as e:
                return self._send(200, json.dumps({"error": str(e)}))
        return self._send(404, "{}")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    try:
        httpd = Server(("127.0.0.1", PORT), Handler)
    except OSError as e:
        print(f"\n  Could not start on port {PORT}: {e}")
        print("  Another copy may already be running — close it, or reboot, then retry.\n")
        sys.exit(1)
    url = f"http://127.0.0.1:{PORT}"
    print(f"\n  Elden Mod running at  {url}")
    print("  Press Ctrl+C to stop.\n")
    if not os.environ.get("ELDEN_NO_BROWSER"):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped.")


if __name__ == "__main__":
    main()
