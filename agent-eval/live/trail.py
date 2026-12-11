"""Waypoint navigator driven by exact position (telemetry). Pure: no Windows, no clock, no input.

It follows a trail recorded from a human run (build_trail.py), one bounded step at a time. Each step returns a Move:
buttons to hold for `hold_s`, or a one-button tap (crouch / stand), or done / stop. Rules:
  - never stand still (every step moves or taps, except `stop`);
  - alert or evasion: back out along the positions just walked (known clear) until the game says clear;
  - oxygen falling below O2_PANIC outside the planned crawl: back out the same way;
  - blocked (no real displacement): slide on the other axis, then back off, and give up after STUCK_LIMIT steps;
  - leaving the start stage is the goal (a person still confirms a playable scene from the recording).
Axes (measured from live logs): UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x.
"""

import math
from collections import deque
from dataclasses import dataclass

AXIS = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
REACH = 450  # world units: a waypoint counts as reached inside this
SKIP = 5  # how many waypoints ahead may be taken when already inside their reach
DIAG = 350  # both axis errors beyond this: press both buttons (diagonal)
HOLD_S = 0.25
MOVE_MIN = 40  # displacement over the look-back that counts as moving
O2_PANIC = 700
STUCK_LIMIT = 40
CRUMB_REACH = 250
TELEPORT = 3000


@dataclass(frozen=True)
class Move:
    kind: str  # move | tap | done | stop
    buttons: frozenset = frozenset()
    hold_s: float = 0.0
    why: str = ""


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _buttons(dx, dz, diag=DIAG):
    out = set()
    if abs(dx) >= diag or abs(dz) < diag:
        out.add("DPAD_RIGHT" if dx > 0 else "DPAD_LEFT")
    if abs(dz) >= diag or abs(dx) < diag:
        out.add("DPAD_DOWN" if dz > 0 else "DPAD_UP")
    if len(out) == 2 and (abs(dx) < diag or abs(dz) < diag):  # one axis is small: single button on the big one
        out = (
            {"DPAD_RIGHT" if dx > 0 else "DPAD_LEFT"} if abs(dx) >= abs(dz) else {"DPAD_DOWN" if dz > 0 else "DPAD_UP"}
        )
    return frozenset(out)


class Nav:
    def __init__(self, points, stage="s00a"):
        self.pts = [(p["x"], p["z"]) for p in points]
        self.crawl = [bool(p.get("crawl")) for p in points]
        self.stage = stage
        self.reset()

    def reset(self):
        self.i = 0
        self.crouched = False
        self.crumbs: deque = deque(maxlen=40)
        self.hist: deque = deque(maxlen=4)
        self.stuck = 0
        self.stuck_total = 0
        self.mode = "route"
        self.last_pos = None
        self.slide = 0
        self.log: list = []

    # -- helpers ----------------------------------------------------------------------------
    def nearest(self, pos, lo=0, hi=None):
        hi = len(self.pts) if hi is None else hi
        return min(range(lo, hi), key=lambda k: _dist(self.pts[k], pos))

    def _moving(self, pos):
        return len(self.hist) < 3 or _dist(self.hist[0], pos) >= MOVE_MIN

    def _toward(self, pos, target, why, hold=HOLD_S):
        dx, dz = target[0] - pos[0], target[1] - pos[1]
        b = _buttons(dx, dz)
        if self.stuck >= 2:  # blocked: slide on the other axis, alternating, then back off
            self.slide += 1
            if self.stuck >= 6 and self.stuck % 6 < 3:
                b = frozenset(
                    {
                        ("DPAD_LEFT" if dx > 0 else "DPAD_RIGHT")
                        if abs(dx) >= abs(dz)
                        else ("DPAD_UP" if dz > 0 else "DPAD_DOWN")
                    }
                )
                why += " (backing off a wall)"
            else:
                if abs(dx) >= abs(dz):
                    b = frozenset({"DPAD_DOWN" if self.slide % 2 else "DPAD_UP"})
                else:
                    b = frozenset({"DPAD_RIGHT" if self.slide % 2 else "DPAD_LEFT"})
                why += " (sliding past an obstacle)"
        return Move("move", b, hold, why)

    # -- one step -----------------------------------------------------------------------------
    def step(self, gs):
        if gs is None or gs.pos() is None:
            return Move("stop", why="no position reading")
        if gs.stage and gs.stage != self.stage:
            return Move("done", why=f"stage changed to {gs.stage}")
        pos = gs.pos()
        if self.last_pos is not None and _dist(pos, self.last_pos) > TELEPORT:  # respawn, door or cutscene: re-localise
            self.crumbs.clear()
            self.hist.clear()
            self.stuck = 0
            self.i = self.nearest(pos)
        self.last_pos = pos
        moving = self._moving(pos)
        self.hist.append(pos)
        far = _dist(pos, self.pts[min(self.i, len(self.pts) - 1)]) > REACH
        if len(self.hist) >= 3 and not moving and far:
            self.stuck += 1
            self.stuck_total += 1
        elif moving or not far:
            self.stuck = 0
        if self.stuck_total > STUCK_LIMIT:
            return Move("stop", why=f"blocked: no progress after {STUCK_LIMIT} stuck steps")
        o2 = gs.raw.get("o2") if gs.raw else None
        hunted = gs.alert in (2, 3)
        panic = o2 is not None and o2 < O2_PANIC and not self.crawl[min(self.i, len(self.pts) - 1)]
        if hunted or panic:
            why = "hunted" if hunted else "oxygen low"
            self.mode = "retreat"
            while self.crumbs and _dist(pos, self.crumbs[-1]) < CRUMB_REACH:
                self.crumbs.pop()
            if self.crumbs:
                return self._toward(pos, self.crumbs[-1], f"{why}: back out along the walked path", 0.3)
            back = max(0, self.i - 3)
            return self._toward(pos, self.pts[back], f"{why}: back to the trail", 0.3)
        if self.mode == "retreat":  # safe again: rejoin the trail at its nearest point behind or just ahead
            self.mode = "route"
            self.i = self.nearest(pos, max(0, self.i - 12), min(len(self.pts), self.i + 6))
            self.crumbs.clear()
        # crouch / stand taps from the trail flags
        ahead = self.crawl[self.i : self.i + 2]
        behind = self.crawl[max(0, self.i - 1) : self.i + 1]
        if not self.crouched and any(ahead) and _dist(pos, self.pts[self.i]) < 900:
            self.crouched = True
            return Move("tap", frozenset({"SOUTH"}), 0.16, "crouch before the low section")
        if self.crouched and not any(ahead) and not any(behind):
            self.crouched = False
            return Move("tap", frozenset({"SOUTH"}), 0.16, "stand after the low section")
        # advance: the furthest of the next SKIP waypoints already inside reach
        for k in range(min(len(self.pts) - 1, self.i + SKIP), self.i - 1, -1):
            if _dist(pos, self.pts[k]) <= REACH and k >= self.i:
                self.i = k + 1 if k + 1 < len(self.pts) else k
                break
        target = self.pts[self.i]
        self.crumbs.append(pos)
        last = self.i == len(self.pts) - 1
        if last and _dist(pos, target) < REACH:  # on the final spot (the lift): small moves, never still
            self.slide += 1
            if _dist(pos, target) > 150:
                return self._toward(pos, target, "final waypoint: settle on it", 0.1)
            return Move(
                "move", frozenset({"DPAD_UP" if self.slide % 2 else "DPAD_DOWN"}), 0.08, "final waypoint: keep moving"
            )
        return self._toward(
            pos, target, f"waypoint {self.i}/{len(self.pts) - 1}" + (" (final, keep nudging)" if last else "")
        )
