"""Snapshot-diff scanner for finding game state in a running process (read-only; discovery tool, not used by the bot).

Typical use (see discover_state.py): take a snapshot, cause a known change in the game through the normal input
path, take another, and keep only the addresses whose values changed the way the change predicts. Repeating with
different, opposite changes narrows thousands of candidates to a handful.

A `Scan` holds, per writable region, a boolean candidate mask for each of three value types (int32, int16, float32)
and the previous values, so each refinement only needs one fresh read of the process.
"""

from dataclasses import dataclass, field

import numpy as np
from memtap import ProcessReader

MAX_REGION = 96 * 1024 * 1024  # skip huge regions (surfaces, video buffers); state lives in small data blocks


def _views(buf):
    n4 = len(buf) // 4 * 4
    n2 = len(buf) // 2 * 2
    return {
        "i32": np.frombuffer(buf, dtype="<i4", count=n4 // 4),
        "i16": np.frombuffer(buf, dtype="<i2", count=n2 // 2),
        "f32": np.frombuffer(buf, dtype="<f4", count=n4 // 4),
    }


STEP = {"i32": 4, "i16": 2, "f32": 4}


@dataclass
class Cand:
    base: int
    size: int
    prev: dict
    mask: dict = field(default_factory=dict)


class Scan:
    def __init__(self, proc: ProcessReader, types=("i32", "i16", "f32")):
        self.proc = proc
        self.types = types
        self.cands: list[Cand] = []

    def _read(self, region):
        if region.size > MAX_REGION:
            return None
        return self.proc.read(region.base, region.size)

    def first(self):
        """Take the starting snapshot: every aligned value of every type is a candidate."""
        self.cands = []
        for r in self.proc.regions(writable_only=True):
            buf = self._read(r)
            if buf is None:
                continue
            v = _views(buf)
            c = Cand(r.base, len(buf), {t: v[t].copy() for t in self.types})
            for t in self.types:
                c.mask[t] = np.ones(len(c.prev[t]), dtype=bool)
            self.cands.append(c)
        return self.count()

    def refine(self, predicate, name=""):
        """predicate(prev, cur, type) -> boolean array. Survivors keep their new value as `prev`."""
        kept = []
        for c in self.cands:
            buf = self.proc.read(c.base, c.size)
            if buf is None:
                continue
            v = _views(buf)
            any_left = False
            for t in self.types:
                n = min(len(v[t]), len(c.prev[t]))
                cur, prev = v[t][:n], c.prev[t][:n]
                if t == "f32":
                    ok = np.isfinite(cur) & np.isfinite(prev)
                    with np.errstate(invalid="ignore"):
                        keep = c.mask[t][:n] & ok & predicate(prev, cur, t)
                else:
                    keep = c.mask[t][:n] & predicate(prev, cur, t)
                m = np.zeros(len(c.mask[t]), dtype=bool)
                m[:n] = keep
                c.mask[t] = m
                c.prev[t] = np.concatenate([cur, c.prev[t][n:]]) if n < len(c.prev[t]) else cur.copy()
                any_left = any_left or bool(m.any())
            if any_left:
                kept.append(c)
        self.cands = kept
        return self.count()

    def count(self):
        return {t: int(sum(int(c.mask[t].sum()) for c in self.cands)) for t in self.types}

    def addresses(self, t, limit=200):
        out = []
        for c in self.cands:
            idx = np.nonzero(c.mask[t])[0]
            for i in idx:
                out.append((c.base + int(i) * STEP[t], c.prev[t][i].item()))
                if len(out) >= limit:
                    return out
        return out


def find_bytes(proc: ProcessReader, needle: bytes, limit=200):
    """Every address where `needle` occurs in readable memory (any protection), for stage-name style strings."""
    hits = []
    for r in proc.regions(writable_only=False):
        if r.size > MAX_REGION:
            continue
        buf = proc.read(r.base, r.size)
        if buf is None:
            continue
        start = 0
        while True:
            i = buf.find(needle, start)
            if i < 0:
                break
            hits.append(r.base + i)
            if len(hits) >= limit:
                return hits
            start = i + 1
    return hits
