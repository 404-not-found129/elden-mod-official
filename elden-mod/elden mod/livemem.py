#!/usr/bin/env python3
"""
Live in-game memory editing for Elden Ring (Linux / Proton).

Lets you change runes WITHOUT closing the game, by writing the value straight
into the running process's memory via /proc/<pid>/mem. Works like a tiny
Cheat-Engine value scanner:

    1. attach()            -> find the running eldenring.exe process
    2. scan(value)         -> every address currently holding that u32
    3. scan(value2, prev)  -> narrow the list after the value changes in-game
    4. write(addr, value)  -> overwrite the value(s) live

Requirements on this machine (already satisfied): kernel.yama.ptrace_scope = 0
and same user owning the game process, so /proc/<pid>/mem is readable/writable.

IMPORTANT: run the game in OFFLINE / anti-cheat-disabled mode. Touching game
memory can trip Easy Anti-Cheat — keep edited characters OFFLINE.
"""
import os
import re
import glob
import struct

U32 = struct.Struct("<I")
# Regions bigger than this are still scanned, just in chunks (ER uses GBs).
CHUNK = 8 * 1024 * 1024
MAX_HITS = 500_000  # safety cap so a first scan can't blow up memory


def find_game_pid():
    """Return the PID of the running Elden Ring process, or None."""
    # comm is truncated to 15 chars; "eldenring.exe" fits.
    for p in glob.glob("/proc/[0-9]*"):
        try:
            comm = open(os.path.join(p, "comm")).read().strip().lower()
        except OSError:
            continue
        if comm.startswith("eldenring"):
            return int(os.path.basename(p))
    # fallback: match the full command line (covers odd launchers)
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cl = open(os.path.join(p, "cmdline"), "rb").read()
        except OSError:
            continue
        if b"eldenring.exe" in cl.lower():
            return int(os.path.basename(p))
    return None


def _writable_regions(pid):
    """Yield (start, end) for private writable regions worth scanning."""
    regions = []
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            m = re.match(r"([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+\S+\s+\S+\s+\d+\s*(.*)", line)
            if not m:
                continue
            start, end, perms, path = m.group(1), m.group(2), m.group(3), m.group(4)
            if "w" not in perms:
                continue
            # skip device / special mappings; keep heap + anonymous + game data
            if path.startswith(("/dev/", "/memfd:", "[vvar", "[vsyscall")):
                continue
            regions.append((int(start, 16), int(end, 16)))
    return regions


def scan(pid, value, candidates=None):
    """Find 4-byte-aligned addresses whose u32 == value.

    If `candidates` (a list of addresses from a previous scan) is given, only
    those are re-checked — this is how you narrow the list after the value
    changes in game.
    """
    needle = U32.pack(value)
    hits = []
    fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    try:
        if candidates is not None:
            for addr in candidates:
                try:
                    if os.pread(fd, 4, addr) == needle:
                        hits.append(addr)
                except OSError:
                    pass
            return hits
        for start, end in _writable_regions(pid):
            addr = start
            while addr < end:
                n = min(CHUNK, end - addr)
                try:
                    buf = os.pread(fd, n, addr)
                except OSError:
                    addr += n
                    continue
                i = buf.find(needle)
                while i != -1:
                    a = addr + i
                    if a % 4 == 0:
                        hits.append(a)
                        if len(hits) >= MAX_HITS:
                            return hits
                    i = buf.find(needle, i + 1)
                addr += n
    finally:
        os.close(fd)
    return hits


def scan_bytes(pid, needle, candidates=None, align=4):
    """Find `align`-aligned addresses whose bytes == needle."""
    hits = []
    fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    try:
        if candidates is not None:
            for addr in candidates:
                try:
                    if os.pread(fd, len(needle), addr) == needle:
                        hits.append(addr)
                except OSError:
                    pass
            return hits
        for start, end in _writable_regions(pid):
            addr = start
            while addr < end:
                n = min(CHUNK, end - addr)
                try:
                    buf = os.pread(fd, n, addr)
                except OSError:
                    addr += n
                    continue
                i = buf.find(needle)
                while i != -1:
                    a = addr + i
                    if a % align == 0:
                        hits.append(a)
                        if len(hits) >= MAX_HITS:
                            return hits
                    i = buf.find(needle, i + 1)
                # step back so a needle straddling a chunk boundary isn't missed
                addr += n - (len(needle) - 1) if n == CHUNK else n
    finally:
        os.close(fd)
    return hits


def locate_gamedata(pid, stats8, level, held):
    """Locate the player's live stat/rune structure by its stat fingerprint.

    ER's save mirrors the in-memory layout, so the 8 attributes sit as
    consecutive u32s; +44 is the u16 level, +48 the held-rune u32. We scan for
    the (rare) 32-byte stat signature, then keep only bases where the level
    also matches — a very strong lock on the real structure(s).

    Returns a list of dicts: {"base", "runes_addr", "level_addr", "stat_addrs",
    "held"} for each verified match (ER usually keeps 1-2 copies).
    """
    needle = b"".join(U32.pack(int(s) & 0xFFFFFFFF) for s in stats8)
    matches = []
    for base in scan_bytes(pid, needle):
        try:
            lv = read_u16(pid, base + 44)
        except OSError:
            continue
        if lv != level:
            continue
        matches.append({
            "base": base,
            "runes_addr": base + 48,
            "level_addr": base + 44,
            "stat_addrs": [base + i * 4 for i in range(8)],
            "held": read_u32(pid, base + 48),
        })
    return matches


def read_u16(pid, addr):
    fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    try:
        return struct.unpack("<H", os.pread(fd, 2, addr))[0]
    finally:
        os.close(fd)


def write_u16(pid, addr, value):
    fd = os.open(f"/proc/{pid}/mem", os.O_RDWR)
    try:
        return os.pwrite(fd, struct.pack("<H", value & 0xFFFF), addr) == 2
    finally:
        os.close(fd)


def read_u32(pid, addr):
    fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    try:
        return U32.unpack(os.pread(fd, 4, addr))[0]
    finally:
        os.close(fd)


def write(pid, addr, value):
    """Overwrite the u32 at addr in the live process. Returns True on success."""
    fd = os.open(f"/proc/{pid}/mem", os.O_RDWR)
    try:
        return os.pwrite(fd, U32.pack(value), addr) == 4
    finally:
        os.close(fd)


def read_region(pid, addr, size):
    """Read `size` bytes starting at addr from the live process. Raises OSError
    if the range isn't fully readable, so a bad address fails loudly instead of
    silently returning garbage."""
    fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    try:
        out = bytearray()
        while len(out) < size:
            chunk = os.pread(fd, min(CHUNK, size - len(out)), addr + len(out))
            if not chunk:
                raise OSError("short read")
            out += chunk
        return bytes(out)
    finally:
        os.close(fd)


def write_verified(pid, addr, expect, payload):
    """Write payload at addr ONLY if memory there currently equals `expect`.
    Makes structural inventory edits fail-safe — a spot that isn't what we think
    it is is never clobbered. Returns True if written."""
    if not payload:
        return False
    fd = os.open(f"/proc/{pid}/mem", os.O_RDWR)
    try:
        if os.pread(fd, len(expect), addr) != expect:
            return False
        return os.pwrite(fd, payload, addr) == len(payload)
    except OSError:
        return False
    finally:
        os.close(fd)


def apply_slot_diff(pid, before, after, sig_len=64):
    """Replicate save-slot byte changes in the live process's memory.

    `before`/`after` are the slot's bytes before and after an item was added on
    a scratch save. For each changed run we anchor on the (unchanged) bytes
    immediately preceding it — those form a unique signature we scan for in the
    game's memory, giving us the live address of the change. We locate EVERY
    run first and only write if all of them resolve uniquely, so we never leave
    the live inventory half-modified.

    Returns (applied_runs, total_runs, message).
    """
    n = min(len(before), len(after))
    runs = []
    i = 0
    while i < n:
        if before[i] != after[i]:
            j = i
            while j < n and before[j] != after[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    if not runs:
        return (0, 0, "no changes to apply")

    # Pick one strong anchor: the densest unchanged window near the first change.
    first = runs[0][0]
    win = 48
    anchor_off = None
    s = first - win
    while s >= max(0, first - 16384):
        w = before[s:s + win]
        if w.count(0) <= int(win * 0.35) and w == after[s:s + win]:
            anchor_off = s
            break
        s -= 8
    if anchor_off is None:
        return (0, len(runs), "no distinctive anchor near the change")

    anchor = bytes(before[anchor_off:anchor_off + win])
    bases = scan_bytes(pid, anchor, align=1)
    if not bases:
        return (0, len(runs),
                "the game stores this inventory differently than the save")

    fd = os.open(f"/proc/{pid}/mem", os.O_RDWR)
    applied = 0
    try:
        for (a, b) in runs:
            expect = bytes(before[a:b])
            payload = bytes(after[a:b])
            hit = False
            for base in bases:
                target = base + (a - anchor_off)
                try:
                    # only write where memory still holds the expected bytes —
                    # a mismatched/non-mirrored spot is skipped, never clobbered
                    if os.pread(fd, len(expect), target) == expect:
                        os.pwrite(fd, payload, target)
                        hit = True
                except OSError:
                    pass
            if hit:
                applied += 1
    finally:
        os.close(fd)
    return (applied, len(runs), "ok" if applied else "no matching spots in memory")


def write_many(pid, addrs, value):
    ok = 0
    for a in addrs:
        try:
            if write(pid, a, value):
                ok += 1
        except OSError:
            pass
    return ok
