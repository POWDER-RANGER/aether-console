"""Perceive, decide, act, verify: the Dock bot's decision core. Pure; owns no output and no clock.

Each step reads one frame into a WorldState (scene, motion since the last frame, camera cut, which
directions a radar vision cone is in), picks one bounded action from that state, and checks the next
frame for the effect the action should have had. A route is a list of goals, not a timed script: a
step ends when its exit cue is seen (a camera cut for the pipe crawl, visible movement for the rest),
and the agent picks a different move when the goal direction is watched or blocked.

Owner rules (2026-12-10): no standing still, no cutscenes, no Codec. So the agent never answers a
watched lane by waiting; it sidesteps away from the cone and comes back. Cutscenes and Codec calls get
the skip tap when a skip key is mapped; until one is verified on the PC build the agent records that it
could not skip.

Frames are not time: a capture can repeat the last frame, so a byte-identical frame is "stale" and proves
nothing (not a wall, not a step). A goal also needs its route seconds of verified movement, not one frame of
it. When the route goals are done the agent enters the lift phase and keeps pacing (never stops on its own
short of a safety cue or the lift budget) so Snake is never standing at the lift.

Learning, without training a model: every verified outcome is scored, alerts and Game Overs carry a
negative score, and a move that led to an alert at a route step is tried last at that step next time.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

DIRV = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
OPPOSITE = {"DPAD_UP": "DPAD_DOWN", "DPAD_DOWN": "DPAD_UP", "DPAD_LEFT": "DPAD_RIGHT", "DPAD_RIGHT": "DPAD_LEFT"}
SIDES = {
    "DPAD_UP": ("DPAD_LEFT", "DPAD_RIGHT"),
    "DPAD_DOWN": ("DPAD_LEFT", "DPAD_RIGHT"),
    "DPAD_LEFT": ("DPAD_UP", "DPAD_DOWN"),
    "DPAD_RIGHT": ("DPAD_UP", "DPAD_DOWN"),
}
MOVE_MOTION = 0.004
CUT_MOTION = 0.25
STALE_LIMIT = 3  # repeated identical frames tolerated before the move is judged by what it showed
LIFT_BUDGET_S = 240.0  # paced seconds at the lift before the agent gives up (the lift timer is about 120 s)
SCORES = {"progress": 1.0, "moved": 0.1, "blocked": -1.0, "evaded": 0.5, "alert": -5.0, "game_over": -10.0}


# ---------------------------------------------------------------- perception


def radar_crop(im):
    return np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)[16:68, 234:304]


def cone_mask(r, g, b):
    """Cyan (guard unaware) and pink-red (guard alerted) cone bodies on the radar. Calibrated on three recorded
    Dock runs (2026-12-10): the first, looser test also matched the radar's blue haze and rain, calling 2 lanes
    watched on about 40% of frames with no guard on screen. LIVE-UNVERIFIED beyond those recordings."""
    cyan = (g >= 88) & (b >= 80) & (g - r >= 55) & (b - r >= 55)
    pink = (r >= 90) & (r - g >= 22) & (r - b >= 12) & (g < 140)
    return cyan | pink


def cone_directions(im, reach=20, min_px=12):
    """Directions in which a guard's vision cone covers the lane next to Snake on the radar."""
    r, g, b = np.moveaxis(radar_crop(im), 2, 0)
    cone = cone_mask(r, g, b)
    y, x = np.indices(cone.shape)
    x, y = x - 35, y - 26
    out = set()
    for action, (dx, dy) in DIRV.items():
        along, across = x * dx + y * dy, x * dy - y * dx
        if int(np.count_nonzero(cone & (along >= 0) & (along <= reach) & (abs(across) <= 8))) >= min_px:
            out.add(action)
    return frozenset(out)


@dataclass(frozen=True)
class WorldState:
    scene: str  # scene_watch label: play, dock_spawn, alert, continue, codec, black, no_radar
    motion: float  # whole-frame change since the previous frame
    cut: bool  # camera cut (large change)
    cones: frozenset  # directions a vision cone covers next to Snake
    metrics: dict = field(default_factory=dict, compare=False)
    stale: bool = False  # the frame is byte-identical to the one before: the capture repeated, nothing was learned
    dt: float = 0.0  # seconds the last action really ran, from whoever owns the clock (0: unknown)


def identical(a, b):
    """True when two frames are the same picture (a repeated capture). Real game frames carry rain and radar
    animation, so a genuinely new frame is never identical."""
    return a.size == b.size and np.array_equal(np.asarray(a.convert("RGB")), np.asarray(b.convert("RGB")))


def perceive(frame, previous, classify, motion: Callable, dt: float = 0.0) -> WorldState:
    m = classify(frame)
    moved = motion(previous, frame) if previous is not None else 0.0
    # In an alert the radar is replaced by the red ALERT panel (live, 2026-12-10), which the pink-cone test reads
    # as every lane watched: cones are only read while the map is up.
    cones = cone_directions(frame) if m["label"] in ("play", "dock_spawn") else frozenset()
    stale = previous is not None and identical(previous, frame)
    return WorldState(m["label"], moved, moved >= CUT_MOTION, cones, m, stale, dt)


# ---------------------------------------------------------------- decision


@dataclass(frozen=True)
class Goal:
    name: str
    action: str  # the direction or button that makes progress
    exit: str = "moved"  # moved | cut | done (a tap that needs no visible check)
    max_s: float = 3.0
    exposed: bool = False  # the route says a guard can see this lane (informational: cones are checked on every step)
    need_s: float = 0.0  # seconds of verified movement this goal needs before it counts as done (0: one move)


@dataclass(frozen=True)
class Decision:
    kind: str  # move | tap | skip | stop
    action: str | None
    hold_s: float
    reason: str
    expect: str  # moved | cut | respawn | none


class Agent:
    def __init__(self, goals, *, skip_action=None, evade_after=2, max_evasions=16, max_alert_evasions=120, hold_s=0.4):
        if not goals:
            raise ValueError("agent needs at least one goal")
        self.goals = tuple(goals)
        self.skip_action = skip_action
        self.evade_after, self.max_evasions, self.hold_s = evade_after, max_evasions, hold_s
        self.max_alert_evasions, self.alert_evasions = max_alert_evasions, 0
        self.index = 0
        self.blocked = self.evasions = 0
        self.progress = 0.0  # verified movement seconds on the current goal
        self.stale_run = 0
        self.lift_s = 0.0  # seconds paced at the lift
        self.pace = 0
        self.pending: Decision | None = None
        self.last_goal_move: tuple[int, str] | None = None  # (step, move) of the last goal move before this frame
        self.prev_scene = None
        self.stopped: str | None = None
        self.score = 0.0
        self.log: list[dict] = []
        self.bad_moves: dict[int, dict[str, float]] = defaultdict(dict)  # step -> move -> penalty

    # -- learning -------------------------------------------------------------------------------
    def remember(self, failures):
        """Load scored failures from earlier runs: [(step, move, penalty), ...]."""
        for step, move, penalty in failures:
            self.bad_moves[step][move] = self.bad_moves[step].get(move, 0.0) + penalty

    def failures(self):
        return [(s, m, p) for s, moves in self.bad_moves.items() for m, p in moves.items()]

    def _ranked(self, moves):
        bad = self.bad_moves.get(self.index, {})
        return sorted(moves, key=lambda m: -bad.get(m, 0.0))  # penalties are negative: worst last

    def _score(self, what, **kw):
        self.score += SCORES[what]
        self.log.append({"step": self.index, "outcome": what, "score": SCORES[what], **kw})

    # -- one step -------------------------------------------------------------------------------
    def step(self, s: WorldState) -> Decision:
        if self.stopped:
            return Decision("stop", None, 0.0, self.stopped, "none")
        if s.scene == "alert" and self.prev_scene != "alert" and self.last_goal_move is not None:
            step, move = self.last_goal_move  # the alert is the cost of the move that walked into sight
            self.bad_moves[step][move] = self.bad_moves[step].get(move, 0.0) + SCORES["alert"]
            self.log.append({"step": step, "outcome": "alert_after", "score": SCORES["alert"], "sent": move})
            self.score += SCORES["alert"]
            self.last_goal_move = None
        if s.scene != "alert":
            self.alert_evasions = 0
        self.prev_scene = s.scene
        if self.pending is not None:
            if s.stale and self.stale_run < STALE_LIMIT and s.scene in ("play", "dock_spawn"):
                self.stale_run += 1  # a repeated capture shows nothing: keep the same move going
                return self.pending
            self.stale_run = 0
            self._verify(self.pending, s)
            self.pending = None
            if self.stopped:
                return Decision("stop", None, 0.0, self.stopped, "none")
        d = self._decide(s)
        self.pending = d if d.kind in ("move", "tap") else None
        return d

    @property
    def phase(self):
        return "lift" if self.index >= len(self.goals) else "route"

    def _stop(self, why):
        self.stopped = why
        return Decision("stop", None, 0.0, why, "none")

    def _decide(self, s):
        if s.scene == "continue":
            return Decision("tap", "START", 0.12, "Game Over: continue", "respawn")
        if self.phase == "lift" and s.scene in ("no_radar", "black"):
            return self._pace(s, "lift: keep Snake moving")
        if s.scene in ("no_radar", "black", "codec"):
            if self.skip_action:
                return Decision("skip", self.skip_action, 0.1, "cutscene or Codec: skip (tap, never hold)", "none")
            return Decision("skip", None, 0.0, "cutscene or Codec: no verified skip key yet", "none")
        if s.scene not in ("play", "dock_spawn", "alert"):
            return self._stop("unknown scene: " + s.scene)
        if self.phase == "lift":
            if self.lift_s >= LIFT_BUDGET_S:
                return self._stop("lift budget used up: no scene change seen")
            if s.scene == "alert":
                return self._evade(None, s, "alert at the lift: break line of sight")
            return self._pace(s, "lift: keep Snake moving")
        goal = self.goals[self.index]
        if s.scene == "alert":
            return self._evade(goal, s, "alert: break line of sight")
        if goal.action not in DIRV:
            return Decision("tap", goal.action, 0.15, goal.name, "none")
        watched = goal.action in s.cones  # live 2026-12-10: unflagged steps 10-11 walked straight into a cone
        if watched or self.blocked >= self.evade_after:
            return self._evade(goal, s, "goal lane watched" if watched else "goal lane blocked")
        self.last_goal_move = (self.index, goal.action)
        if goal.exit == "cut":
            return Decision("move", goal.action, goal.max_s, goal.name, "cut")
        left = goal.need_s - self.progress if goal.need_s else self.hold_s
        return Decision("move", goal.action, max(0.1, min(self.hold_s, left)), goal.name, goal.exit)

    def _pace(self, s, why):
        """Lift phase: short moves up and down the aisle, skipping watched lanes. Never a wait."""
        order = ("DPAD_DOWN", "DPAD_UP") if self.pace % 2 == 0 else ("DPAD_UP", "DPAD_DOWN")
        self.pace += 1
        lanes = [m for m in order + ("DPAD_LEFT", "DPAD_RIGHT") if m not in s.cones]
        if not lanes:
            return self._evade(None, s, "lift: every lane is watched")
        return Decision("move", lanes[0], 0.3, why, "pace")

    def _evade(self, goal, s, why):
        """Keep moving: sidestep away from the cone, never into one, and never stand still."""
        if s.scene == "alert":
            # An alert lasts as long as the guards keep looking: its budget is its own, and the lanes are tried
            # in turn (back out, then each side) so Snake never keeps pushing into one wall.
            self.alert_evasions += 1
            if self.alert_evasions > self.max_alert_evasions:
                return self._stop(why + ": alert outlasted the evasion budget")
            act = goal.action if goal else None
            lanes = (OPPOSITE.get(act, "DPAD_DOWN"),) + SIDES.get(act, tuple(DIRV))
            return Decision("move", lanes[(self.alert_evasions - 1) // 3 % len(lanes)], 0.4, why, "evade")
        self.evasions += 1
        if self.evasions > self.max_evasions:
            return self._stop(why + ": evasion budget used up")
        act = goal.action if goal else None
        lanes = SIDES.get(act, tuple(DIRV)) + (OPPOSITE.get(act, "DPAD_DOWN"),)
        if s.scene == "alert":
            # The radar shows no cones in an alert, so there is nothing to sidestep: back out the way we came.
            lanes = (OPPOSITE.get(act, "DPAD_DOWN"),) + lanes
        free = [m for m in self._ranked(lanes) if m not in s.cones]
        if not free:
            free = [m for m in self._ranked(tuple(DIRV)) if m not in s.cones]
        if not free:
            # Standing in a cone is worse than leaving it: back away from the goal, and let the budget end it.
            return Decision(
                "move", OPPOSITE.get(act, "DPAD_DOWN"), 0.25, why + ": every lane watched, retreating", "evade"
            )
        return Decision("move", free[0], 0.25, why, "evade")

    # -- verification ---------------------------------------------------------------------------
    @staticmethod
    def _spent(d, s):
        """Seconds the verified action ran. A hold cut short counts as run; a crawl's cap is not time spent."""
        if s.dt > 0:
            return min(d.hold_s, s.dt)
        return 0.0 if d.expect == "cut" else d.hold_s

    def _penalise(self, move, what):
        self.bad_moves[self.index][move] = self.bad_moves[self.index].get(move, 0.0) + SCORES[what]

    def _verify(self, d, s):
        sent = {"sent": d.action, "expect": d.expect}
        if s.scene == "continue" and d.expect != "respawn":
            self._penalise(d.action, "game_over")
            return self._score("game_over", **sent)
        if s.scene == "alert" and d.expect != "evade":
            self._penalise(d.action, "alert")
            return self._score("alert", **sent)
        if d.expect == "respawn":
            if s.scene == "dock_spawn":
                self.index = self.blocked = self.evasions = 0
                self.progress = self.lift_s = 0.0
                return self._score("progress", seen="respawn", **sent)
            return self._score("blocked", seen=s.scene, **sent)
        if d.expect == "evade":
            if s.motion >= MOVE_MOTION:
                self.blocked = 0  # detour worked: try the goal again
                return self._score("evaded", seen=round(s.motion, 4), **sent)
            self._penalise(d.action, "blocked")  # a wall: pick another lane next time
            return self._score("blocked", seen=round(s.motion, 4), **sent)
        if d.expect == "pace":
            self.lift_s += self._spent(d, s)
            return None  # pacing is not scored: the point is that Snake never stands still
        if d.expect == "none":
            return self._advance("tap (effect not checked)", **sent)
        goal = self.goals[self.index]
        if d.expect == "cut":
            if s.cut:
                return self._advance("cut", **sent)
            if s.motion >= MOVE_MOTION:
                self.progress += self._spent(d, s)
                if self.progress >= goal.max_s:
                    self._stop(f"no camera cut after {self.progress:.0f} s of crawling")
                return None  # still crawling: keep going until the camera cuts
        elif s.motion >= MOVE_MOTION:
            self.progress += self._spent(d, s)
            if self.progress + 1e-9 >= goal.need_s:
                return self._advance(round(s.motion, 4), **sent)
            return self._score("moved", seen=round(s.motion, 4), progress=round(self.progress, 2), **sent)
        self.blocked += 1
        return self._score("blocked", seen=round(s.motion, 4), **sent)

    def _advance(self, seen, **sent):
        self._score("progress", seen=seen, **sent)
        self.index += 1
        self.blocked = self.evasions = 0
        self.progress = 0.0


def goals_from_route(route, crawl_prefix="crawl"):
    """Turn the reviewed Dock route steps into goals with exit cues instead of fixed times."""
    goals = []
    for step in route:
        name = getattr(step, "name", None) or getattr(step, "label", "")
        action = step.action
        exit_cue = "cut" if name.lower().startswith(crawl_prefix) else ("done" if action not in DIRV else "moved")
        cap = 14.0 if exit_cue == "cut" else max(0.2, min(3.0, float(getattr(step, "goal_s", 1.0))))
        need = float(getattr(step, "goal_s", 1.0)) if exit_cue == "moved" else 0.0
        goals.append(Goal(name, action, exit_cue, cap, bool(getattr(step, "exposed", False)), need))
    return tuple(goals)


def replay(frames, agent, classify, motion):
    """Run the agent over recorded frames (no output). Returns [(state, decision)] for review."""
    out, previous = [], None
    for frame in frames:
        s = perceive(frame, previous, classify, motion)
        out.append((s, agent.step(s)))
        previous = frame
    return out
