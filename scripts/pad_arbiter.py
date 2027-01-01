"""One virtual pad for the session, and one arbiter deciding whose frame it carries.

The console used to plug the AI's virtual pad in when the AI started and unplug it when the AI stopped.
Between two drivers that invites the classic handover faults: a button the AI was holding stays down after
the human takes over, the human's first input and the AI's last arrive together, or the pad vanishes from
the PC mid-session and the game re-enumerates its controllers. The arbiter owns the single pad instead:

- The pad is plugged once for the session and stays (Console._unplug_ai_pad is the only removal, when the
  game goes away or the console closes).
- The Governor writes its frames here, never to the pad directly. While the AI is granted and the human is
  quiet, AI frames pass through. The instant the human's physical pad shows deliberate input -- the same
  thresholds barge-in uses -- the human latches priority: no gesture, no wait.
- Every change of state (grant, take-back, latch on or off, pause, minimize, disconnect, close) puts
  exactly one all-neutral report on the pad before the new state takes over, so nothing sticks and nothing
  doubles. Consecutive neutrals are one report, however many transitions ask for them.
- The corner-hold grant/take-back gestures are untouched: they still run the console's start/stop, which
  call grant()/revoke() here.

One limit stands: the human's physical pad is also visible to the game directly, so while the human drives
the merged stream the game can see the same input twice -- once from the physical pad, once from the
virtual one. Hiding the physical pad from the game is a driver-level decision for the console's owner, not
something this module does.
"""

from __future__ import annotations

import time

from aether.control.intent import GamepadFrame
from aether.control.player import is_neutral

NEUTRAL = GamepadFrame.neutral()
STICK_EPS, TRIG_EPS = 0.35, 0.3  # deliberate input, the thresholds ranger_console.barge_in already uses
RELEASE_S = 0.4  # the human's pad quiet this long before the latch lets go


class PadArbiter:
    """Merge the human's physical-pad state and the AI's frames into one report stream."""

    def __init__(self, release_s=RELEASE_S, clock=time.monotonic):
        self._send = None
        self._clock = clock
        self.release_s = release_s
        self.granted = False
        self.latched = False
        self.closed = False
        self.last_error = None
        self._human = None
        self._human_active_at = None
        self._sent = None  # the last frame actually put on the pad

    def bind(self, send):
        """send(frame) is the one way out: the wrapped output adapter's apply."""
        self._send = send

    # -- the stream out -----------------------------------------------------

    def _emit(self, frame):
        if self._send is None or self.closed:
            return
        self._send(frame)
        self._sent = frame

    def _emit_neutral(self):
        if self._sent is not None and is_neutral(self._sent, 0.0, 0.0):
            return  # the pad is already neutral: one report is the whole guarantee
        self._emit(NEUTRAL)

    # -- state changes: each one is a transition, each transition one neutral --

    def grant(self):
        if self.closed or self.granted:
            return
        self.granted = True
        self._emit_neutral()

    def revoke(self, reason=""):
        if not self.granted and not self.latched:
            return
        self.granted = False
        self.latched = False
        self._emit_neutral()

    def transition(self, reason=""):
        """A pause, a minimize, a focus change: whatever follows, the pad goes neutral first."""
        self._emit_neutral()

    def close(self):
        if self.closed:
            return
        self._emit_neutral()
        self.closed = True

    # -- the two drivers ------------------------------------------------------

    def offer_human(self, frame, now=None):
        """The physical pad's latest state (None: disconnected), offered every console poll.

        The latch only exists while the AI is granted -- that is the contest it settles. Ungranted, the
        human's pad is the game's input already and the virtual pad stays silent."""
        now = self._clock() if now is None else now
        self._human = frame
        if not self.granted:
            return
        if frame is None:
            if self.latched:
                self.latched = False
                self._emit_neutral()
            return
        if not is_neutral(frame, STICK_EPS, TRIG_EPS):
            self._human_active_at = now
            if not self.latched:
                self.latched = True
                self._emit_neutral()  # the handover itself: neutral before the human's frames
            if frame != self._sent:
                try:
                    self._emit(frame)
                except Exception as err:  # a pad write fault must not kill the console's poll loop
                    self.last_error = err
        elif (
            self.latched
            and self._human_active_at is not None
            and now - self._human_active_at >= self.release_s
        ):
            self.latched = False
            self._emit_neutral()

    def apply_ai(self, frame):
        """The Governor's frame, through the latch: while the human is active, their frame goes instead."""
        if self.closed:
            return
        if self.latched and self._human is not None:
            self._emit(self._human)
        elif self.granted:
            self._emit(frame)
        else:
            self._emit_neutral()


class ArbiterOutput:
    """The Governor's output adapter, routed through a PadArbiter.

    Everything the console reaches for on the old adapter -- plugged, the adapter swap in plug_ai_pad,
    unplug -- delegates to the wrapped output, so the Governor and the console keep their existing shape.
    """

    def __init__(self, inner, arbiter):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_arbiter", arbiter)
        arbiter.bind(inner.apply)

    def apply(self, frame):
        self._arbiter.apply_ai(frame)

    def neutral(self):
        self._arbiter.transition("neutral")

    def close(self):
        try:
            self._arbiter.close()
        finally:
            self._inner.close()

    def __getattr__(self, name):
        if name in ("_inner", "_arbiter"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        if name == "adapter":
            self._inner.adapter = value
        else:
            object.__setattr__(self, name, value)
