"""What must be true before practice starts, and at every attempt after that.

A tool that changes a running game's clock may only ever touch this one offline, single-player program. It must not be
running while a game with an anti-cheat is open, even if it is not attached to that game. Anything that cannot be
checked counts as unsafe.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

PROGRAM = "mgsvr.exe"
GUARDED = {
    "rocketleague.exe", "fortnitelauncher.exe", "fortniteclient-win64-shipping.exe", "beservice.exe", "vgc.exe",
    "vgtray.exe", "faceitclient.exe", "faceitservice.exe", "start_protected_game.exe",
}  # fmt: skip
SPEED_TOOLS = ("openspeedy", "bridge32.exe", "bridge64.exe", "cheatengine", "cheat engine")


class Unsafe(RuntimeError):
    """Practice must not start, or must stop now. The message is written for the player."""


def guarded(name):
    """Is this process name a game or service that must never share the PC with a speed tool?"""
    n = name.casefold()
    return n in GUARDED or n.startswith(("easyanticheat", "battleye")) or n.endswith(("_eac.exe", "_be.exe"))


def running():
    """Names of every process, or None when Windows would not say."""
    try:
        import psutil

        return [p.info["name"] or "" for p in psutil.process_iter(["name"])]
    except Exception:  # noqa: BLE001 - any failure here means "cannot tell", and that is refused below
        return None


def check(names):
    if names is None:
        raise Unsafe("Could not list what is running on this PC, so practice stays off.")
    found = sorted({n for n in names if guarded(n)})
    if found:
        raise Unsafe(
            f"{', '.join(found)} is running. Close it before practice: the speed tool must never share the PC with it."
        )


def check_no_speed_tool(names):
    """A speed tool that practice did not start itself could be attached to anything."""
    found = sorted({n for n in names or () if n.casefold().startswith(SPEED_TOOLS)})
    if found:
        raise Unsafe(f"{', '.join(found)} is already running. Close it: practice starts and closes its own.")


class Watch:
    """Call it before every decision. It looks at the process list at most every `every` seconds and raises Unsafe."""

    def __init__(self, names=running, every=2.0, clock=time.monotonic):
        self.names, self.every, self.clock, self.last = names, every, clock, None

    def __call__(self):
        now = self.clock()
        if self.last is None or now - self.last >= self.every:
            self.last = now
            check(self.names())


def confirm_program(path, sha256):
    """The one program a speed tool may be attached to: the right name and the exact file that was checked before."""
    path = Path(path)
    if path.name.casefold() != PROGRAM:
        raise Unsafe(f"{path.name} is not {PROGRAM}; the speed tool may touch nothing else.")
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if not sha256 or got != sha256.casefold():
        raise Unsafe(f"{PROGRAM} is not the file that was checked (its hash is {got[:12]}...).")
