"""Game-state telemetry from process memory, read-only, pinned to one exact executable.

A profile (JSON) names, for one executable hash, where each field lives and how to decode it. `Telemetry.read()`
returns a `GameState` or None: None when a field is unreadable or fails validation, so the agent falls back to the
screen instead of acting on a bad number. Nothing here writes to the game or sends input; the Governor remains the
only controller-output authority.

Profile shape (aether.telemetry-profile.v1):
  {"schema": ..., "exe_sha256": "...", "image_base": 4194304, "evidence": "<label and how it was found>",
   "fields": {"alert": {"addr": 123, "fmt": "B", "base": "abs"}, "pos_x": {"addr": 456, "fmt": "i", "base": "abs"},
              "stage": {"addr": 789, "fmt": "4s", "base": "abs"}, ...},
   "ranges": {"alert": [0, 3], "life": [0, 4096]}}
`base` is "abs" (addr is a virtual address) or "image" (addr is added to image_base).
"""

import hashlib
import json
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from memtap import Reader

STAGE_RE = re.compile(r"^[a-z]\d\d[a-z]r?$")  # the game's stage names look like a letter, two digits, a letter
SCHEMA = "aether.telemetry-profile.v1"
ALERT_NAMES = {0: "clear", 1: "jamming", 2: "evasion", 3: "alert"}


@dataclass(frozen=True)
class GameState:
    t: float
    stage: str | None = None
    x: int | None = None
    y: int | None = None
    z: int | None = None
    life: int | None = None
    max_life: int | None = None
    alert: int | None = None
    raw: dict = field(default_factory=dict, compare=False)

    @property
    def alert_name(self):
        return ALERT_NAMES.get(self.alert, "unknown")

    @property
    def hunted(self):
        return self.alert in (2, 3)

    def pos(self):
        return None if self.x is None or self.z is None else (self.x, self.z)


def exe_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_profile(path, exe_path=None, *, exe_hash=None):
    """Load a profile and refuse it unless it was made for this exact executable."""
    p = json.loads(Path(path).read_text(encoding="utf-8"))
    if p.get("schema") != SCHEMA:
        raise ValueError(f"unknown telemetry profile schema {p.get('schema')!r}")
    got = exe_hash or (exe_sha256(exe_path) if exe_path else None)
    if got is None:
        raise ValueError("give exe_path or exe_hash: a profile is only valid for the executable it was made for")
    if got.lower() != str(p.get("exe_sha256", "")).lower():
        raise ValueError("telemetry profile is for a different executable; refusing to read memory with it")
    return p


class Telemetry:
    def __init__(self, reader: Reader, profile: dict, clock=time.monotonic):
        self.reader = reader
        self.profile = profile
        self.clock = clock
        self.base = int(profile.get("image_base", 0))
        self.fields = profile["fields"]
        self.ranges = profile.get("ranges", {})
        self.bad = {}  # field -> count of failed reads/validations, for the run record

    def _addr(self, spec):
        return int(spec["addr"]) + (self.base if spec.get("base") == "image" else 0)

    def _field(self, name):
        spec = self.fields.get(name)
        if spec is None:
            return None
        got = self.reader.unpack(spec["fmt"], self._addr(spec))
        if got is None:
            self.bad[name] = self.bad.get(name, 0) + 1
            return None
        v = got[0]
        if isinstance(v, bytes):
            v = v.split(b"\0", 1)[0].decode("ascii", "replace")
            if name == "stage" and not STAGE_RE.match(v):
                self.bad[name] = self.bad.get(name, 0) + 1
                return None
        rng = self.ranges.get(name)
        if rng is not None and not (rng[0] <= v <= rng[1]):
            self.bad[name] = self.bad.get(name, 0) + 1
            return None
        return v

    def read(self):
        vals = {n: self._field(n) for n in self.fields}
        if all(v is None for v in vals.values()):
            return None
        return GameState(
            self.clock(),
            stage=vals.get("stage"),
            x=vals.get("pos_x"),
            y=vals.get("pos_y"),
            z=vals.get("pos_z"),
            life=vals.get("life"),
            max_life=vals.get("max_life"),
            alert=vals.get("alert"),
            raw=vals,
        )


def pack_synthetic(profile, **values):
    """SYNTHETIC helper for tests: build {address: bytes} blocks for a profile and the given field values."""
    base = int(profile.get("image_base", 0))
    blocks = {}
    for name, v in values.items():
        spec = profile["fields"][name]
        addr = int(spec["addr"]) + (base if spec.get("base") == "image" else 0)
        raw = (
            v.encode("ascii").ljust(struct.calcsize("<" + spec["fmt"]), b"\0")
            if isinstance(v, str)
            else struct.pack("<" + spec["fmt"], v)
        )
        blocks[addr] = raw
    return blocks


DEFAULT_PROFILE = Path(__file__).resolve().parents[2] / "game-packs" / "mgs1" / "telemetry-profile.json"


def open_for_window(hwnd, profile_path=DEFAULT_PROFILE):
    """Open read-only telemetry for the process that owns `hwnd`. Returns (Telemetry, closer) or raises
    ValueError/OSError with the reason (wrong executable build, no access, ...). Never writes to the game."""
    import ctypes

    import psutil
    from memtap import ProcessReader

    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    exe = psutil.Process(pid.value).exe()
    profile = load_profile(profile_path, exe_path=exe)
    proc = ProcessReader(pid.value)
    return Telemetry(proc, profile), proc.close
