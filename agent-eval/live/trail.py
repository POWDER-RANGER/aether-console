"""Waypoint navigator driven by exact position (telemetry). Pure: no Windows, no clock, no input.

It follows a trail recorded from a human run (build_trail.py), one bounded step at a time. Each step returns a Move:
buttons to hold for `hold_s`, a one-button tap (crouch / stand), or done / stop. Rules:
  - never stand still (every step moves or taps, except `stop`);
  - alert or evasion: back out along the positions just walked (known clear) until the game says clear;
    the same spot alerting RETREAT_LIMIT times stops the run and reports it (no looping into the same guard);
  - oxygen falling below O2_PANIC outside the planned crawl window: back out the same way;
  - blocked (no real displacement while far from the target): slide on the other axis, then back off; STUCK_LIMIT
    stuck steps without gaining a waypoint stops it. Gaining a waypoint refills the budget;
  - a jump over TELEPORT units (respawn, door, cutscene) re-localises on the trail, forward-biased;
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
STUCK_LIMIT = 40  # stuck steps without gaining a waypoint
CRUMB_REACH = 250
TELEPORT = 3000
RETREAT_LIMIT = 3  # retreats starting within RETREAT_SPAN waypoints of each other before giving up
RETREAT_SPAN = 6
FINAL_LIMIT = 80  # steps spent on the final waypoint before reporting it
DETOUR_STEPS = 3  # steps a slide past an obstacle is held before the direct line is tried again
TAP_COOL = 4  # steps to trust the assumed stance after a tap before the game's reading is used again
CRAWL_WINDOW = (1, 3)  # waypoints behind / ahead of the target that still count as the planned crawl


@dataclass(frozen=True)
class Move:
    kind: str  # move | tap | done | stop
    buttons: frozenset = frozenset()
    hold_s: float = 0.0
    why: str = ""


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _big_axis(dx, dz):
    if abs(dx) >= abs(dz):
        return "DPAD_RIGHT" if dx > 0 else "DPAD_LEFT"
    return "DPAD_DOWN" if dz > 0 else "DPAD_UP"


def _buttons(dx, dz, diag=DIAG):
    """Both axes only when both errors are large; otherwise the single bigger axis."""
    if abs(dx) >= diag and abs(dz) >= diag:
        return frozenset({"DPAD_RIGHT" if dx > 0 else "DPAD_LEFT", "DPAD_DOWN" if dz > 0 else "DPAD_UP"})
    return frozenset({_big_axis(dx, dz)})


class Nav:
    def __init__(self, points, stage="s00a"):
        self.pts = [(p["x"], p["z"]) for p in points]
        self.crawl = [bool(p.get("crawl")) for p in points]
        arc = [0.0]
        for a, b in zip(self.pts, self.pts[1:]):
            arc.append(arc[-1] + _dist(a, b))
        self.arc = arc
        self.stage = stage
        self.reset()

    def reset(self):
        self.i = 0
        self.best = 0  # furthest waypoint reached; re-localising never goes far behind it
        self.crouched = False
        self.tap_cool = 0  # steps after a crouch/stand tap during which the stance reading may still be catching up
        self.crumbs: deque = deque(maxlen=40)
        self.hist: deque = deque(maxlen=4)
        self.stuck = 0
        self.stuck_total = 0  # lifetime count, reporting only
        self.no_progress = 0  # stuck steps since a waypoint was last gained (back-off moves do not refill it)
        self.mode = "route"
        self.last_pos = None
        self.last_buttons = frozenset({"DPAD_UP"})
        self.slide = 0
        self.detour = None  # (button, steps left): a committed slide past an obstacle
        self.retreats: list = []
        self.final_steps = 0

    # -- helpers ----------------------------------------------------------------------------
    def nearest(self, pos, lo=0, hi=None):
        hi = len(self.pts) if hi is None else hi
        return min(range(lo, hi), key=lambda k: _dist(self.pts[k], pos))

    def _moving(self, pos):
        return len(self.hist) < 3 or _dist(self.hist[0], pos) >= MOVE_MIN

    def in_crawl(self, gs=None):
        """The planned low section: the target is inside or next to a crawl run, or the player reads lower than walking."""
        lo = max(0, self.i - CRAWL_WINDOW[0])
        hi = min(len(self.pts), self.i + CRAWL_WINDOW[1])
        if any(self.crawl[lo:hi]):
            return True
        return bool(gs is not None and gs.y is not None and gs.y < 600 and self.crouched)

    def _localise(self, pos, first=False):
        """First reading: anywhere on the trail. After a jump: the nearest point in a window starting a little behind
        the furthest reached, so a trail that doubles back cannot send the bot to the start again."""
        if first:
            return self.nearest(pos)
        lo = max(0, self.best - 8)
        hi = min(len(self.pts), self.best + 40)
        return min(range(lo, hi), key=lambda k: _dist(self.pts[k], pos) + 40 * max(0, self.best - k))

    def _toward(self, pos, target, why, hold=HOLD_S):
        dx, dz = target[0] - pos[0], target[1] - pos[1]
        if abs(dx) < 60 and abs(dz) < 60:  # already on it: repeat the last heading rather than a fixed push
            b = self.last_buttons
        else:
            b = _buttons(dx, dz)
        if self.detour is not None:  # keep sliding the same way for a few steps before trying the direct line again
            btn, left = self.detour
            b = frozenset({btn})
            why += " (detour)"
            self.detour = (btn, left - 1) if left > 1 else None
        elif self.stuck >= 2:  # blocked: start a detour on the other axis, alternating sides; every 3rd time back off
            self.slide += 1
            if self.stuck >= 6 and self.stuck % 6 < 3:
                b = frozenset({_big_axis(-dx, -dz)})
                why += " (backing off a wall)"
            else:
                if abs(dx) >= abs(dz):
                    btn = "DPAD_DOWN" if self.slide % 2 else "DPAD_UP"
                else:
                    btn = "DPAD_RIGHT" if self.slide % 2 else "DPAD_LEFT"
                b = frozenset({btn})
                self.detour = (btn, DETOUR_STEPS - 1)
                why += " (sliding past an obstacle)"
        self.last_buttons = b
        return Move("move", b, hold, why)

    def undo_tap(self):
        """The runner calls this when a crouch/stand tap was refused, so the state is not committed."""
        self.crouched = not self.crouched
        self.tap_cool = 0

    # -- one step -----------------------------------------------------------------------------
    def step(self, gs):
        if gs is None or gs.pos() is None:
            return Move("stop", why="no position reading")
        if gs.stage and gs.stage != self.stage:
            return Move("done", why=f"stage changed to {gs.stage}")
        pos = gs.pos()
        if self.last_pos is None:
            self.i = self._localise(pos, first=True)
            self.best = self.i
        elif _dist(pos, self.last_pos) > TELEPORT:  # respawn, door or cutscene
            self.crumbs.clear()
            self.hist.clear()
            self.stuck = 0
            self.mode = "route"
            self.crouched = False  # the game stands the player up on a transition
            self.i = self._localise(pos)
        self.last_pos = pos
        moving = self._moving(pos)
        self.hist.append(pos)
        far = _dist(pos, self.pts[min(self.i, len(self.pts) - 1)]) > REACH
        if len(self.hist) >= 3 and not moving and far:
            self.stuck += 1
            self.stuck_total += 1
            self.no_progress += 1
        elif moving or not far:
            self.stuck = 0
        if self.no_progress > STUCK_LIMIT:
            return Move("stop", why=f"blocked: {STUCK_LIMIT} stuck steps without progress at waypoint {self.i}")
        o2 = gs.raw.get("o2") if gs.raw else None
        hunted = gs.alert in (2, 3)
        panic = o2 is not None and o2 < O2_PANIC and not self.in_crawl(gs)
        if hunted or panic:
            why = "hunted" if hunted else "oxygen low"
            if self.mode != "retreat":  # a new retreat: count it against this stretch of the trail
                self.retreats = [r for r in self.retreats if abs(r - self.i) <= RETREAT_SPAN] + [self.i]
                if len(self.retreats) > RETREAT_LIMIT:
                    return Move("stop", why=f"{why} {len(self.retreats)} times near waypoint {self.i}: giving up")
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
        # The game's own stance reading beats the assumed one (a restart mid-run, a refused tap or a low ceiling that
        # will not let the player stand all leave the assumption wrong). Skipped while a tap is still taking effect.
        stance = gs.raw.get("stance") if gs.raw else None
        if self.tap_cool > 0:
            self.tap_cool -= 1
        elif stance is not None:
            self.crouched = stance >= 1
        # crouch / stand taps from the trail flags (the runner calls undo_tap if a tap was refused)
        ahead = self.crawl[self.i : self.i + 2]
        behind = self.crawl[max(0, self.i - 1) : self.i + 1]
        if not self.crouched and any(ahead) and _dist(pos, self.pts[self.i]) < 900:
            self.crouched = True
            self.tap_cool = TAP_COOL
            return Move("tap", frozenset({"SOUTH"}), 0.16, "crouch before the low section")
        if self.crouched and not any(ahead) and not any(behind):
            self.crouched = False
            self.tap_cool = TAP_COOL
            return Move("tap", frozenset({"SOUTH"}), 0.16, "stand after the low section")
        # advance: the furthest of the next SKIP waypoints inside reach, but only along the walked line (no shortcut
        # across a fold: the path length to it must stay close to the straight distance)
        for k in range(min(len(self.pts) - 1, self.i + SKIP), self.i - 1, -1):
            if _dist(pos, self.pts[k]) <= REACH and (
                k == self.i or self.arc[k] - self.arc[self.i] <= 1.5 * _dist(self.pts[self.i], self.pts[k]) + 200
            ):
                self.i = k + 1 if k + 1 < len(self.pts) else k
                self.best = max(self.best, self.i)
                self.stuck = 0
                self.no_progress = 0  # progress refills the stuck budget
                break
        target = self.pts[self.i]
        self.crumbs.append(pos)
        last = self.i == len(self.pts) - 1
        if last and _dist(pos, target) < REACH:  # on the final spot (the lift): small moves, never still
            self.final_steps += 1
            if self.final_steps > FINAL_LIMIT:
                return Move("stop", why="reached the final waypoint, stage did not change")
            self.slide += 1
            if _dist(pos, target) > 150:
                return self._toward(pos, target, "final waypoint: settle on it", 0.1)
            return Move(
                "move", frozenset({"DPAD_UP" if self.slide % 2 else "DPAD_DOWN"}), 0.08, "final waypoint: keep moving"
            )
        return self._toward(pos, target, f"waypoint {self.i}/{len(self.pts) - 1}")
