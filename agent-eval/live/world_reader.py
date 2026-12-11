"""Read-only world reader: decodes guards, doors, floor items, inventory and player state from process memory.

`WorldReader(reader, profile).read()` returns a `world_state.WorldState`. It is built on the same `memtap.Reader`
abstraction `telemetry.py` uses (`reader.read(addr, n)` / `reader.unpack(fmt, addr)`), so every test runs against a
SYNTHETIC memory image and the live path is the read-only ProcessReader (PROCESS_QUERY_INFORMATION | PROCESS_VM_READ).
Nothing in here writes to the game, sends input or reads a file other than the profile you ask `load_world_profile`
to open. `read()` never raises: an unreadable or invalid field becomes None, a bad actor is skipped and counted, and
what was read is returned (partial results). The counts of everything skipped are in `WorldReader.report`.

How the actors are found (VERIFIED method, see engineering/WORLD-STATE-DESIGN.md): the game keeps 9 actor lists in a
static array. Each list has a start node and an end node (GV_ACT, 0x20 bytes: prev, next, act, die, free, filename
pointer, runtime, count). The walk follows `next` from the start node until it reaches the end node. Every pointer is
bounds- and alignment-checked, every node address is remembered (cycle and duplicate detection), the walk is capped
per list and in total, a node is re-read once when its `prev` link does not point back at the node we came from (a
torn read), and each actor is identified by the file name its filename pointer names.

Profile shape: see game-packs/mgs1/world-profile.json (schema aether.world-profile.v1). Every field spec carries an
`evidence` label from EVIDENCE_LABELS; `validate_profile` refuses a profile without them.
"""

from __future__ import annotations

import json
import struct
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

_LIVE = str(Path(__file__).resolve().parent)
if _LIVE not in sys.path:
    sys.path.insert(0, _LIVE)

from memtap import Reader  # noqa: E402
from telemetry import STAGE_RE, exe_sha256  # noqa: E402
from world_state import (  # noqa: E402
    ITEM_NAMES,
    WEAPON_NAMES,
    Door,
    Enemy,
    FloorItem,
    Inventory,
    WorldState,
    bearing_deg,
    dist2d,
    sort_by_dist,
)

SCHEMA = "aether.world-profile.v1"
EVIDENCE_LABELS = ("VERIFIED", "PARTIALLY VERIFIED", "UNVERIFIED", "FAILED", "BLOCKED", "NOT IMPLEMENTED")
DEFAULT_PROFILE = Path(__file__).resolve().parents[2] / "game-packs" / "mgs1" / "world-profile.json"
STR_CHUNKS = (64, 32, 16, 8)  # file-name reads fall back to shorter chunks near the end of a mapped page


def _num(v):
    """Profile numbers may be written as ints or as '0x..' strings."""
    if isinstance(v, bool):
        raise ValueError("bool is not a number")
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        return int(v, 0)
    raise ValueError(f"not a number: {v!r}")


# -- profile -------------------------------------------------------------------------------------------------------------
def _iter_specs(profile):
    """Yield (path, spec) for every field spec in the profile (dicts that carry an 'fmt')."""

    def walk(node, path):
        if isinstance(node, dict):
            if "fmt" in node:
                yield path, node
            else:
                for k, v in node.items():
                    yield from walk(v, f"{path}.{k}" if path else k)

    yield from walk(profile.get("globals", {}), "globals")
    if "player_yaw" in profile:
        yield from walk({"player_yaw": profile["player_yaw"]}, "")
    yield from walk(profile.get("actors", {}).get("layouts", {}), "layouts")


def validate_profile(profile) -> list[str]:
    """Problems that make a profile unusable (empty list = fine): wrong schema, a field without an evidence label or
    with an unparsable address/format, an actor kind that names a missing layout."""
    out = []
    if profile.get("schema") != SCHEMA:
        out.append(f"unknown schema {profile.get('schema')!r}")
    for path, spec in _iter_specs(profile):
        if spec.get("evidence") not in EVIDENCE_LABELS:
            out.append(f"{path}: missing or invalid evidence label {spec.get('evidence')!r}")
        try:
            struct.calcsize("<" + spec["fmt"])
            for k in ("addr", "off", "offset"):
                if k in spec:
                    _num(spec[k])
        except (struct.error, ValueError, TypeError) as e:
            out.append(f"{path}: bad spec ({e})")
    for lname, lay in profile.get("actors", {}).get("layouts", {}).items():
        if not isinstance(lay, dict):
            continue
        for fname, spec in lay.items():
            if isinstance(spec, dict) and "via" in spec and spec["via"] not in lay:
                out.append(f"layouts.{lname}.{fname}: via {spec['via']!r} names a missing field")
    actors = profile.get("actors", {})
    layouts = actors.get("layouts", {})
    for k in actors.get("kinds", []):
        if k.get("layout") not in layouts:
            out.append(f"kind {k.get('match')!r} names missing layout {k.get('layout')!r}")
        if k.get("evidence") not in EVIDENCE_LABELS:
            out.append(f"kind {k.get('match')!r}: missing or invalid evidence label")
    lists = actors.get("lists", {})
    if lists and lists.get("evidence") not in EVIDENCE_LABELS:
        out.append("actors.lists: missing or invalid evidence label")
    return out


def load_world_profile(path=DEFAULT_PROFILE, exe_path=None, *, exe_hash=None):
    """Load and validate a world profile; refuse it unless it was made for this exact executable (as telemetry does)."""
    p = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = validate_profile(p)
    if problems:
        raise ValueError("invalid world profile: " + "; ".join(problems))
    got = exe_hash or (exe_sha256(exe_path) if exe_path else None)
    if got is None:
        raise ValueError("give exe_path or exe_hash: a profile is only valid for the executable it was made for")
    if got.lower() != str(p.get("exe_sha256", "")).lower():
        raise ValueError("world profile is for a different executable; refusing to read memory with it")
    return p


def field_evidence(profile) -> dict:
    """{field path: evidence label} for every field, for the probe and for promoting labels after a live run."""
    return {path: spec["evidence"] for path, spec in _iter_specs(profile) if "evidence" in spec}


# -- read-only wrapper ---------------------------------------------------------------------------------------------------
class ReadOnlyReader(Reader):
    """Exposes only read()/unpack()/u8() of an inner reader. There is no write method to call by mistake."""

    def __init__(self, inner):
        self._inner = inner

    def read(self, addr, n):
        try:
            return self._inner.read(addr, n)
        except Exception:  # a reader that raises is treated as an unreadable range
            return None


# -- report --------------------------------------------------------------------------------------------------------------
@dataclass
class ReadReport:
    """What the last read() did, so a live run can see how healthy the walk is."""

    ok: bool = False
    lists: int = 0
    nodes: int = 0
    cycles: int = 0
    bad_pointers: int = 0
    bad_names: int = 0
    cap_hits: int = 0
    duplicates: int = 0
    link_mismatch: int = 0
    torn: int = 0
    reads: int = 0
    ms: float = 0.0
    field_failures: Counter = field(default_factory=Counter)
    by_file: Counter = field(default_factory=Counter)
    notes: list = field(default_factory=list)


class WorldReader:
    def __init__(self, reader: Reader, profile: dict, clock=time.monotonic):
        problems = validate_profile(profile)
        if problems:
            raise ValueError("invalid world profile: " + "; ".join(problems))
        self.reader = reader
        self.profile = profile
        self.clock = clock
        self.g = profile["globals"]
        a = profile["actors"]
        L = a["lists"]
        self.lists_addr = _num(L["addr"])
        self.list_count = int(L["count"])
        self.stride = _num(L["stride"])
        self.end_off = _num(L["end_offset"])
        self.prev_off = _num(L.get("prev_offset", 0))
        self.next_off = _num(L.get("next_offset", 4))
        self.name_off = _num(L["filename_offset"])
        self.node_size = _num(L.get("node_size", 0x20))
        self.align = int(L.get("align", 4))
        self.check_prev = bool(L.get("check_prev", True))
        self.max_per_list = int(L.get("max_per_list", 512))
        self.max_total = int(L.get("max_total", 1024))
        lo, hi = profile.get("ptr_range", [0x10000, 0x7FFF0000])
        self.ptr_lo, self.ptr_hi = _num(lo), _num(hi)
        self.kinds = [k for k in a.get("kinds", []) if k.get("enabled", True)]
        self.layouts = a.get("layouts", {})
        self.yaw_spec = profile.get("player_yaw")
        self.mag_weapon_id = int(profile.get("mag_weapon_id", 0))
        self.door_levels = {
            str(k).lower(): int(v) for k, v in profile.get("door_card_levels", {}).get("levels", {}).items()
        }
        self._names = {}  # filename pointer -> str (the strings are static; bounded)
        self.report = ReadReport()
        self.last = None

    # -- low level (never raise) --
    def _read(self, addr, n):
        self.report.reads += 1
        try:
            b = self.reader.read(addr, n)
        except Exception:
            return None
        return b if b is not None and len(b) == n else None

    def _unpack(self, fmt, addr):
        n = struct.calcsize("<" + fmt)
        b = self._read(addr, n)
        if b is None:
            return None
        try:
            return struct.unpack("<" + fmt, b)
        except struct.error:
            return None

    def _ptr_ok(self, p, aligned=True):
        return isinstance(p, int) and self.ptr_lo <= p < self.ptr_hi and (not aligned or p % self.align == 0)

    @staticmethod
    def _in_range(v, rng):
        return rng is None or (rng[0] <= v <= rng[1])

    def _spec_value(self, name, spec, addr, stable=False):
        """Decode one field spec at `addr`. Returns a scalar (single value), a tuple (several) or None. Strings (fmt
        'Ns') are decoded as ASCII. A value outside the spec's range makes the whole field None and is counted."""
        got = self._unpack(spec["fmt"], addr)
        if got is not None and stable:  # torn-read guard: two equal reads, else trust a third
            again = self._unpack(spec["fmt"], addr)
            if again != got:
                self.report.torn += 1
                got = self._unpack(spec["fmt"], addr)
        if got is None:
            self.report.field_failures[name] += 1
            return None
        rng = spec.get("range")
        vals = []
        for v in got:
            if isinstance(v, bytes):
                v = v.split(b"\0", 1)[0].decode("ascii", "replace")
            elif not self._in_range(v, rng):
                self.report.field_failures[name] += 1
                return None
            vals.append(v)
        return vals[0] if len(vals) == 1 else tuple(vals)

    def _array(self, name, spec):
        """Array global (fmt like '10h'): list with None for out-of-range elements, or None when unreadable."""
        got = self._unpack(spec["fmt"], _num(spec["addr"]))
        if got is None:
            self.report.field_failures[name] += 1
            return None
        rng = spec.get("range")
        out = []
        for v in got:
            if self._in_range(v, rng):
                out.append(v)
            else:
                out.append(None)
                self.report.field_failures[name] += 1
        return out

    def _g(self, name, stable=False):
        spec = self.g.get(name)
        if spec is None:
            return None
        return self._spec_value(name, spec, _num(spec["addr"]), stable)

    # -- file names --
    def _cstr(self, ptr):
        for n in STR_CHUNKS:
            b = self._read(ptr, n)
            if b is not None:
                return b.split(b"\0", 1)[0]
        return None

    def _name(self, ptr):
        """Source file name a filename pointer points at, or None if it does not look like a file name."""
        if ptr in self._names:
            return self._names[ptr]
        raw = self._cstr(ptr)
        if raw is None or not (2 <= len(raw) <= 63) or any(c < 0x20 or c > 0x7E for c in raw):
            return None  # not cached: a torn pointer may be fine on the next read
        name = raw.decode("ascii")
        if len(self._names) < 4096:
            self._names[ptr] = name
        return name

    @staticmethod
    def _basename(name):
        return name.replace("\\", "/").rsplit("/", 1)[-1].lower()

    def _classify(self, name):
        base = self._basename(name)
        for k in self.kinds:
            m = k["match"].lower()
            mode = k.get("mode", "basename")
            if (mode == "basename" and base == m) or (mode == "prefix" and base.startswith(m)):
                return k
            if mode == "contains" and m in base:
                return k
        return None

    # -- actor list walk --
    def _read_node(self, addr):
        b = self._read(addr, self.node_size)
        if b is None:
            return None
        return struct.unpack_from("<8I", b, 0) if self.node_size >= 32 else None

    def walk_actors(self):
        """Walk the actor lists. Returns [(address, name_or_None)] in list order. Never raises."""
        rep = self.report
        found, seen = [], set()
        total = 0
        for li in range(self.list_count):
            base = self.lists_addr + li * self.stride
            end_addr = base + self.end_off
            rep.lists += 1
            head = self._unpack("I", base + self.next_off)
            if head is None:
                rep.bad_pointers += 1
                continue
            cur, prev, count, this_list = head[0], base, 0, set()
            while cur != end_addr:
                if count >= self.max_per_list or total >= self.max_total:
                    rep.cap_hits += 1
                    rep.notes.append(f"list {li}: node cap reached")
                    break
                if not self._ptr_ok(cur):
                    rep.bad_pointers += 1
                    break
                if cur in seen:
                    # a revisit inside this walk is a cycle; an address already taken by an earlier list is a duplicate
                    if cur in this_list:
                        rep.cycles += 1
                        rep.notes.append(f"list {li}: cycle at {cur:#x}")
                    else:
                        rep.duplicates += 1
                    break
                node = self._read_node(cur)
                if node is not None and self.check_prev and node[self.prev_off // 4] != prev:
                    rep.link_mismatch += 1
                    again = self._read_node(cur)  # a torn read: look once more
                    if again is not None:
                        if again[self.prev_off // 4] == prev:
                            rep.torn += 1
                        node = again
                if node is None:
                    rep.bad_pointers += 1
                    break
                seen.add(cur)
                this_list.add(cur)
                count += 1
                total += 1
                rep.nodes += 1
                fptr = node[self.name_off // 4]
                name = self._name(fptr) if self._ptr_ok(fptr, aligned=False) else None
                if name is None:
                    rep.bad_names += 1
                else:
                    rep.by_file[self._basename(name)] += 1
                found.append((cur, name))
                prev, cur = cur, node[self.next_off // 4]
        return found

    # -- per-kind decoders --
    def _layout_vals(self, layout, actor, names):
        """Decode the named fields of a layout at an actor. Returns {name: value-or-None}."""
        lay = self.layouts[layout]
        out = {}
        for n in names:
            spec = lay.get(n)
            if spec is None:
                out[n] = None
                continue
            if "via" in spec:
                ptr = out.get(spec["via"])
                if ptr is None:
                    ptr = self._spec_value(
                        f"{layout}.{spec['via']}", lay[spec["via"]], actor + _num(lay[spec["via"]]["off"])
                    )
                    out[spec["via"]] = ptr
                out[n] = (
                    self._spec_value(f"{layout}.{n}", spec, ptr + _num(spec["off"]))
                    if isinstance(ptr, int) and self._ptr_ok(ptr)
                    else None
                )
                continue
            out[n] = self._spec_value(f"{layout}.{n}", spec, actor + _num(spec["off"]), stable=(n == "pos"))
        return out

    def _enemy(self, actor, name, kind, player):
        lay = self.layouts[kind["layout"]]
        v = self._layout_vals(kind["layout"], actor, list(lay))
        pos = v.get("pos")
        if pos is None:
            return None  # an actor with no readable position is no use to a skill
        yaw = v.get("yaw")
        yaw = None if yaw is None else yaw % 4096
        dist = dist2d(player, pos) if player else None
        brg = bearing_deg(player, pos) if player else None
        return Enemy(
            id=actor,
            x=pos[0],
            y=pos[1],
            z=pos[2],
            yaw=yaw,
            alert=v.get("alert"),
            life=v.get("life"),
            dist=None if dist is None else round(dist, 1),
            bearing=None if brg is None else round(brg, 1),
            kind=kind["kind"],
            source=self._basename(name),
            sn_dis=v.get("sn_dis"),
            sn_dir=v.get("sn_dir"),
            act_status=v.get("act_status"),
            vision_len=v.get("vision_len"),
        )

    def _door(self, actor, name, kind, player, stage):
        v = self._layout_vals(kind["layout"], actor, list(self.layouts[kind["layout"]]))
        pos = v.get("pos")
        if pos is None:
            return None
        h = v.get("proc_hash")
        level = self.door_levels.get(f"{stage}:{h:#x}".lower()) if stage and h is not None else None
        dist = dist2d(player, pos) if player else None
        return Door(
            id=actor,
            x=pos[0],
            y=pos[1],
            z=pos[2],
            state=v.get("state"),
            area_mask=v.get("area_mask"),
            g_param=v.get("g_param"),
            proc_hash=h,
            card_level=level,
            dist=None if dist is None else round(dist, 1),
            source=self._basename(name),
        )

    def _item(self, actor, name, kind, player):
        v = self._layout_vals(kind["layout"], actor, list(self.layouts[kind["layout"]]))
        pos = v.get("pos")
        if pos is None:
            return None
        typ, iid = v.get("type"), v.get("item_id")
        table = ITEM_NAMES if typ == 0 else WEAPON_NAMES
        label = table[iid] if typ in (0, 1, 2) and iid is not None and 0 <= iid < len(table) else ""
        dist = dist2d(player, pos) if player else None
        return FloorItem(
            id=actor,
            x=pos[0],
            y=pos[1],
            z=pos[2],
            state=v.get("state"),
            type=typ,
            item_id=iid,
            num=v.get("num"),
            name=label,
            dist=None if dist is None else round(dist, 1),
            source=self._basename(name),
        )

    # -- player / inventory --
    def _player_yaw(self, pos):
        spec = self.yaw_spec
        if not spec:
            return None
        ptr = self._g(spec["ptr"])
        if not isinstance(ptr, int) or not self._ptr_ok(ptr):
            return None
        if not isinstance(pos, tuple):  # without a position there is no way to tell a stale pointer: give no yaw
            self.report.field_failures["player_yaw.no_position_check"] += 1
            return None
        # the control block starts with the player position; a stale pointer fails this check
        at = self._unpack("3h", ptr + _num(spec.get("pos_offset", 0)))
        tol = int(spec.get("pos_tolerance", 1200))
        if at is None or any(abs(a - b) > tol for a, b in zip(at, pos, strict=True)):
            self.report.field_failures["player_yaw.stale_pointer"] += 1
            return None
        yaw = self._spec_value("player_yaw", spec, ptr + _num(spec["offset"]))
        return None if yaw is None else yaw % 4096

    def _inventory(self):
        wid = self._g("weapon")
        iid = self._g("item")
        ammo = self._array("ammo", self.g["ammo"]) if "ammo" in self.g else None
        ammo_max = self._array("ammo_max", self.g["ammo_max"]) if "ammo_max" in self.g else None
        counts = self._array("items", self.g["items"]) if "items" in self.g else None
        stance, status = self._g("stance"), self._g("status")
        weapon = WEAPON_NAMES[wid] if isinstance(wid, int) and 0 <= wid < len(WEAPON_NAMES) else None
        item = ITEM_NAMES[iid] if isinstance(iid, int) and 0 <= iid < len(ITEM_NAMES) else None
        ammo_all = {WEAPON_NAMES[i]: v for i, v in enumerate(ammo or []) if v is not None and v >= 0}
        items = {ITEM_NAMES[i]: v for i, v in enumerate(counts or []) if v is not None and v >= 1}
        zero = tuple(ITEM_NAMES[i] for i, v in enumerate(counts or []) if v == 0)
        card = None
        if counts is not None and counts[ITEM_NAMES.index("Card")] is not None:
            card = max(0, counts[ITEM_NAMES.index("Card")])
        mag = cap = None
        if wid == self.mag_weapon_id:  # the only weapon whose magazine address was seen live
            mag, cap = self._g("magazine"), self._g("mag_capacity")
        return Inventory(
            weapon=weapon,
            ammo=ammo_all.get(weapon) if weapon else None,
            magazine=mag,
            mag_capacity=cap,
            item=item,
            items=items,
            card_level=card,
            stance=stance,
            status=status,
            weapon_id=wid if isinstance(wid, int) and wid >= 0 else None,
            item_id=iid if isinstance(iid, int) and iid >= 0 else None,
            ammo_all=ammo_all,
            ammo_max=(ammo_max[wid] if ammo_max and isinstance(wid, int) and 0 <= wid < len(ammo_max) else None),
            items_zero=zero,
        )

    # -- main --
    def read(self) -> WorldState:
        """One world snapshot. Never raises; unreadable pieces are None/empty and counted in `self.report`."""
        t0 = time.perf_counter()  # the only direct clock read: it times the read itself (report.ms)
        self.report = ReadReport()
        try:
            t = float(self.clock())
        except Exception as e:  # an injected clock that raises must not take the agent loop down either
            self.report.notes.append(f"clock failed: {type(e).__name__}: {e}")
            t = 0.0
        try:
            ws = self._snapshot(t)
        except Exception as e:  # last-resort: a bug here must not take the agent loop down
            self.report.notes.append(f"unexpected {type(e).__name__}: {e}")
            ws = WorldState(t=t)
        self.report.ms = (time.perf_counter() - t0) * 1000.0
        self.last = ws
        return ws

    def _snapshot(self, t) -> WorldState:
        stage = self._g("stage")
        if isinstance(stage, str) and not STAGE_RE.match(stage):
            self.report.field_failures["stage"] += 1
            stage = None
        pos = self._g("pos", stable=True)
        life, max_life = self._g("life"), self._g("max_life")
        alert, o2 = self._g("alert"), self._g("o2")
        yaw = self._player_yaw(pos)
        inv = self._inventory()
        self.report.ok = any(v is not None for v in (stage, pos, life, alert))
        enemies, doors, items = [], [], []
        if self.report.ok:
            for actor, name in self.walk_actors():
                if name is None:
                    continue
                try:
                    k = self._classify(name)
                    if k is None:
                        continue
                    if k["kind"] == "door":
                        d = self._door(actor, name, k, pos, stage)
                        if d:
                            doors.append(d)
                    elif k["kind"] == "item":
                        i = self._item(actor, name, k, pos)
                        if i:
                            items.append(i)
                    else:
                        e = self._enemy(actor, name, k, pos)
                        if e:
                            enemies.append(e)
                except Exception as e:  # one bad actor must not discard the player, inventory and other actors
                    self.report.field_failures["actor_decode_error"] += 1
                    self.report.notes.append(f"actor {actor:#x}: {type(e).__name__}: {e}")
        return WorldState(
            t=t,
            stage=stage,
            player_xyz=pos if isinstance(pos, tuple) else None,
            player_yaw=yaw,
            life=life,
            max_life=max_life,
            alert=alert,
            o2=o2,
            inventory=inv,
            enemies=sort_by_dist(enemies),
            doors=sort_by_dist(doors),
            items=sort_by_dist(items),
        )


# -- live open (read-only handle only) -----------------------------------------------------------------------------------
def open_for_pid(pid, profile_path=DEFAULT_PROFILE):
    """Open a WorldReader on process `pid` with a read-only handle. Refuses a different executable build. Returns
    (WorldReader, closer); raises ValueError/OSError with the reason. Never writes to the game."""
    import psutil
    from memtap import ProcessReader

    try:
        exe = psutil.Process(pid).exe()
    except psutil.Error as e:  # NoSuchProcess / AccessDenied are not OSError; callers expect ValueError/OSError
        raise OSError(f"cannot inspect process {pid}: {type(e).__name__}: {e}") from e
    profile = load_world_profile(profile_path, exe_path=exe)
    proc = ProcessReader(pid)
    return WorldReader(ReadOnlyReader(proc), profile), proc.close


def open_for_window(hwnd, profile_path=DEFAULT_PROFILE):
    """Same as open_for_pid, for the process that owns window `hwnd` (as telemetry.open_for_window does)."""
    import ctypes

    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    return open_for_pid(pid.value, profile_path)
