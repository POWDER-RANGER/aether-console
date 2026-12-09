"""Physical DualSense button holds; no game output or microphone access."""
from dataclasses import dataclass

MAX_GAP = 0.35


def dualsense_buttons(report):
    # Standard full reports only; do not infer bits from a short BT report.
    if len(report) == 64 and report[0] == 0x01:
        state = report[10]
    elif len(report) == 78 and report[0] == 0x31:
        # Check the Bluetooth HID CRC before acting on an input report.
        from zlib import crc32
        if crc32(b"\xa1" + report[:-4]) != int.from_bytes(report[-4:], "little"):
            return None
        state = report[11]
    else:
        return None
    return bool(state & 2), bool(state & 1)


@dataclass
class Hold:
    ready: bool = False
    start: float | None = None
    action: str | None = None
    duration: float = 0

    def sample(self, now, pressed, action, duration):
        if not pressed:
            self.ready, self.start, self.action = True, None, None
            return None
        if not self.ready:
            return None
        if self.start is None:
            self.start, self.action, self.duration = now, action, duration
        if now - self.start >= self.duration:
            fired = self.action
            self.ready, self.start, self.action = False, None, None
            return fired
        return None


class PadGestures:
    def __init__(self):
        self.reset()

    def reset(self):
        self.touch, self.ps = Hold(), Hold()
        self.last = None

    def sample(self, now, touch, ps, player_driving, active=True):
        if not active:
            self.reset()
            return ()
        if self.last is not None and (now < self.last or now - self.last > MAX_GAP):
            self.reset()
        self.last = now
        # Reject a chord so it cannot ask and hand off simultaneously.
        if touch and ps:
            self.touch, self.ps = Hold(), Hold()
            return ()
        action, duration = ("hand_back", 5) if player_driving else ("take_control", 3)
        return tuple(x for x in (self.touch.sample(now, touch, action, duration),
                                 self.ps.sample(now, ps, "ask", 3)) if x)

    def progress(self, now):
        if self.last is None or now - self.last > MAX_GAP:
            return None
        for hold in (self.touch, self.ps):
            if hold.start is not None:
                return hold.action, min(1.0, (now - hold.start) / hold.duration)
        return None
