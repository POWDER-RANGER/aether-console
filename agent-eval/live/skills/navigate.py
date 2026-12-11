"""Navigation skills: walk_trail (wraps trail.Nav), goto_point (generic) and flee_along_crumbs (retreat). Pure.

All three move by exact position (telemetry or world state), one bounded Move per frame, and never return a
standing-still move. Axes: UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x.
"""

from __future__ import annotations

import math
from collections import deque

from telemetry import GameState
from trail import CRUMB_REACH, MOVE_MIN, O2_PANIC, REACH, TELEPORT, Nav, _big_axis, _buttons

from skills.base import (
    Context,
    Move,
    Skill,
    alert_level,
    life_frac,
    oxygen,
    pos2d,
    register,
    stage_of,
)

OPPOSITE = {"DPAD_UP": "DPAD_DOWN", "DPAD_DOWN": "DPAD_UP", "DPAD_LEFT": "DPAD_RIGHT", "DPAD_RIGHT": "DPAD_LEFT"}
SIDES = {
    "DPAD_UP": ("DPAD_LEFT", "DPAD_RIGHT"),
    "DPAD_DOWN": ("DPAD_LEFT", "DPAD_RIGHT"),
    "DPAD_LEFT": ("DPAD_UP", "DPAD_DOWN"),
    "DPAD_RIGHT": ("DPAD_UP", "DPAD_DOWN"),
}


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def game_state_for(ctx: Context):
    """The telemetry GameState for this frame; built from the world state when telemetry is absent. None if neither
    has a position."""
    if ctx.gs is not None:
        return ctx.gs
    w = ctx.world
    p = getattr(w, "player_xyz", None) if w is not None else None
    if p is None or len(p) < 3 or p[0] is None or p[2] is None:
        return None
    raw = {}
    if isinstance(getattr(w, "o2", None), (int, float)):
        raw["o2"] = w.o2
    stance = getattr(getattr(w, "inventory", None), "stance", None)
    if isinstance(stance, int):
        raw["stance"] = stance
    return GameState(
        getattr(w, "t", ctx.now),
        stage=getattr(w, "stage", None),
        x=p[0],
        y=p[1],
        z=p[2],
        life=getattr(w, "life", None),
        max_life=getattr(w, "max_life", None),
        alert=getattr(w, "alert", None),
        raw=raw,
    )


def _danger(ctx: Context, life_crit: float, o2_low: float) -> bool:
    lf = life_frac(ctx)
    o2 = oxygen(ctx)
    return alert_level(ctx) >= 2 or (lf is not None and lf < life_crit) or (o2 is not None and o2 < o2_low)


# -- walk_trail -------------------------------------------------------------------------------------------------------
@register
class WalkTrail(Skill):
    name = "walk_trail"
    evidence = "UNVERIFIED"
    terminal = True  # a "done" Move means the stage changed: the run's goal
    annotation = {
        "summary": "Follow a recorded waypoint trail by exact position, one bounded move per frame (wraps trail.Nav).",
        "when": "Telemetry or world state gives a position and the stage matches the trail's stage; no cutscene or "
        "Codec label is up.",
        "inputs": "position (x, z), stage, alert, oxygen (raw o2) and stance from the GameState; params.points "
        "[{x, z, crawl}], params.stage.",
        "outputs": "Move move / tap (crouch or stand) / done (stage changed) / stop (blocked, hunted too often, "
        "no reading).",
        "risks": "Trail built from one human run; a guard that moved can still see the player; Nav gives up after "
        "repeated retreats at the same spot; pre-emption by the Brain can interrupt a planned low-oxygen crawl "
        "unless exempted (this skill exempts oxygen inside the crawl window).",
        "source": "agent-eval/live/trail.py (Nav), game-packs/mgs1/dock-trail.json",
        "verified_by": "SYNTHETIC tests only: trail.Nav in tests/agent_eval/test_trail.py, this wrapper in "
        "tests/agent_eval/test_skills_base.py. Not checked against a live run by this skill.",
    }
    DEFAULTS = {"points": [], "stage": "s00a", "blocked_labels": ["black", "continue", "codec"]}

    def reset(self):
        self.nav = Nav(self.params["points"], self.params["stage"]) if self.params["points"] else None

    def ready(self, ctx):
        if self.nav is None or ctx.label in self.params["blocked_labels"]:
            return False
        gs = game_state_for(ctx)
        if gs is None or gs.pos() is None:
            return False
        # A stage change stays "ready" on purpose: Nav.step answers it with the terminal "done" Move, which the Brain
        # passes through as the run's end. (Returning False here made that path unreachable.)
        return True

    def step(self, ctx):
        if self.nav is None:
            return Move("stop", why="walk_trail: no trail points")
        return self.nav.step(game_state_for(ctx))

    def done(self, ctx):
        s = stage_of(ctx)
        return bool(self.nav is not None and s and s != self.nav.stage)

    def undo_tap(self):
        """The runner calls this when a crouch/stand tap was refused (see trail.Nav.undo_tap)."""
        if self.nav is not None:
            self.nav.undo_tap()

    def preempt_exempt(self, ctx, reason):
        if reason != "oxygen" or self.nav is None:
            return False
        return bool(self.nav.in_crawl(game_state_for(ctx)))


# -- goto_point -------------------------------------------------------------------------------------------------------
@register
class GotoPoint(Skill):
    name = "goto_point"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Walk to one world point (x, z) with the same slide / detour / back-off handling as the trail "
        "navigator (a single-waypoint trail.Nav).",
        "when": "A target is set (params x, z or set_target) and the player is not within `reach` of it yet.",
        "inputs": "position (x, z); params x, z, reach (default trail.REACH = 450 units). `reach` is only the "
        "arrival check for ready()/done(); the inner Nav always approaches with trail.REACH, so a reach below about "
        "150 is not meaningfully supported.",
        "outputs": "Move move; done() becomes true inside `reach` or when the stage changes.",
        "risks": "No map knowledge: walls are found only by being stuck, so a long route needs walk_trail instead; "
        "units and axis directions come from earlier live logs.",
        "source": "agent-eval/live/trail.py (Nav)",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_base.py); not run in the live game.",
    }
    DEFAULTS = {"x": None, "z": None, "reach": REACH, "blocked_labels": ["black", "continue", "codec"]}

    def reset(self):
        self.nav = None
        self._stage = None
        self.target = (
            None
            if self.params["x"] is None or self.params["z"] is None
            else (
                self.params["x"],
                self.params["z"],
            )
        )

    def set_target(self, x, z):
        """Point the skill somewhere new (clears its navigator state)."""
        self.params["x"], self.params["z"] = x, z
        self.reset()

    def _arrived(self, ctx):
        p = pos2d(ctx)
        return self.target is not None and p is not None and _dist(p, self.target) < self.params["reach"]

    def ready(self, ctx):
        return (
            self.target is not None
            and pos2d(ctx) is not None
            and ctx.label not in self.params["blocked_labels"]
            and not self._arrived(ctx)
        )

    def done(self, ctx):
        s = stage_of(ctx)
        changed = bool(self._stage and s and s != self._stage)
        return self.target is None or self._arrived(ctx) or changed

    def step(self, ctx):
        gs = game_state_for(ctx)
        if gs is None or gs.pos() is None or self.target is None:
            return Move("stop", why="goto_point: no position or no target")
        if self.nav is None:
            self.nav = Nav([{"x": self.target[0], "z": self.target[1]}], "")
        if self._stage is None and gs.stage:
            self._stage = gs.stage
            self.nav.stage = gs.stage
        mv = self.nav.step(gs)
        if mv.kind == "done":  # stage change: this skill is finished, not the run
            return Move("done", frozenset(), 0.0, "goto_point: stage changed, finished")
        return mv


# -- flee_along_crumbs ------------------------------------------------------------------------------------------------
@register
class FleeAlongCrumbs(Skill):
    name = "flee_along_crumbs"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Retreat: back out along the positions walked while the player was safe; with no crumbs left, "
        "move away from the nearest known enemy, else reverse the heading walked before the danger. Never stands still.",
        "when": "Danger: alert evasion/alert (2 or 3), life below life_crit of max, or oxygen below o2_low; and at "
        "least one crumb, a known enemy or a previous heading exists.",
        "inputs": "position (x, z) every frame (observe); alert, life/max_life, oxygen; world.enemies (x, z) when "
        "present.",
        "outputs": "Move move toward the newest crumb outside crumb_reach (stuck: slides sideways). done() once the "
        "danger reading has cleared.",
        "risks": "Crumbs are only a guess of 'known clear'; backing into a patrol, a dead end or a door is possible; "
        "retreating does not by itself make the game drop the alert; speeds and distances are unmeasured.",
        "source": "agent-eval/live/trail.py (retreat branch of Nav.step), same constants",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_base.py); not run in the live game.",
    }
    DEFAULTS = {
        "crumb_spacing": 200,
        "max_crumbs": 60,
        "crumb_reach": CRUMB_REACH,
        "life_crit": 0.25,
        "o2_low": O2_PANIC,
        "hold_s": 0.3,
    }

    def reset(self):
        self.crumbs = deque(maxlen=int(self.params["max_crumbs"]))
        self.last_buttons = None  # the heading this skill itself last moved on
        self.heading = None  # the dominant direction of travel seen while safe (set by observe)
        self._prev_pos = None
        self.hist = deque(maxlen=4)
        self.stuck = 0
        self.slide = 0

    def observe(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return
        if self.crumbs and _dist(p, self.crumbs[-1]) > TELEPORT:  # respawn / door / cutscene: old crumbs are not clear
            self.crumbs.clear()
        if _danger(ctx, self.params["life_crit"], self.params["o2_low"]):
            self._prev_pos = p
            return  # only positions walked while safe count as known clear
        if self._prev_pos is not None and _dist(p, self._prev_pos) >= MOVE_MIN:
            self.heading = _big_axis(p[0] - self._prev_pos[0], p[1] - self._prev_pos[1])
        self._prev_pos = p
        if not self.crumbs or _dist(p, self.crumbs[-1]) >= self.params["crumb_spacing"]:
            self.crumbs.append(p)

    def on_enter(self, ctx):
        self.hist.clear()
        self.stuck = 0

    def _enemy_xz(self, ctx):
        w = ctx.world
        p = pos2d(ctx)
        best = None
        for e in getattr(w, "enemies", ()) or ():
            if getattr(e, "x", None) is None or getattr(e, "z", None) is None:
                continue
            d = _dist(p, (e.x, e.z))
            if best is None or d < best[0]:
                best = (d, (e.x, e.z))
        return None if best is None else best[1]

    def ready(self, ctx):
        if pos2d(ctx) is None or not _danger(ctx, self.params["life_crit"], self.params["o2_low"]):
            return False
        return (
            bool(self.crumbs)
            or self.last_buttons is not None
            or self.heading is not None
            or self._enemy_xz(ctx) is not None
        )

    def done(self, ctx):
        return not _danger(ctx, self.params["life_crit"], self.params["o2_low"])

    def _slide(self, buttons):
        btn = sorted(buttons)[0]
        self.slide += 1
        return frozenset({SIDES[btn][self.slide % 2]})

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="flee_along_crumbs: no position reading")
        self.hist.append(p)
        if len(self.hist) >= 3 and _dist(self.hist[0], p) < MOVE_MIN:
            self.stuck += 1
        else:
            self.stuck = 0
        # A step can be longer than the crumb spacing: drop every crumb from the earliest one now within reach on, so
        # a crumb passed in the same step is not walked back to.
        near = [i for i, c in enumerate(self.crumbs) if _dist(p, c) < self.params["crumb_reach"]]
        if near:
            while len(self.crumbs) > near[0]:
                self.crumbs.pop()
        hold = self.params["hold_s"]
        if self.crumbs:
            c = self.crumbs[-1]
            b = _buttons(c[0] - p[0], c[1] - p[1])
            why = "retreat along crumbs"
        else:
            e = self._enemy_xz(ctx)
            if e is not None:
                b = _buttons(p[0] - e[0], p[1] - e[1])
                why = "retreat: away from the nearest enemy"
            elif self.last_buttons is not None:  # out of crumbs: keep going the way the retreat was already heading
                b = self.last_buttons
                why = "retreat: crumbs used up, keep the retreat heading"
            elif self.heading is not None:
                b = frozenset({OPPOSITE[self.heading]})
                why = "retreat: reverse the heading walked before the danger"
            else:
                return Move("stop", why="flee_along_crumbs: no crumbs, enemies or heading to retreat by")
        if self.stuck >= 2:
            b = self._slide(b)
            why += " (sliding past an obstacle)"
        self.last_buttons = b
        return Move("move", b, hold, why)


__all__ = ["FleeAlongCrumbs", "GotoPoint", "WalkTrail", "game_state_for"]
