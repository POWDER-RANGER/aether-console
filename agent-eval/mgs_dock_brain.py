"""Cargo Dock game brain. Immutable observations in; bounded D-pad intent out."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Step:
    name: str
    action: str
    goal_s: float
    exposed: bool = False


ROUTE = (
    Step("align with pipe entrance", "DPAD_LEFT", 1.05),
    Step("walk to pipe mouth", "DPAD_UP", 0.42),
    Step("crouch", "SOUTH", 0.18),
    Step("crawl through pipe", "DPAD_UP", 4.75),
    Step("stand past pipe", "SOUTH", 0.16),
    Step("cross entry passage", "DPAD_RIGHT", 1.38),
    Step("approach south railing", "DPAD_UP", 0.36),
    Step("reach corner of railing", "DPAD_RIGHT", 1.24),
    Step("align on north edge of railing", "DPAD_UP", 0.43),
    Step("reach crate at passage edge", "DPAD_RIGHT", 1.35, True),
    Step("clear south face of crate", "DPAD_DOWN", 0.28),
    Step("follow outer dock passage", "DPAD_RIGHT", 2.25),
    Step("clear east corner of cargo", "DPAD_RIGHT", 0.39, True),
    Step("approach east aisle", "DPAD_UP", 1.05, True),
    Step("advance toward elevator end", "DPAD_UP", 1.3, True),
)


def scene_motion(before, after):
    # Exclude the mini-map, margin and credits to avoid mistaking an animated HUD for motion.
    a = np.asarray(before.resize((160, 120))).astype(np.int16)[34:94, 30:114]
    b = np.asarray(after.resize((160, 120))).astype(np.int16)[34:94, 30:114]
    return float(np.mean(np.max(np.abs(a - b), axis=2) > 14))


class DockBrain:
    def __init__(self, route=ROUTE):
        self.route = route
        self.index = 0
        self.moved = 0.0
        self.static = 0
        self.waits = 0
        self.consecutive_waits = 0
        self.stop = None
        self.recovering = False
        self.retries = 0
        self.last = None

    def confirm_landmark(self, current, next_step):
        if self.stop or self.index != current or next_step != current + 1 or next_step >= len(self.route):
            raise ValueError("Invalid landmark transition")
        self.index = next_step
        self.moved = 0.0
        self.static = 0
        self.retries = 0
        self.consecutive_waits = 0
        self.last = None
        self.recovering = False

    def choose(self, model, blocked):
        if self.stop:
            return None, 0.0, self.stop
        if self.index == len(self.route):
            self.stop = "elevator approach reached; destination not independently recognized"
            return None, 0.0, self.stop
        s = self.route[self.index]
        action = s.action
        if (self.static >= 4 or self.consecutive_waits >= 5) and s.exposed:
            if self.retries >= 2:
                self.stop = "route blocked; elevator unverified"
                return None, 0.0, self.stop
            # Back up rather than keep walking into an unchanging obstacle.
            self.recovering = True
            action = {
                "DPAD_UP": "DPAD_DOWN",
                "DPAD_DOWN": "DPAD_UP",
                "DPAD_LEFT": "DPAD_RIGHT",
                "DPAD_RIGHT": "DPAD_LEFT",
            }[action]
        danger = blocked(action)
        if danger == "alert":
            self.stop = "alert"
            return None, 0.0, self.stop
        if danger == "cone" or (s.exposed and danger == "near_cone"):
            self.waits += 1
            self.consecutive_waits += 1
            return None, 0.22, f"{s.name}: wait for radar"
        if not self.recovering:
            self.consecutive_waits = 0
        remaining = max(0.10, s.goal_s - self.moved)
        cap = (0.28 if model == action else 0.20) if s.exposed else 0.48
        if self.recovering:
            cap = 0.32
        secs = min(cap, remaining)
        self.last = (self.index, action, secs)
        label = f"{s.name}: {'backtrack' if self.recovering else 'route'}"
        if model == action:
            label += " + model agrees"
        return action, secs, label

    def observe(self, before, after, actual_s):
        if self.last is None:
            return
        idx, action, _ = self.last
        self.last = None
        if self.recovering:
            self.moved = max(0.0, self.moved - actual_s)
            self.retries += 1
            self.static = 0
            self.consecutive_waits = 0
            self.recovering = False
            return
        step = self.route[idx]
        motion = scene_motion(before, after)
        if step.exposed and motion < 0.005:
            self.static += 1
            return
        self.static = 0
        self.moved += actual_s
        if self.moved >= step.goal_s - 0.012:
            self.index += 1
            self.moved = 0.0
            self.retries = 0
