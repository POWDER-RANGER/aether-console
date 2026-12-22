"""Tells a running game whose controller to read: the AI's or the player's.

Some games keep the first controller they find when they start (Metal Gear Solid does), so plugging in the AI's virtual
pad later, or behind the player's own, changes nothing for them. game-packs/mgs1/pad-turn holds a small dinput.dll for
those games. While this block says it is the AI's turn, that DLL answers the game's reads with the frame here, which is
the last one the AI's Governor sent. At any other time the player's controller goes to the game untouched.

Only the console writes here, and only what its Governor sent. A turn that is not refreshed for a quarter of a second
ends by itself, so a console that hangs or crashes gives the game back.
"""

from __future__ import annotations

import ctypes
import mmap
import struct
import sys

from .intent import BUTTONS, GamepadFrame

NAME = "Local\\AetherPadTurn"
SIZE = 64
MAGIC = 0x31545041  # "APT1"
BODY = struct.Struct("<iIII4hBBxx")  # AI's turn, process, time, buttons, lx, ly, rx, ry, lt, rt: from byte 8
READER = struct.Struct("<IIII")  # process, time, who it answered with, reads: from byte 36, written by the DLL
AI, STALE_MS = 1, 250


def pack(ai: bool, pid: int, now: int, frame: GamepadFrame) -> bytes:
    buttons = sum(1 << BUTTONS.index(b) for b in frame.buttons)
    sticks = (round(v * 32767) for v in (frame.lx, frame.ly, frame.rx, frame.ry))
    return BODY.pack(int(ai), pid, now, buttons, *sticks, round(frame.lt * 255), round(frame.rt * 255))


def shared_memory():
    return mmap.mmap(-1, SIZE, tagname=NAME)


def windows_clock() -> int:
    return ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF


class PadTurn:
    """view and clock are for tests. Without shared memory (not Windows) every call does nothing."""

    def __init__(self, view=None, clock=None):
        self.error = ""
        if view is None and sys.platform == "win32":
            try:
                view = shared_memory()
            except OSError as err:  # the AI still has its virtual pad
                self.error = str(err)
        self.view, self.clock = view, clock or (windows_clock if sys.platform == "win32" else None)
        self.seq = 0
        if self.view is not None:
            self.seq = (struct.unpack("<I", self.view[4:8])[0] | 1) + 1 & 0xFFFFFFFF  # a crash may have left it odd
            self.player()
            self.view[0:4] = struct.pack("<I", MAGIC)

    def ai(self, frame: GamepadFrame, pid: int) -> None:
        """The game in this process reads this frame from now on. Call it on every tick of the AI's turn."""
        self._write(True, pid, frame)

    def player(self) -> None:
        self._write(False, 0, GamepadFrame.neutral())

    def heard(self, pid: int) -> bool:
        """The game in this process has just read the AI's frame. This is the game's own read, not our own send."""
        if self.view is None:
            return False
        reader, when, given, _ = READER.unpack(self.view[36:52])
        return reader == pid and given == AI and (self.clock() - when & 0xFFFFFFFF) < STALE_MS

    def _write(self, ai, pid, frame):
        if self.view is None:
            return
        body = pack(ai, pid, self.clock(), frame)
        self.view[4:8] = struct.pack("<I", self.seq + 1 & 0xFFFFFFFF)  # odd: being written
        self.view[8 : 8 + BODY.size] = body
        self.seq = self.seq + 2 & 0xFFFFFFFF
        self.view[4:8] = struct.pack("<I", self.seq)
