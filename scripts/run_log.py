r"""One directory per AI run, kept as training data: what was on screen, what the game held, what was sent, what changed.

    %LOCALAPPDATA%\AetherGameCompanion\runs\<start time>\steps.jsonl  plus the screens it names

"world" is agent-eval's read-only memory telemetry: VERIFIED and UNVERIFIED fields are as game-packs/mgs1/
world-profile.json labels them. Nothing here sends input or writes to the game.
"""

from __future__ import annotations

import ctypes
import dataclasses
import json
import os
import sys
import time
from pathlib import Path

RUNS = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AetherGameCompanion" / "runs"
AGENT_EVAL = Path(__file__).resolve().parents[1] / "agent-eval" / "live"


def open_world(window):
    """(read, close, "") for the game that owns this window handle, or (None, None, why it cannot be read)."""
    try:
        if str(AGENT_EVAL) not in sys.path:
            sys.path.append(str(AGENT_EVAL))
        import world_reader

        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(pid))
        reader, close = world_reader.open_for_pid(pid.value)
        return reader.read, close, ""
    except (ImportError, OSError, ValueError, AttributeError) as err:
        return None, None, f"{type(err).__name__}: {err}"


class RunLog:
    def __init__(self, goal, world=None, close=None, note="", root=RUNS):
        self.folder = Path(root) / time.strftime("%Y%m%d-%H%M%S")
        number = 1
        while self.folder.exists():
            number += 1
            self.folder = self.folder.with_name(f"{self.folder.name.split('.')[0]}.{number}")
        self.folder.mkdir(parents=True)
        self.world, self._close, self.screens = world, close, 0
        self.write("start", goal=goal, world_available=world is not None, note=note)

    def sense(self):
        """The game's state now, as plain data, or None."""
        if not self.world:
            return None
        try:
            state = self.world()
            return None if state is None else dataclasses.asdict(state)
        except (OSError, ValueError, TypeError) as err:
            return {"error": str(err)}

    def write(self, kind, picture=None, **fields):
        """Append one line. A full disk or odd value loses the line, never the player's control of the game."""
        try:
            if picture is not None:
                self.screens += 1
                fields["screen"] = f"{self.screens:05d}.jpg"
                picture.convert("RGB").resize((672, 504)).save(self.folder / fields["screen"], quality=85)
            line = json.dumps({"kind": kind, "t": round(time.time(), 3), **fields}, default=str)
            with (self.folder / "steps.jsonl").open("a", encoding="utf-8") as out:
                out.write(line + "\n")
        except (OSError, TypeError, ValueError):
            pass

    def demonstrate(self, picture, pad):
        """One moment of the player's own play: the screen, the game's state and what their controller was doing."""
        held = {name: round(getattr(pad, name), 3) for name in ("lx", "ly", "rx", "ry", "lt", "rt")}
        self.write("demo", picture, world=self.sense(), pad={**held, "buttons": sorted(pad.buttons)})

    def close(self):
        if self._close:
            self._close()
            self._close = self.world = None
