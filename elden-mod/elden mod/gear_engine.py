"""Headless bridge to alfizari's Elden Ring Save Editor for adding real
weapons / armor / talismans / ashes of war.

We reuse alfizari's community-tested spawn_weapons / spawn_goods verbatim
(instead of re-porting the fragile GaItem format) by importing his module with
tkinter stubbed out, then driving it on one character slot at a time.

Slot layout in ER0000.sl2 (same constants alfizari's recalc_checksum uses):
  slot i data  = bytes[0x310 + i*0x280010 : +0x280000]   (0x280000 = 2,621,440)
spawn_weapons/spawn_goods preserve the slot's byte length, so the edited slot
splices straight back and recalc_checksum fixes the hashes.
"""
import os
import io
import sys
import glob
import shutil
import datetime
import contextlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)
# When bundled by PyInstaller, Final + its Resources sit at sys._MEIPASS root;
# in source mode they live under engine_alf/.
ALF_DIR = sys._MEIPASS if FROZEN else os.path.join(HERE, "engine_alf")

SLOT_DATA_START = 0x310
SLOT_STRIDE = 0x280010
SLOT_LEN = 0x280000

# --- import alfizari's module headlessly -----------------------------------
for _m in ("tkinter", "tkinter.ttk", "tkinter.filedialog",
           "tkinter.messagebox", "tkinter.font"):
    sys.modules[_m] = mock.MagicMock()
sys.path.insert(0, ALF_DIR)
_cwd = os.getcwd()
if not FROZEN:
    os.chdir(ALF_DIR)      # source mode: Final loads Resources relative to cwd/__file__
try:
    import Final as alf     # noqa: E402
finally:
    if not FROZEN:
        os.chdir(_cwd)

# name -> id maps (hex string "AA BB CC DD")
WEAPONS = alf.weapons_sorted_json | alf.weapons_json
ARMORS = alf.armor_json
TALISMANS = alf.talisman_json
AOWS = alf.aow_json
GOODS = alf.goods_and_magic_json          # consumables, magic/incantations, etc.

CATALOG = {
    "weapons": WEAPONS, "armors": ARMORS, "talisman": TALISMANS,
    "aow": AOWS, "goods": GOODS,
}
# nicer labels for the UI
KIND_LABELS = {
    "weapons": "Weapons", "armors": "Armor", "talisman": "Talismans",
    "aow": "Ashes of War", "goods": "Goods / Magic",
}


def _slot_bounds(slot_num):
    off = SLOT_DATA_START + (slot_num - 1) * SLOT_STRIDE
    return off, off + SLOT_LEN


def _load_slot(sl2_bytes, slot_num):
    a, b = _slot_bounds(slot_num)
    return sl2_bytes[a:b]


def resolve(name, kind):
    table = CATALOG[kind]
    if name in table:
        return name
    # tolerant match (case / punctuation)
    key = name.lower().replace("'", "").replace("  ", " ").strip()
    for k in table:
        if k.lower().replace("'", "").strip() == key:
            return k
    return None


def catalog(kind=None, query="", limit=300):
    """Return item names for a category (or all), optionally filtered."""
    q = query.lower().strip()
    out = {}
    kinds = [kind] if kind else list(CATALOG)
    for k in kinds:
        names = [n for n in CATALOG[k] if q in n.lower()] if q else list(CATALOG[k])
        names.sort()
        out[k] = {"label": KIND_LABELS[k], "count": len(names), "items": names[:limit]}
    return out


GOODS_CAT = 0xB0000000       # goods item-handle category bits (smithing stones, seeds…)


def spawn_on_slot(slot_bytes, specs):
    """Run alfizari's spawn logic on a raw 0x280000-byte slot buffer and return
    (new_slot_bytes, granted, skipped). No file I/O — this is the shared core so
    the SAME proven code path serves both save-writes and LIVE memory edits.
    alf prints verbosely; we swallow it to keep the console clean."""
    if len(slot_bytes) != SLOT_LEN:
        raise ValueError("slot extraction size mismatch")
    with contextlib.redirect_stdout(io.StringIO()):
        alf.data = bytes(slot_bytes)
        alf.gaprint(alf.data)
        alf.inventoryprint(alf.data)
        granted, skipped = [], []
        for name, kind, qty in specs:
            if kind not in CATALOG:
                skipped.append({"item": name, "reason": f"unknown kind {kind}"})
                continue
            real = resolve(name, kind)
            if real is None:
                skipped.append({"item": name, "reason": "id not found"})
                continue
            qty = max(1, min(int(qty), 999))
            before = len(alf.data)
            if kind in ("talisman", "goods"):
                itype = "talisman" if kind == "talisman" else "goods"
                newdata, full = alf.spawn_goods(real, qty, itype)
            else:                                   # weapons / armors / aow
                newdata, full = alf.spawn_weapons(real, kind)
            if newdata is None or full:
                skipped.append({"item": name, "reason": "no free inventory slot"})
                continue
            if len(newdata) != before:
                skipped.append({"item": name, "reason": "inventory full (needs storage) — skipped"})
                continue
            alf.data = newdata
            alf.gaprint(alf.data)
            alf.inventoryprint(alf.data)
            granted.append({"item": real, "kind": kind,
                            "qty": qty if kind in ("talisman", "goods") else 1})
    if len(alf.data) != SLOT_LEN:
        raise ValueError("edited slot changed length — aborting")
    return bytes(alf.data), granted, skipped


def goods_ids(slot_bytes):
    """Set of goods item-handles present in a slot's inventory. Used to confirm
    a chunk of LIVE memory really is this character's inventory before writing."""
    with contextlib.redirect_stdout(io.StringIO()):
        ga_end = alf.gaprint(slot_bytes)
    start = ga_end + 505 + 0x1af
    end = min(ga_end + 37365 + 0x1af, len(slot_bytes) - 12)
    ids, off = set(), start
    while off <= end:
        h = int.from_bytes(slot_bytes[off:off + 4], "little")
        if (h & 0xF0000000) == GOODS_CAT:
            ids.add(h)
        off += 12
    return ids


def add_items(sl2_path, slot_num, specs):
    """specs: list of (name, kind, qty). kind in weapons/armors/talisman/aow/goods.
    Adds each to the character's inventory. INVENTORY/GA only — never stats.
    Returns {granted, skipped}. Writes only if at least one item added."""
    with open(sl2_path, "rb") as fh:
        sl2 = fh.read()

    new_slot, granted, skipped = spawn_on_slot(_load_slot(sl2, slot_num), specs)
    if not granted:
        return {"granted": [], "skipped": skipped}

    a, b = _slot_bounds(slot_num)
    new_sl2 = sl2[:a] + new_slot + sl2[b:]
    with open(sl2_path, "wb") as fh:
        fh.write(new_sl2)
    alf.recalc_checksum(sl2_path)
    return {"granted": granted, "skipped": skipped}


def add_gear(sl2_path, slot_num, items):
    """Back-compat wrapper: items = list of (name, kind) at qty 1."""
    return add_items(sl2_path, slot_num, [(n, k, 1) for n, k in items])
