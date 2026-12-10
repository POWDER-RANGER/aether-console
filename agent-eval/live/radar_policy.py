"""Pure waypoint policy: radar observations in, bounded movement proposal out.

This module owns no output adapter. A Governor-controlled integration must validate
and dispatch proposals. Waypoints must come from a calibrated, reviewed map.
"""

from dataclasses import dataclass
from math import isfinite
from time import monotonic


@dataclass(frozen=True)
class Observation:
    position: tuple[int, int] | None
    confidence: float
    scene: str
    blocked: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Proposal:
    action: str | None
    seconds: float
    reason: str


class RadarPolicy:
    def __init__(
        self,
        waypoints,
        *,
        tolerance=3,
        min_confidence=0.75,
        max_waits=12,
        max_stalls=4,
        wait_seconds=2.4,
        max_stall_seconds=8.0,
    ):
        if not isfinite(wait_seconds) or wait_seconds <= 0:
            raise ValueError("invalid wait deadline")
        if not isfinite(max_stall_seconds) or max_stall_seconds <= 0:
            raise ValueError("invalid progress deadline")
        self.wait_seconds = wait_seconds
        self.max_stall_seconds = max_stall_seconds
        self.progress_deadline = None
        self.last_now = None
        self.best_distance = None
        self.deadline = None
        self.waypoints = tuple(tuple(p) for p in waypoints)
        if not self.waypoints or any(len(p) != 2 or not all(isinstance(v, int) for v in p) for p in self.waypoints):
            raise ValueError("reviewed integer waypoint coordinates required")
        if tolerance < 0 or not 0 < min_confidence <= 1 or max_waits < 1 or max_stalls < 1:
            raise ValueError("invalid policy bounds")
        self.tolerance = tolerance
        self.min_confidence = min_confidence
        self.max_waits = max_waits
        self.max_stalls = max_stalls
        self.index = self.waits = self.stalls = 0
        self.previous = None
        self.stopped = None

    def _stop(self, reason):
        self.stopped = reason
        return Proposal(None, 0.0, reason)

    def _wait(self, reason, now):
        if self.deadline is None:
            self.deadline = now + self.wait_seconds
        self.waits += 1
        if self.waits >= self.max_waits:
            return self._stop(reason + ": wait budget exhausted")
        return Proposal(None, min(0.2, self.deadline - now), reason)

    def choose(self, obs: Observation, *, now=None):
        now = monotonic() if now is None else now
        if self.stopped:
            return Proposal(None, 0.0, self.stopped)
        if not isfinite(now) or (self.last_now is not None and now < self.last_now):
            return self._stop("invalid monotonic time")
        self.last_now = now
        if self.deadline is not None and now >= self.deadline:
            return self._stop("edge deadline expired")
        if self.progress_deadline is None:
            self.progress_deadline = now + self.max_stall_seconds
        elif now >= self.progress_deadline:
            return self._stop("no verified progress: elapsed budget exhausted")
        if obs.scene not in {"play", "dock_spawn"}:
            return self._stop("unverified or unsafe scene: " + obs.scene)
        if obs.position is None or not isfinite(obs.confidence) or not self.min_confidence <= obs.confidence <= 1:
            self.previous = None
            return self._wait("localization unavailable", now)
        x, y = obs.position
        while self.index < len(self.waypoints):
            gx, gy = self.waypoints[self.index]
            if max(abs(gx - x), abs(gy - y)) > self.tolerance:
                break
            self.index += 1
            self.deadline = None
            self.stalls = self.waits = 0
            self.previous = None
            self.best_distance = None
            self.progress_deadline = now + self.max_stall_seconds
        if self.index == len(self.waypoints):
            return self._stop("waypoints reached; scene completion not verified")
        distance = abs(gx - x) + abs(gy - y)
        if self.best_distance is None or distance < self.best_distance:
            self.best_distance = distance
            self.progress_deadline = now + self.max_stall_seconds
            self.stalls = 0
        elif self.previous is not None:
            self.stalls += 1
            if self.stalls >= self.max_stalls:
                return self._stop("no verified progress")
        dx, dy = gx - x, gy - y
        choices = []
        if abs(dx) > self.tolerance:
            choices.append((abs(dx), "DPAD_RIGHT" if dx > 0 else "DPAD_LEFT"))
        if abs(dy) > self.tolerance:
            choices.append((abs(dy), "DPAD_DOWN" if dy > 0 else "DPAD_UP"))
        for _, action in sorted(choices, reverse=True):
            if action not in obs.blocked:
                self.waits = 0
                self.previous = (x, y, abs(dx) + abs(dy))
                duration = 0.2 if self.deadline is None else min(0.2, self.deadline - now)
                return Proposal(action, duration, "advance toward reviewed waypoint")
        self.previous = None
        return self._wait("all forward lanes blocked", now)
