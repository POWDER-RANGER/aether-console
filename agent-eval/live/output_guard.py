"""Latched output guard for live game trials.

Wraps an output adapter (KeyboardMouseAdapter in the MGS trials). STOP and focus loss both latch:
the adapter is neutralised at once and every later frame is refused, counted, and dropped (never queued),
until `arm()` is called again with a new reason. This prevents stale inputs replaying after STOP/resume.
It does not replace the Governor; it is the same rule enforced at the trial runner boundary.
"""

import time


class LatchedOutput:
    def __init__(self, adapter, focused, clock=time.monotonic):
        self.adapter = adapter
        self.focused = focused
        self.clock = clock
        self.armed = False
        self.reason = "not armed"
        self.refused = 0
        self.events = []

    def arm(self, why):
        self.adapter.neutral()
        # A key released while another window had focus never reached the target (measured: 10/10 in the
        # fixture), so the target may still think it is held. With the target in front, send a key-up for
        # every mapped key before any new input.
        if self._focused():
            backend = getattr(self.adapter, "backend", None)
            mapping = getattr(self.adapter, "mapping", None)
            if backend is not None and mapping is not None:
                for _, vk in mapping.keys:
                    backend.key(vk, False)
        self.armed = True
        self.reason = None
        self.events.append((self.clock(), "arm", why))

    def stop(self, why):
        self.adapter.neutral()
        if self.armed:
            self.events.append((self.clock(), "stop", why))
        self.armed = False
        self.reason = why

    def ok(self):
        if self.armed and not self._focused():
            self.stop("focus_loss")
        return self.armed

    def _focused(self):
        try:
            return bool(self.focused())
        except Exception:
            return False

    def apply(self, frame):
        if not self.ok():
            self.refused += 1
            self.adapter.neutral()
            return False
        self.adapter.apply(frame)
        return True

    def neutral(self):
        self.adapter.neutral()

    @property
    def keys_down(self):
        return getattr(self.adapter, "keys_down", set())
