"""Pure pieces used by dock_runner.py: the hold for each route step, the runner outcome label, and the
frame feed that keeps screen capture off the safety-check path.

Kept free of Windows imports so CI on every platform can test them.
"""

import threading
import time

from hold_control import HoldSpec

CRAWL_MAX_S = 14.0
CRAWL_MIN_S = 1.0  # a cut while entering the pipe is not the exit cut
MOVE_MOTION = 0.004  # whole-frame change that resets the stall clock
CUT_MOTION = 0.25  # whole-frame change that counts as a camera cut


def _pixels(im):
    """Every pixel of a PIL image as bytes, for an exact repeat check; None for anything else (no check)."""
    return im.tobytes() if hasattr(im, "tobytes") and hasattr(im, "size") else None


class FrameFeed:
    """Captures on its own thread and keeps only the newest frame, its label and change times.

    A screen grab of the stock client costs about 0.1 s (MSI, 2026-12-10). Doing it inside every safety
    check stretched each check to ~0.3 s and every route hold 40-60% past its planned time. With the feed,
    a check only reads the latest state, so STOP, focus, alert and the crawl cut are seen within one
    check period plus one capture.
    """

    STILL_HEARTBEAT_S = 0.25  # a still screen is passed on again this often (see tick)

    def __init__(self, grab, classify, motion, clock=time.monotonic, idle_s=0.05):
        self._grab, self._classify, self._motion, self._clock, self._idle = grab, classify, motion, clock, idle_s
        self._last_pixels = None
        self._frame_t = None
        self.repeats_dropped = 0
        self._lock = threading.Lock()
        self._halt = threading.Event()
        self.frame = self.label = self.error = None
        self.seq = 0
        self.last_change = self.started = clock()
        self.last_cut = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self, timeout=2.0):
        self._halt.set()
        if self._thread.is_alive():
            self._thread.join(timeout)

    def tick(self):
        """One capture. Public so tests (and a caller without threads) can drive it directly."""
        try:
            im = self._grab()
        except RuntimeError as e:  # target refused to read pixels (not foreground / occluded)
            with self._lock:
                self.error = str(e)[:200]
            return False
        # The game draws about 30 fps and a grab can return the same picture again. Such a repeat gets no new seq,
        # no classification and no motion sample, so a reader waiting for a newer frame waits for a new game
        # frame; a screen that stays still is still passed on every STILL_HEARTBEAT_S.
        pixels = _pixels(im)
        now = self._clock()
        if (
            pixels is not None
            and pixels == self._last_pixels
            and self._frame_t is not None
            and now - self._frame_t < self.STILL_HEARTBEAT_S
        ):
            self.repeats_dropped += 1
            return True
        self._last_pixels, self._frame_t = pixels, now
        label = self._classify(im)
        with self._lock:
            moved = self._motion(self.frame, im) if self.frame is not None else 0.0
            if moved >= MOVE_MOTION:
                self.last_change = now
            if moved >= CUT_MOTION:
                self.last_cut = now
            self.frame, self.label, self.error = im, label, None
            self.seq += 1
        return True

    def _run(self):
        while not self._halt.is_set():
            if not self.tick():
                self._halt.wait(self._idle)

    def latest(self):
        with self._lock:
            return self.frame, self.label, self.seq

    def wait_newer(self, seq, timeout=1.0):
        """Block until a frame newer than `seq` exists; returns (frame, label, seq) or None on timeout."""
        end = self._clock() + timeout
        while self._clock() < end:
            f, lab, s = self.latest()
            if s > seq:
                return f, lab, s
            time.sleep(0.01)
        return None

    def stalled(self, limit_s):
        return self._clock() - self.last_change > limit_s

    def cut_since(self, t):
        return self.last_cut is not None and self.last_cut > t


def is_crawl(step_name):
    return step_name.startswith("Crawl")


def hold_spec(step_name, action, secs):
    """The pipe crawl holds until the camera cut (capped); every other step holds for its route time."""
    if is_crawl(step_name):
        return HoldSpec(action, CRAWL_MAX_S, CRAWL_MIN_S, reason="crawl until the camera cut")
    return HoldSpec(action, secs, reason=step_name)


def outcome_of(why, index, total):
    """Runner outcome for the run record. Never a clear: only the observer can see a playable Heliport."""
    if why is not None:
        return f"stopped:{why}"
    return "route_end" if index >= total else "incomplete"
