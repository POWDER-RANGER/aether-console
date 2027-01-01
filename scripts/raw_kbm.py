"""Read the player's keyboard and mouse without sending anything to the game.

The console already watches the physical pad this way: poll the device, keep the latest
state, and let the overlay and barge-in read it. Keyboard and mouse use the same shape.
Windows polls GetAsyncKeyState and GetCursorPos. Tests inject those readers.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

from aether.control.intent import GamepadFrame
from aether.control.player import VK_NAMES

VK_EXTRA = {
    "BACKSPACE": 0x08,
    "CAPS": 0x14,
    "GRAVE": 0xC0,
    "MINUS": 0xBD,
    "EQUALS": 0xBB,
    "LBRACKET": 0xDB,
    "RBRACKET": 0xDD,
    "SEMICOLON": 0xBA,
    "QUOTE": 0xDE,
    "COMMA": 0xBC,
    "PERIOD": 0xBE,
    "SLASH": 0xBF,
    "NUMLOCK": 0x90,
    "NUMDIV": 0x6F,
    "NUMMUL": 0x6A,
    "NUMSUB": 0x6D,
    "NUMADD": 0x6B,
    "NUMDOT": 0x6E,
}
# Keys the overlay lights, and that count as deliberate player input.
WATCHED = tuple(dict.fromkeys([*VK_NAMES, *VK_EXTRA]))
MOUSE_BUTTONS = {"LEFT": 0x01, "RIGHT": 0x02, "MIDDLE": 0x04}
MOVE_PX = 4  # a nudge; smaller motion is ignored the way stick drift is
IS_WINDOWS = sys.platform == "win32"


def _vk(name):
    return VK_NAMES.get(name) or VK_EXTRA[name]


@dataclass(frozen=True)
class KbmState:
    keys: frozenset[str] = frozenset()
    mouse: frozenset[str] = frozenset()
    x: int = 0
    y: int = 0
    dx: int = 0
    dy: int = 0
    heard: float | None = None

    @property
    def moved(self):
        return abs(self.dx) + abs(self.dy) >= MOVE_PX

    @property
    def deliberate(self):
        return bool(self.keys or self.mouse or self.moved)

    def frame(self):
        """A pad-shaped reading so the AI can watch keyboard play the same way it watches the pad."""
        ax = {"LX": 0.0, "LY": 0.0}
        buttons = set()
        held = self.keys
        if "A" in held or "LEFT" in held:
            ax["LX"] -= 1.0
        if "D" in held or "RIGHT" in held or "BACKSLASH" in held:
            ax["LX"] += 1.0
        if "W" in held or "UP" in held:
            ax["LY"] += 1.0
        if "S" in held or "DOWN" in held:
            ax["LY"] -= 1.0
        if "SPACE" in held:
            buttons.add("SOUTH")
        if "E" in held:
            buttons.add("WEST")
        if "SHIFT" in held:
            buttons.add("NORTH")
        if "ENTER" in held:
            buttons.add("START")
        if "ESC" in held:
            buttons.add("BACK")
        if "LEFT" in self.mouse:
            buttons.add("SOUTH")
        if "RIGHT" in self.mouse:
            buttons.add("EAST")
        return GamepadFrame(ax["LX"], ax["LY"], 0.0, 0.0, 0.0, 0.0, frozenset(buttons))


class PhysicalKeyboardMouse:
    """Latest keyboard and mouse state. read() never talks to the Governor or the game."""

    def __init__(self, key_state=None, cursor=None, clock=time.monotonic):
        self._clock = clock
        self._last = None
        if key_state is None or cursor is None:
            if not IS_WINDOWS:
                raise RuntimeError("keyboard and mouse polling is Windows-only (inject readers for tests)")
            import ctypes

            user32 = ctypes.windll.user32
            if key_state is None:
                key_state = lambda vk: bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if cursor is None:

                class Point(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

                def cursor():
                    point = Point()
                    user32.GetCursorPos(ctypes.byref(point))
                    return point.x, point.y

        self._down = key_state
        self._cursor = cursor
        self.state = KbmState()

    def read(self):
        keys = frozenset(name for name in WATCHED if self._down(_vk(name)))
        mouse = frozenset(name for name, vk in MOUSE_BUTTONS.items() if self._down(vk))
        x, y = self._cursor()
        last = self._last
        dx = dy = 0
        if last is not None:
            dx, dy = x - last[0], y - last[1]
        self._last = (x, y)
        heard = self._clock() if (keys or mouse or abs(dx) + abs(dy) >= MOVE_PX) else self.state.heard
        self.state = KbmState(keys, mouse, x, y, dx, dy, heard)
        return self.state
