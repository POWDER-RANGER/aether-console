"""Two-speed cognition for the native companion.

The fast layer already exists: the console's built-in brain answers one
frame with one move, reflex-style. This module is the slow layer that
wraps it. A Deliberator holds the player's goal as a stack of subgoals
(from prrex.supervisor.planner), asks a supervisor backend to decompose
the goal when it has no plan, serves the active subgoal's move plan one
move at a time, and - the part a reflex cannot do - REFLECTS after every
served move: it compares what the move was supposed to do (change the
screen, finish the subgoal) with what the next frame actually shows, and
asks for a new plan when the world disagrees twice in a row.

Nothing here touches a controller. The Deliberator only ever returns
move NAMES; the console validates every name against its own move set
and its Governor before anything reaches a pad, exactly as it does for
the built-in brain. Moves a plan names that are not in the known set are
dropped when the plan is loaded, and moves not on offer at serve time
are dropped rather than substituted.

Perception enters as a Percept: the newest frame plus the small set of
derived facts the planner reasons over (did the screen change, what the
last move was, what the audio guard reported, what memory advises). The
frame-diff fallback uses aether.perception's frame_change, the same
measure the stall detector uses.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from aether.perception.preprocess import frame_change
from aether.perception.world_state import Fact, WorldState

from ..backends.base import SupervisorOutput
from .planner import Planner

CHANGED = 0.01  # frame_change at or above this counts as "the screen changed" (stall detector's line)
NO_CHANGE_OK = {"wait"}  # moves that are not supposed to change the screen


@dataclass
class Percept:
    """One look at the world, as the planner consumes it."""

    image: object = None  # PIL Image of the game right now
    before: object = None  # PIL Image the last move was chosen from
    radar: object = None  # PIL Image of the radar/scope inset, when the console sends one
    screen_changed: bool | None = None  # None: work it out from the images
    see: str = ""  # what the fast layer said it saw on the previous move
    phase: str = ""
    notes: str = ""  # the player's own notes for this goal
    route: str = ""  # the player's planned route, when they gave one
    player: str = ""  # what the player did with their own hands since the last look
    audio: list = field(default_factory=list)  # audio guard cues since the last look
    memory_advice: str = ""  # bot_memory's line for a scene like this one
    lessons: list = field(default_factory=list)  # distilled lessons from earlier runs


class Deliberator:
    """Goal stack + move plans + reflection, over any SupervisorBackend."""

    def __init__(
        self,
        backend=None,
        known_moves=(),
        fail_limit: int = 2,
        min_assess_gap_s: float = 4.0,
        clock=time.monotonic,
        planner=None,
    ):
        self.backend = backend
        self.known_moves = set(known_moves)
        self.fail_limit = fail_limit
        self.min_assess_gap_s = min_assess_gap_s
        self.clock = clock
        # Cadence lives here (min_assess_gap_s + fail_limit); the stack itself
        # has no second throttle to starve a replan.
        self.planner = planner if planner is not None else Planner()
        self._lock = threading.RLock()  # deliberation runs on its own thread; looks on the player's
        self.ws = WorldState()
        self.goal = ""
        self.queue: deque = deque()  # move names still to serve for the active subgoal
        self.pending: str | None = None  # the last move served, awaiting its verdict
        self.fail_streak = 0  # consecutive served moves that changed nothing
        self.stuck = 0  # consecutive looks with no screen change at all
        self.history: deque = deque(maxlen=12)
        self.reflections: deque = deque(maxlen=12)
        self._hints: deque = deque(maxlen=20)
        self._last_assess = 0.0
        self._active_key: str | None = None  # text of the subgoal the queue belongs to

    # -- goal -------------------------------------------------------------
    def note_goal(self, goal: str) -> bool:
        """Adopt the player's goal. A changed goal retires the old plan."""
        goal = (goal or "").strip()
        if goal == self.goal:
            return False
        self.goal = goal
        self.planner.s.objective = goal
        self.planner.s.queue = []
        self.planner.s.active = None
        self.queue.clear()
        self._active_key = None
        self.planner.s.replan_requested = True
        self.history.append(f"goal: {goal or '(none)'}")
        return True

    def reset(self) -> None:
        """A grant ended: drop the plan and the pending verdict, keep the lessons."""
        self.planner.s.queue = []
        self.planner.s.active = None
        self.planner.s.replan_requested = False
        self.queue.clear()
        self._active_key = None
        self.pending = None
        self.fail_streak = 0

    # -- perception + reflection -------------------------------------------
    def observe(self, percept: Percept) -> dict:
        """Fold one look into the world state and judge the last served move."""
        changed = percept.screen_changed
        if changed is None and percept.before is not None and percept.image is not None:
            changed = frame_change(np.asarray(percept.before), np.asarray(percept.image)) >= CHANGED
        self.stuck = 0 if changed else self.stuck + 1
        now = time.monotonic()
        self.ws.set("screen_changed", Fact(bool(changed), 0.9, now, "frame_diff"))
        if percept.phase:
            fact = Fact(percept.phase, 0.8, now, "console")
            self.ws.phase = fact
            self.ws.set("phase", fact)
        if self.pending:
            self.ws.set("last_move", Fact(self.pending, 1.0, now, "plan"))
        self.ws.set("stuck", Fact(self.stuck, 0.9, now, "frame_diff"))
        if self.goal:
            self.ws.objective = Fact(self.goal, 1.0, now, "player")

        verdict = {"move": self.pending, "changed": changed, "failed": False, "subgoal_done": False}
        if self.pending is not None:
            expect_change = self.pending not in NO_CHANGE_OK
            if expect_change and changed is False:
                self.fail_streak += 1
                verdict["failed"] = True
                self.history.append(f"reflect: {self.pending} changed nothing ({self.fail_streak} in a row)")
                if self.fail_streak >= self.fail_limit and (self.queue or self.planner.s.active):
                    self.queue.clear()
                    self.planner.s.replan_requested = True
                    self._hint(
                        "stuck",
                        f"The plan through '{self._active_key or 'the current subgoal'}' is not changing the screen.",
                        f"{self.fail_streak} moves in a row left the frame unchanged.",
                        0.7,
                    )
            else:
                self.fail_streak = 0
            self.pending = None

        active_before = self.planner.s.active.text if self.planner.s.active else None
        noted = len(self.planner.s.history)
        self.planner.step(self.ws)
        active_after = self.planner.s.active.text if self.planner.s.active else None
        for entry in self.planner.s.history[noted:]:
            if entry.startswith("done: "):
                verdict["subgoal_done"] = True
                self._hint(
                    "progress",
                    f"Subgoal reached: {entry[6:]}",
                    "Its success check passed against the observed world.",
                    0.8,
                )
                self.history.append(f"reflect: subgoal done: {entry[6:]}")
            elif entry.startswith("timeout: "):
                self._hint(
                    "timeout",
                    f"Gave up on: {entry[9:]}",
                    "It ran past its time budget without its success check passing.",
                    0.6,
                )
                self.history.append(f"reflect: subgoal timed out: {entry[9:]}")
        if active_before and active_before != active_after:
            self.queue.clear()  # leftover plan moves belonged to the retired subgoal
            self._active_key = active_after
            if active_after:
                self._load_queue()
        self.reflections.append(verdict)
        return verdict

    # -- serving ------------------------------------------------------------
    def note_served(self, move: str) -> None:
        self.pending = move

    def next_move(self, offered) -> str | None:
        """The next planned move that is actually on offer, or None."""
        offered = set(offered)
        while self.queue:
            move = self.queue.popleft()
            if move in offered:
                return move
            self.history.append(f"plan: dropped {move} (not on offer)")
        return None

    def active_subgoal(self):
        return self.planner.s.active

    def want_plan(self) -> bool:
        if self.backend is None:
            return False
        if self.planner.s.replan_requested or self.planner.s.active is None:
            return True
        return self.planner.s.active is not None and self._active_key != self.planner.s.active.text

    # -- deliberation ---------------------------------------------------------
    def deliberate(self, percept: Percept, still_valid=None) -> SupervisorOutput | None:
        """Ask the supervisor for a plan. Synchronous; callers thread it.

        Returns None when throttled or backendless. A backend failure is
        re-raised as OSError for the caller to log; no plan is applied.
        still_valid, when given, is asked after the (slow) assessment: if it
        answers False - the grant ended while the supervisor was thinking -
        the plan is discarded rather than applied to a grant it predates.
        """
        if self.backend is None:
            return None
        with self._lock:
            now = self.clock()
            if now - self._last_assess < self.min_assess_gap_s:
                return None  # throttled: the reflex layer covers the wait, by design
            self._last_assess = now
            world = self._world_text(percept)
            goal, history = self.goal, list(self.history)
        rois = {}
        if percept.image is not None:
            rois["full"] = np.asarray(percept.image)
        if percept.before is not None:
            rois["before"] = np.asarray(percept.before)
        if percept.radar is not None:
            rois["radar"] = np.asarray(percept.radar)
        out = self.backend.assess(rois, world, goal, history)
        with self._lock:
            if still_valid is not None and not still_valid():
                self.history.append("plan: discarded (the grant ended while it was being made)")
                return out
            if self.planner.apply(out):
                self.planner.s.replan_requested = False
                self._active_key = self.planner.s.active.text if self.planner.s.active else None
                self._load_queue()
                self.history.append(
                    f"plan: {out.objective or self.goal} "
                    f"({len(self.planner.s.queue)} subgoals, confidence {out.confidence:.2f})"
                )
                if self.planner.s.active:
                    self._hint(
                        "plan",
                        f"Working on: {self.planner.s.active.text}",
                        out.explanation or "The supervisor proposed this subgoal.",
                        out.confidence,
                    )
            else:
                self.history.append(
                    f"plan: supervisor answer not used (confidence {out.confidence:.2f}, {len(out.subgoals)} subgoals)"
                )
        return out

    def _load_queue(self) -> None:
        self.queue.clear()
        active = self.planner.s.active
        if active is None:
            return
        for move in active.moves:
            if not self.known_moves or move in self.known_moves:
                self.queue.append(move)
            else:
                self.history.append(f"plan: dropped {move} (not a known move)")

    def _world_text(self, percept: Percept) -> str:
        parts = [self.ws.summary_text()]
        if percept.see:
            parts.append(f"Last look: {percept.see}")
        if percept.route:
            parts.append(f"Player's route: {percept.route}")
        if percept.notes:
            parts.append(f"Player's notes: {percept.notes}")
        if percept.player:
            parts.append(f"The player did, with their own hands: {percept.player}")
        for cue in percept.audio:
            parts.append(f"Audio: {cue}")
        if percept.memory_advice:
            parts.append(percept.memory_advice)
        for lesson in percept.lessons:
            parts.append(f"Lesson from an earlier run: {lesson}")
        active = self.planner.s.active
        if active:
            parts.append(f"Current subgoal: {active.text} ({len(self.queue)} planned moves left)")
        return "\n".join(part for part in parts if part)

    # -- reporting ------------------------------------------------------------
    def _hint(self, kind: str, text: str, why: str, confidence: float) -> None:
        self._hints.append(
            {"kind": kind, "text": text, "why": why, "confidence": round(float(confidence), 2), "t": self.clock()}
        )

    def hints(self) -> list:
        return list(self._hints)

    def status(self) -> dict:
        active = self.planner.s.active
        return {
            "goal": self.goal,
            "objective": self.planner.s.objective,
            "active_subgoal": active.text if active else "",
            "queued_subgoals": [s.text for s in self.planner.s.queue],
            "planned_moves_left": len(self.queue),
            "fail_streak": self.fail_streak,
            "stuck": self.stuck,
            "want_plan": self.want_plan(),
        }
