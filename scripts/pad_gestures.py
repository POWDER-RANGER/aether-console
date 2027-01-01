"""Physical DualSense button holds; no game output or microphone access."""

from dataclasses import dataclass

from aether.control.intent import GamepadFrame

MAX_GAP = 0.35


def short_bluetooth(report):
    """The report a DualSense sends over Bluetooth until some program asks for the full one: 10 bytes, often padded to 78.

    It is read as it is until the console asks for the full report. The short report has no touchpad
    coordinates, so the cursor cannot follow a finger until that request succeeds.
    """
    return len(report) in (10, 78) and report[0] == 0x01


def dualsense_buttons(report):
    if short_bluetooth(report):
        return bool(report[7] & 2), bool(report[7] & 1)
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


def dualsense_touch(report):
    """First finger on the touchpad as (x, y), or None. Same full USB/Bluetooth reports as the frame decoder."""
    if len(report) == 64 and report[0] == 0x01:
        point = report[33:37]
    elif len(report) == 78 and report[0] == 0x31:
        point = report[34:38]
    else:
        return None
    if point[0] & 0x80:  # top bit set: no finger down
        return None
    return point[1] | (point[2] & 0x0F) << 8, point[2] >> 4 | point[3] << 4


def dualsense_gamepad_frame(report):
    """Decode a full USB or Bluetooth DualSense report into Æther's pad vocabulary.

    Bluetooth reports are accepted only after their HID CRC passes. The PS and touchpad
    buttons stay reserved for console gestures so they cannot open a game menu by accident.
    """
    if len(report) == 64 and report[0] == 0x01:
        data = report[1:]
    elif len(report) == 78 and report[0] == 0x31:
        from zlib import crc32

        if crc32(b"\xa1" + report[:-4]) != int.from_bytes(report[-4:], "little"):
            return None
        data = report[2:-4]
    elif short_bluetooth(report):  # sticks, buttons, then triggers; put in the full report's order
        data = report[1:5] + report[8:10] + b"\0" + report[5:8] + b"\0"
    else:
        return None
    if len(data) < 10:
        return None

    def stick(value, invert=False):
        axis = (value - 127.5) / 127.5
        if invert:
            axis = -axis
        deadzone = 0.06
        if abs(axis) <= deadzone:
            return 0.0
        return (1 if axis > 0 else -1) * (abs(axis) - deadzone) / (1 - deadzone)

    left_x, left_y, right_x, right_y, left_trigger, right_trigger = data[:6]
    buttons0, buttons1 = data[7], data[8]
    dpad = {
        0: ("DPAD_UP",),
        1: ("DPAD_UP", "DPAD_RIGHT"),
        2: ("DPAD_RIGHT",),
        3: ("DPAD_DOWN", "DPAD_RIGHT"),
        4: ("DPAD_DOWN",),
        5: ("DPAD_DOWN", "DPAD_LEFT"),
        6: ("DPAD_LEFT",),
        7: ("DPAD_UP", "DPAD_LEFT"),
    }
    names = set(dpad.get(buttons0 & 0x0F, ()))
    names.update(
        name
        for mask, name in (
            (0x10, "WEST"),  # square
            (0x20, "SOUTH"),  # cross
            (0x40, "EAST"),  # circle
            (0x80, "NORTH"),  # triangle
        )
        if buttons0 & mask
    )
    names.update(
        name
        for mask, name in (
            (0x01, "LEFT_SHOULDER"),
            (0x02, "RIGHT_SHOULDER"),
            (0x10, "BACK"),  # Create
            (0x20, "START"),  # Options
            (0x40, "LEFT_THUMB"),
            (0x80, "RIGHT_THUMB"),
        )
        if buttons1 & mask
    )
    return GamepadFrame(
        lx=stick(left_x),
        ly=stick(left_y, invert=True),
        rx=stick(right_x),
        ry=stick(right_y, invert=True),
        lt=max(left_trigger / 255.0, float(bool(buttons1 & 0x04))),
        rt=max(right_trigger / 255.0, float(bool(buttons1 & 0x08))),
        buttons=frozenset(names),
    )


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


class PsDebounce:
    """One PS press is one tap. A bounce, or a second edge before release, is ignored.

    Repeats within 100 ms of an accepted tap are dropped. That covers the 20-30 ms
    bounce pairs in the live log and still lets a deliberate fast press count.
    The button must be released before the next press can count. A hold of 0.8 s
    or longer is not a tap.
    """

    def __init__(self, gap=0.1, tap=0.8):
        self.gap, self.tap = gap, tap
        self.down_at = None
        self.last_tap = None
        self.held = False

    def reset(self):
        self.down_at = None
        self.held = False

    def sample(self, now, pressed):
        if pressed:
            if not self.held:
                self.held = True
                self.down_at = now
            return False
        if not self.held or self.down_at is None:
            self.held = False
            self.down_at = None
            return False
        started, self.down_at, self.held = self.down_at, None, False
        if now - started >= self.tap:
            return False
        if self.last_tap is not None and now - self.last_tap < self.gap:
            return False
        self.last_tap = now
        return True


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
        return tuple(
            x for x in (self.touch.sample(now, touch, action, duration), self.ps.sample(now, ps, "ask", 3)) if x
        )

    def progress(self, now):
        if self.last is None or now - self.last > MAX_GAP:
            return None
        for hold in (self.touch, self.ps):
            if hold.start is not None:
                return hold.action, min(1.0, (now - hold.start) / hold.duration)
        return None
