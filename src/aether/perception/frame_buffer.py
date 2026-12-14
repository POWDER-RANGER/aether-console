# DRAFT 2026-10-28 (bulk scaffold): NOT IMPLEMENTED-VERIFIED. Untested; refine + add tests before use. See docs/drafts/BULK-SCAFFOLD-2026-10-28.md
"""Timestamped ring buffer of full captured frames (retain full frame, §6).

Repeated pictures (2026-12-13). The 2000 PC stealth title draws about 30 frames per second, so a capture at 60-120 Hz
returns the same picture two to four times in a row. With ``dedupe=True`` a capture identical to the newest frame is
not given a new sequence number, so ``wait_newer`` wakes, and perception and the reflex run, once per new game frame;
the Governor's 120 Hz output tick is separate and unchanged. On a screen that really is still (a menu, a pause) the
same picture is passed on again every ``still_heartbeat_s`` with ``repeat=True``, so a reader is never starved and a
stall detector still sees "nothing changed while moving".
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Frame:
    seq: int
    t_mono: float
    image: np.ndarray  # HxWx3 uint8 RGB, full resolution
    source: str = "dxcam"
    repeat: bool = False  # the same picture as the frame before it, passed on because the screen stayed still
    repeats_dropped: int = 0  # identical captures dropped between the previous frame and this one


def same_picture(a, b) -> bool:
    """True when two captures hold exactly the same pixels (numpy arrays or PIL images). A one-pixel change counts
    as a new picture. About 0.3 ms for 800x600 on the cloud test host, against 2 ms for a hash of the pixels."""
    if a is None or b is None:
        return False
    if isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        return a.shape == b.shape and np.array_equal(a, b)
    if hasattr(a, "tobytes") and hasattr(b, "tobytes") and getattr(a, "size", None) == getattr(b, "size", None):
        return a.tobytes() == b.tobytes()
    return False


class FrameBuffer:
    def __init__(self, capacity: int = 120, dedupe: bool = False, still_heartbeat_s: float = 0.25):
        if still_heartbeat_s <= 0:
            raise ValueError("still_heartbeat_s must be positive")
        self._d: deque[Frame] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._seq = 0
        self.dedupe, self.still_heartbeat_s = dedupe, still_heartbeat_s
        self._last_pixels: np.ndarray | None = None  # a private copy: a capture library may reuse its buffer
        self._dropped = 0
        self.stats = {"pushed": 0, "new": 0, "dropped_repeats": 0, "still_heartbeats": 0}

    def push(self, t_mono: float, image: np.ndarray, source: str = "dxcam") -> Frame:
        """Store a capture. With ``dedupe`` an identical capture returns the newest frame unchanged (no new seq)
        unless the screen has been still for ``still_heartbeat_s``."""
        with self._cv:
            self.stats["pushed"] += 1
            repeat = self.dedupe and bool(self._d) and same_picture(image, self._last_pixels)
            if repeat and t_mono - self._d[-1].t_mono < self.still_heartbeat_s:
                self._dropped += 1
                self.stats["dropped_repeats"] += 1
                return self._d[-1]
            self._seq += 1
            f = Frame(self._seq, t_mono, image, source, repeat, self._dropped)
            self.stats["still_heartbeats" if repeat else "new"] += 1
            self._dropped = 0
            if self.dedupe:
                self._last_pixels = np.array(image, copy=True)
            self._d.append(f)
            self._cv.notify_all()
            return f

    def latest(self) -> Frame | None:
        with self._lock:
            return self._d[-1] if self._d else None

    def wait_newer(self, seq: int, timeout: float) -> Frame | None:
        with self._cv:
            self._cv.wait_for(lambda: self._d and self._d[-1].seq > seq, timeout=timeout)
            return self._d[-1] if self._d and self._d[-1].seq > seq else None

    def window(self, seconds: float) -> list[Frame]:
        with self._lock:
            if not self._d:
                return []
            t_end = self._d[-1].t_mono
            return [f for f in self._d if f.t_mono >= t_end - seconds]
