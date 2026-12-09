"""Game-only dock distraction and emergency cover policy."""

from dataclasses import dataclass

REVERSE = dict(DPAD_UP="DPAD_DOWN", DPAD_DOWN="DPAD_UP", DPAD_LEFT="DPAD_RIGHT", DPAD_RIGHT="DPAD_LEFT")
DANGER = {"cone", "near_cone", "alert"}
RETREAT_EDGES = {9, 11, 12, 13, 14}
KNOCK_CHECKPOINT = 9


@dataclass(frozen=True)
class Maneuver:
    kind: str
    direction: str | None
    seconds: float


class CoverPolicy:
    def __init__(
        self,
        *,
        knock_index=KNOCK_CHECKPOINT,
        wall_dir="DPAD_UP",
        waits=3,
        contact=2,
        clear=2,
        observe_s=3.0,
        retreat_s=0.65,
        retreat_edges=RETREAT_EDGES,
        crossing_edges=(),
    ):
        self.knock_index = knock_index
        self.wall_dir = wall_dir
        self.min_waits = waits
        self.min_contact = contact
        self.min_clear = clear
        self.observe_s = observe_s
        self.retreat_s = retreat_s
        self.retreat_edges = retreat_edges
        self.crossings = crossing_edges
        self.cross_idx = None
        self.cross_clear = 0
        self.waits = 0
        self.contact = 0
        self.probes = 0
        self.used = False
        self.observe_until = None
        self.clear = 0
        self.reaction = None
        self.trace = None
        self.escaped = False

    def record(self, index, action, seconds, motion):
        if index in self.retreat_edges and action in REVERSE and motion >= 0.008 and seconds > 0:
            # Only retrace an observed traversal, not an arbitrary compass direction.
            old = self.trace
            duration = seconds + (old[2] if old and old[:2] == (index, action) else 0.0)
            self.trace = (index, action, min(self.retreat_s, duration))

    def wall_probe_result(self, motion):
        self.probes += 1
        self.contact = self.contact + 1 if motion < 0.004 else 0

    def decide(self, index, route_action, blocked, now):
        if blocked(None) == "alert":
            if not self.escaped and self.trace and self.trace[0] in (index, index - 1):
                self.escaped = True
                return Maneuver("retreat", REVERSE[self.trace[1]], self.trace[2])
            return Maneuver("stop_alert", None, 0)
        if self.escaped:
            return Maneuver("stop_relocalize", None, 0)
        danger = blocked(route_action)
        if self.observe_until is not None:
            # A newly clear lane is evidence, not proof that the knock caused the turn.
            self.clear = self.clear + 1 if danger not in DANGER else 0
            if self.clear >= self.min_clear:
                self.observe_until = None
                self.reaction = "lane_cleared"
                return Maneuver("resume", None, 0)
            if now < self.observe_until:
                return Maneuver("observe_knock", None, 0.22)
            self.observe_until = None
            self.reaction = "no_clear_lane"
            return Maneuver("observe_knock", None, 0.15)
        if index in self.crossings:
            if self.cross_idx != index:
                self.cross_idx = index
                self.cross_clear = 0
            self.cross_clear = self.cross_clear + 1 if danger not in DANGER else 0
            if self.cross_clear < self.min_clear:
                return Maneuver("wait_crossing", None, 0.20)
        if index != self.knock_index or self.used:
            return None
        if danger not in DANGER:
            self.waits = 0
            self.contact = 0
            return None
        self.waits += 1
        if self.waits < self.min_waits or self.probes >= 4 or blocked(self.wall_dir) in DANGER:
            return None
        if self.contact >= self.min_contact:
            self.used = True
            self.observe_until = now + self.observe_s
            return Maneuver("knock", self.wall_dir, 0.13)
        return Maneuver("probe_wall", self.wall_dir, 0.15)
