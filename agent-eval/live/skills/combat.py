"""Combat skills for profile mgs1: approach, punch combo, grab / choke, throw, hold-up, pistol shot, wall knock, and the
engage selector. Pure: no key sends, no clock reads (time is `Context.now`), no file or process I/O. The only file
read is the explicit `load_params()` helper, which a runner or test calls once.

The owner's "CQC" is the attack sequence plus the throw; the game has no CQC system as such (see
engineering/COMBAT-SKILLS.md). Every number is a parameter from game-packs/mgs1/combat-params.json and every one is
UNVERIFIED (or PARTIALLY VERIFIED where a recording measured it) until the live calibration session in that document.

Conventions (shared with world_state): positions int16 x, y, z with x and z horizontal; UP = -z, DOWN = +z, LEFT = -x,
RIGHT = +x; yaw int16 with 4096 per turn, yaw 0 = facing +z, 1024 = facing +x; bearings are degrees with the same zero.

Contract of every skill here: ready(ctx) is exact and side-effect free; step(ctx) returns one bounded Move per frame
(move / tap with real buttons, a validated combo, a short settle wait, or done) and never a standing-still move;
every skill aborts (Move "done", `finish_reason` set, `success` False) on: a cutscene/Codec frame, no readable world,
own life below the floor, the player being hit, the alert level reaching `abort_alert`, a timeout, the target gone or
down, and its own special cases (no ammo, no wall, ...). Controller output exists only in the live runners.
"""

from __future__ import annotations

import heapq
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from world_state import WEAPON_NAMES, angle_diff_deg, bearing_deg, dist2d, facing_error_deg, yaw_to_deg

from skills.base import Context, Move, Skill, Step, alert_level, combo, life_frac, pos2d, register, wait

PARAMS_PATH = Path(__file__).resolve().parents[3] / "game-packs" / "mgs1" / "combat-params.json"

UP, DOWN, LEFT, RIGHT = "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"
_S = math.sqrt(0.5)
# (buttons, unit vector (dx, dz)); UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x
DIRS = (
    (frozenset({UP}), (0.0, -1.0)),
    (frozenset({DOWN}), (0.0, 1.0)),
    (frozenset({LEFT}), (-1.0, 0.0)),
    (frozenset({RIGHT}), (1.0, 0.0)),
    (frozenset({UP, LEFT}), (-_S, -_S)),
    (frozenset({UP, RIGHT}), (_S, -_S)),
    (frozenset({DOWN, LEFT}), (-_S, _S)),
    (frozenset({DOWN, RIGHT}), (_S, _S)),
)
# weapon ids come from world_state.WEAPON_NAMES by slot (0 = the pistol, 1 = the rifle); the skills never hold the
# in-game weapon strings themselves, so params carry `weapon_slots` (indices), not names
PISTOL_SLOTS = (0,)
FIREARM_SLOTS = (0, 1)
WALL_STATUS_BIT = 0x10000  # research: "wall" bit of the player status word (world_state names it "caution"; conflict)

RING_POINTS = 16

COMMON = {
    "life_floor_frac": 0.25,
    "own_hit_drop": 1,
    "step_hold_s": 0.25,
    "step_len": 500.0,
    "stuck_min_move": 40.0,
    "stuck_limit": 8,
    "aware_threshold": 0,
    "blocked_labels": ["black", "continue", "codec"],
    "weapon_button": "WEST",
    "action_button": "EAST",
}


# -- params file -----------------------------------------------------------------------------------------------------
def load_param_table(path=None) -> dict:
    """The raw JSON table: {section: {param: {value, unit, source, evidence, experiment}}} (does file I/O)."""
    with open(path or PARAMS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_params(path=None) -> dict:
    """{skill_name: {param: value}} for every combat skill (the "common" section is merged under each skill's own),
    plus "engage_selector". Does file I/O: call once from a runner or test, then pass the dict to the constructors."""
    raw = load_param_table(path)
    common = {k: v["value"] for k, v in raw.get("common", {}).items()}
    out = {}
    for sec, params in raw.items():
        if sec.startswith("_") or sec == "common" or not isinstance(params, dict):
            continue
        vals = {k: v["value"] for k, v in params.items()}
        out[sec] = vals if sec == "engage_selector" else {**common, **vals}
    return out


def build_skills(table: dict | None = None) -> dict:
    """Fresh instances of every combat skill, parameters from `table` (a load_params() result) or the code defaults."""
    table = table or {}
    return {n: cls(table.get(n)) for n, cls in COMBAT_SKILLS.items()}


# -- geometry (pure) -------------------------------------------------------------------------------------------------
def forward_vec(yaw):
    """Unit (dx, dz) of a yaw (int16, 4096 per turn; 0 = +z, 1024 = +x), or None."""
    deg = yaw_to_deg(yaw)
    if deg is None or not _finite(deg):
        return None
    r = math.radians(deg)
    return (math.sin(r), math.cos(r))


def behind_point(enemy, dist):
    """The point `dist` units straight behind the enemy (opposite its facing), or None if its yaw is unknown."""
    f = forward_vec(enemy.yaw)
    if f is None or enemy.x is None or enemy.z is None:
        return None
    return (enemy.x - f[0] * dist, enemy.z - f[1] * dist)


def back_angle_deg(enemy, point):
    """Where `point` lies around the enemy: 0 = directly behind it, +-90 = beside it, 180 = directly in front.
    Unsigned use: abs(). None when the enemy's yaw or a position is unknown."""
    b = bearing_deg((enemy.x, enemy.z), point) if enemy.x is not None and enemy.z is not None else None
    ey = yaw_to_deg(enemy.yaw)
    if not _finite(b) or not _finite(ey):
        return None
    return angle_diff_deg(b, ey + 180.0)


def front_angle_deg(enemy, point):
    """Angle of `point` off the centre of the enemy's view (0 = dead ahead of it), (-180, 180]. None if unknown."""
    b = bearing_deg((enemy.x, enemy.z), point) if enemy.x is not None and enemy.z is not None else None
    ey = yaw_to_deg(enemy.yaw)
    if not _finite(b) or not _finite(ey):
        return None
    return angle_diff_deg(b, ey)


def cone_depth(enemy, point, half_deg, range_, margin_deg=0.0, range_margin=0.0):
    """0 when `point` is outside the enemy's view cone (widened by the margins), else 0..1 (1 = dead centre, near)."""
    a = front_angle_deg(enemy, point)
    r = dist2d((enemy.x, enemy.z), point)
    if a is None or r is None:
        return 0.0
    lim = half_deg + margin_deg
    rng = (range_ + range_margin) if range_ else 0.0
    if abs(a) >= lim or r > rng:
        return 0.0
    return max(0.05, 1.0 - abs(a) / lim)


def dpad_toward(dx, dz, ratio=0.5):
    """Buttons that move along (dx, dz): the bigger axis, plus the other when it is at least `ratio` of it. Never
    empty (a zero vector gives DOWN, a placeholder that still moves)."""
    if not (_finite(dx) and _finite(dz)):
        return frozenset({DOWN})
    ax, az = abs(dx), abs(dz)
    if ax == 0 and az == 0:
        return frozenset({DOWN})
    if ax >= az:
        b = {RIGHT if dx > 0 else LEFT}
        if az >= ratio * ax:
            b.add(DOWN if dz > 0 else UP)
    else:
        b = {DOWN if dz > 0 else UP}
        if ax >= ratio * az:
            b.add(RIGHT if dx > 0 else LEFT)
    return frozenset(b)


def cardinal_toward(dx, dz):
    """One d-pad button for the bigger axis of (dx, dz)."""
    if not (_finite(dx) and _finite(dz)) or (dx == 0 and dz == 0):
        return DOWN
    if abs(dx) >= abs(dz):
        return RIGHT if dx > 0 else LEFT
    return DOWN if dz > 0 else UP


def _enemy_range(e, default):
    v = getattr(e, "vision_len", None)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else float(default)


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _weapon_ids(slots):
    """The in-game weapon ids for a list of slot indices into world_state.WEAPON_NAMES (bad indices are ignored)."""
    return tuple(WEAPON_NAMES[i] for i in slots if isinstance(i, int) and 0 <= i < len(WEAPON_NAMES))


# -- shared base -----------------------------------------------------------------------------------------------------
class CombatSkill(Skill):
    """Common machinery (not registered). Subclasses set name / annotation / DEFAULTS and implement `_ready_target`
    and `_act`; `_abort_extra` adds skill-specific abort reasons."""

    terminal = False
    ALERT_ABORT = 99  # default for params["abort_alert"]
    NEEDS_TARGET = True

    def reset(self):
        self._want_id = None
        self._tid = None
        self._t0 = None
        self._life_ref = None
        self._steps = 0
        self._finished = None
        self.finish_reason = None
        self.success = False
        self._last_pos = None
        self._stuck = 0
        self._last_dir = None
        self._phase = "start"
        self._counters = {}
        self._acted = False  # True once the skill's attack input has been issued
        self._path = None  # approach_target: cached waypoints around the view cones
        self._path_sig = None
        self._path_age = 0

    # -- target ----------------------------------------------------------------------------------------------------
    def set_target(self, enemy_id) -> None:
        """Prefer this guard id (None = nearest eligible)."""
        self._want_id = enemy_id

    def _eligible(self, ctx):
        """Guards with a known position that are not known to be down (life 0)."""
        w = ctx.world
        out = []
        for e in getattr(w, "enemies", ()) or ():
            if getattr(e, "kind", "guard") not in ("guard", "zako") or e.x is None or e.z is None:
                continue
            if e.life is not None and e.life <= 0:
                continue
            out.append(e)
        return out

    def dist_to(self, ctx, e):
        p = pos2d(ctx)
        d = dist2d(p, (e.x, e.z)) if p is not None else None
        return d if d is not None else e.dist

    def _nearest(self, ctx, pred=None):
        best, bd = None, None
        for e in self._eligible(ctx):
            if pred is not None and not pred(e):
                continue
            d = self.dist_to(ctx, e)
            if d is not None and (bd is None or d < bd):
                best, bd = e, d
        return best

    def _aware(self, e) -> bool:
        a = e.alert
        return isinstance(a, (int, float)) and a > self.params["aware_threshold"]

    def _target(self, ctx, fresh=False):
        """The sticky target: the chosen id while it exists, else the best eligible guard. `fresh` ignores the run's
        locked id (ready() of a finished skill must not look at the previous episode's guard)."""
        want = self._want_id if fresh or self._tid is None else self._tid
        if want is not None:
            e = ctx.world.enemy_by_id(want) if ctx.world is not None else None
            return e if (e is not None and e.x is not None and e.z is not None) else None
        return self._pick(ctx)

    def _pick(self, ctx):
        return self._nearest(ctx)

    # -- readings --------------------------------------------------------------------------------------------------
    def _life(self, ctx):
        for src in (ctx.world, ctx.gs):
            v = getattr(src, "life", None) if src is not None else None
            if _finite(v):
                return v
        return None

    def _inv(self, ctx):
        return getattr(ctx.world, "inventory", None) if ctx.world is not None else None

    def _weapon(self, ctx):
        inv = self._inv(ctx)
        return getattr(inv, "weapon", None) if inv is not None else None

    def _facing_err(self, ctx, e):
        w = ctx.world
        p = pos2d(ctx)
        if w is None or p is None or w.player_yaw is None:
            return None
        return facing_error_deg(w.player_yaw, bearing_deg(p, (e.x, e.z)))

    def _blocked_frame(self, ctx) -> bool:
        return ctx.label in self.params["blocked_labels"]

    def _basics_ok(self, ctx) -> bool:
        """Play frame, a readable world with the player's position, own life above the floor, alert below abort."""
        if self._blocked_frame(ctx) or ctx.world is None or pos2d(ctx) is None:
            return False
        lf = life_frac(ctx)
        if lf is not None and lf < self.params["life_floor_frac"]:
            return False
        return alert_level(ctx) < self.params.get("abort_alert", self.ALERT_ABORT)

    # -- contract --------------------------------------------------------------------------------------------------
    def ready(self, ctx: Context) -> bool:
        # a finished skill is ready again: finished state only drives done(); the next on_enter() / step() restarts
        if not self._basics_ok(ctx):
            return False
        if not self.NEEDS_TARGET:
            return self._ready_extra(ctx, None)
        e = self._target(ctx, fresh=self._finished is not None)
        return e is not None and (e.life is None or e.life > 0) and self._ready_extra(ctx, e)

    def _ready_extra(self, ctx, e) -> bool:  # pragma: no cover - overridden
        return True

    def done(self, ctx: Context) -> bool:
        return self._finished is not None

    def _restart(self):
        want = self._want_id
        self.reset()
        self._want_id = want

    def on_enter(self, ctx):
        """Every entry is a new run: clear the run state and start the duration clock now."""
        self._restart()
        self._t0 = ctx.now

    def on_exit(self, ctx):
        """A run cut short (the Brain pre-empted it, e.g. oxygen) must not resume stale: drop its run state. A
        finished run keeps finish_reason / success for the caller to read; the next entry restarts it."""
        if self._finished is None:
            self._restart()

    def step(self, ctx: Context) -> Move:
        if self._finished is not None:  # every finish is delivered at once, so a new step() is a new episode
            self._restart()
        if self._t0 is None:
            self._t0 = ctx.now
        self._steps += 1
        e = self._target(ctx) if self.NEEDS_TARGET else None
        why = self._abort(ctx, e)
        if why:
            # the guard going down after our attack input is the goal, not a failure
            return self._finish(why, self._acted and why in ("target_down", "target_gone"))
        if e is not None and self._tid is None:
            self._tid = e.id
        return self._act(ctx, e)

    def _abort(self, ctx, e):
        p = self.params
        if self._blocked_frame(ctx):
            return "non_play_frame"
        if ctx.world is None or pos2d(ctx) is None:
            return "no_world"
        lf = life_frac(ctx)
        if lf is not None and lf < p["life_floor_frac"]:
            return "own_life_low"
        life = self._life(ctx)
        hit = self._life_ref is not None and life is not None and life <= self._life_ref - p["own_hit_drop"]
        if life is not None:
            self._life_ref = life
        if hit:
            return "player_hit"
        if alert_level(ctx) >= p.get("abort_alert", self.ALERT_ABORT):
            return "alert_escalated"
        if ctx.now - self._t0 > p["max_duration_s"]:
            return "timeout"
        if self.NEEDS_TARGET:
            if e is None:
                return "target_gone" if self._tid is not None else "no_target"
            if e.life is not None and e.life <= 0:
                return "target_down"
        return self._abort_extra(ctx, e)

    def _abort_extra(self, ctx, e):
        return None

    def _finish(self, reason, ok) -> Move:
        self._finished = reason
        self.finish_reason = reason
        self.success = bool(ok)
        return Move("done", why=f"{self.name}: {'ok' if ok else 'abort'} {reason}")

    def _act(self, ctx, e) -> Move:  # pragma: no cover - overridden
        raise NotImplementedError

    # -- movement helpers ------------------------------------------------------------------------------------------
    def _moved_enough(self, ctx) -> bool:
        """Stuck detection across consecutive movement steps. True while the player is making progress."""
        p = pos2d(ctx)
        if self._last_pos is not None and p is not None:
            moved = dist2d(p, self._last_pos)
            self._stuck = self._stuck + 1 if (moved is not None and moved < self.params["stuck_min_move"]) else 0
        self._last_pos = p
        return self._stuck < self.params["stuck_limit"]

    def _count(self, key) -> int:
        self._counters[key] = self._counters.get(key, 0) + 1
        return self._counters[key]

    def _walk(self, ctx, e, why, goal=None) -> Move:
        """One step straight toward `goal` (default the target). Aborts when stuck."""
        if not self._moved_enough(ctx):
            return self._finish("blocked", False)
        p = pos2d(ctx)
        g = goal if goal is not None else (e.x, e.z)
        return Move("move", dpad_toward(g[0] - p[0], g[1] - p[1]), self.params["step_hold_s"], why)

    def _turn(self, ctx, e, why) -> Move:
        """A short press toward the target: the d-pad both turns the character and nudges it."""
        p = pos2d(ctx)
        h = self.params.get("turn_hold_s", 0.1)
        return Move("move", frozenset({cardinal_toward(e.x - p[0], e.z - p[1])}), h, why)

    def _retreat(self, ctx, e, why) -> Move:
        p = pos2d(ctx)
        away = (p[0] - e.x, p[1] - e.z) if e is not None else (0.0, 1.0)
        return Move("move", dpad_toward(away[0], away[1]), self.params["step_hold_s"], why)


# -- approach_target -------------------------------------------------------------------------------------------------
@register
class ApproachTarget(CombatSkill):
    name = "approach_target"
    evidence = "UNVERIFIED"
    ALERT_ABORT = 2
    annotation = {
        "summary": "Close the distance to a chosen guard that has not noticed the player, along a path that keeps "
        "outside every known guard's view cone and ends behind the target (within choke range).",
        "when": "A guard with a known position and facing is farther than arrive_dist (or not yet behind); the guard "
        "and the global alert are clear; own life above the floor; a play frame.",
        "inputs": "world.enemies (x, z, yaw, alert, life, vision_len), player position, alert, life; params "
        "vision_half_angle_deg, vision_range, arrive_dist, behind_dist. Output buttons: DPAD_UP/DOWN/LEFT/RIGHT.",
        "outputs": "Move move (one of 8 d-pad directions, step_hold_s) per frame; done when arrived behind the guard "
        "or on any abort (alerted, timeout, blocked, life low, target gone).",
        "risks": "Guard view range and angle are decompilation values, not seen live; walls are unknown so a blocked "
        "path ends in `blocked`; other guards without a readable yaw are not avoided; a guard that turns around "
        "can notice the player before the skill reacts (then it aborts `target_alerted`).",
        "source": "r1-combat/summary.md (vision half-angle 45 deg, choke box), world_state.enemy_facing_error_deg, "
        "game-packs/mgs1/combat-params.json",
        "verified_by": "Live experiment A1: with one idle guard, run approach_target 10 times from 6 start bearings; "
        "log per step the guard's alert counter, the player's angle inside the guard's cone and the distance. Promote "
        "vision_range / half angle when the alert counter never rises while the planner stayed outside the cone and "
        "rises when forced inside it; promote arrive_dist when grab_hold succeeds from that spot.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 40.0,
        "abort_alert": 2,
        "max_steps": 160,
        "ring_min": 1200.0,
        "sample_step": 300.0,
        "replan_steps": 6,
        "wp_reach": 400.0,
        "no_path_limit": 2,
        "vision_half_angle_deg": 45.0,
        "vision_range": 5000.0,
        "cone_margin_deg": 10.0,
        "range_margin": 300.0,
        "cone_penalty": 6000.0,
        "switch_penalty": 40.0,
        "behind_dist": 400.0,
        "arrive_dist": 700.0,
        "arrive_back_deg": 75.0,
        "approach_max_dist": 9000.0,
    }

    def _pick(self, ctx):
        return self._nearest(ctx, lambda e: not self._aware(e) and e.yaw is not None)

    def _arrived(self, ctx, e) -> bool:
        p = pos2d(ctx)
        d = self.dist_to(ctx, e)
        ba = back_angle_deg(e, p)
        return (
            d is not None
            and ba is not None
            and d <= self.params["arrive_dist"]
            and abs(ba) <= self.params["arrive_back_deg"]
        )

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        return (
            e.yaw is not None
            and not self._aware(e)
            and d is not None
            and d <= self.params["approach_max_dist"]
            and not self._arrived(ctx, e)
        )

    def _abort_extra(self, ctx, e):
        if e.yaw is None:
            return "no_yaw"
        if self._aware(e):
            return "target_alerted"
        if self._steps > self.params["max_steps"]:
            return "step_limit"
        return None

    def cones(self, ctx):
        """[(guard, view range)] for every guard with a known facing."""
        p = self.params
        return [(g, _enemy_range(g, p["vision_range"])) for g in self._eligible(ctx) if g.yaw is not None]

    def cone_cost(self, point, cones) -> float:
        """Penalty of standing at `point`: summed over every guard's view cone (0 = unseen)."""
        p = self.params
        total = 0.0
        for g, rng in cones:
            depth = cone_depth(g, point, p["vision_half_angle_deg"], rng, p["cone_margin_deg"], p["range_margin"])
            if depth > 0:
                total += p["cone_penalty"] * (0.5 + 0.5 * depth)
        return total

    def plan(self, ctx, goal, cones):
        """The best of the 8 d-pad directions: nearest to `goal` after one step, minus cone penalties."""
        p = self.params
        pos = pos2d(ctx)
        best = None
        for buttons, (ux, uz) in DIRS:
            pred = (pos[0] + ux * p["step_len"], pos[1] + uz * p["step_len"])
            cost = math.hypot(pred[0] - goal[0], pred[1] - goal[1]) + self.cone_cost(pred, cones)
            if self._last_dir is not None and buttons != self._last_dir:
                cost += p["switch_penalty"]
            if best is None or cost < best[0]:
                best = (cost, buttons)
        return best[1]

    def _free(self, a, b, cones, skip_first=False) -> bool:
        """True when the straight segment a-b stays outside every (widened) view cone, sampled every sample_step."""
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(d / self.params["sample_step"]))
        for i in range(1 if skip_first else 0, n + 1):
            t = i / n
            if self.cone_cost((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), cones) > 0:
                return False
        return True

    def find_path(self, pos, goal, e, cones):
        """Shortest cone-free path pos -> goal over a visibility graph of three rings of waypoints around the target
        (radii ring_min, half the safe radius, safe radius = view range + margin + 250). Returns a list of waypoints
        ending with `goal`, or None when none exists (the caller then steers locally)."""
        p = self.params
        far = _enemy_range(e, p["vision_range"]) + p["range_margin"] + 250.0
        radii = (p["ring_min"], 0.5 * far, far)
        base = yaw_to_deg(e.yaw)
        nodes = [pos, goal]
        ring_ix = {}
        for ri, r in enumerate(radii):
            for k in range(RING_POINTS):
                a = math.radians(base + k * 360.0 / RING_POINTS)
                pt = (e.x + r * math.sin(a), e.z + r * math.cos(a))
                if self.cone_cost(pt, cones) == 0:
                    ring_ix[(ri, k)] = len(nodes)
                    nodes.append(pt)
        nbrs = {0: [1] + list(ring_ix.values()), 1: []}
        for (ri, k), i in ring_ix.items():
            n = [1]
            for key in ((ri, (k + 1) % RING_POINTS), (ri, (k - 1) % RING_POINTS), (ri - 1, k), (ri + 1, k)):
                if key in ring_ix:
                    n.append(ring_ix[key])
            nbrs[i] = n
        memo = {}

        def free(i, j):
            key = (i, j) if i < j else (j, i)
            if key not in memo:
                memo[key] = self._free(nodes[i], nodes[j], cones, skip_first=(i == 0 or j == 0))
            return memo[key]

        best = {0: 0.0}
        prev = {}
        heap = [(0.0, 0)]
        while heap:
            c, i = heapq.heappop(heap)
            if c > best.get(i, math.inf):
                continue
            if i == 1:
                break
            for j in nbrs.get(i, ()):
                if not free(i, j):
                    continue
                nc = c + math.hypot(nodes[j][0] - nodes[i][0], nodes[j][1] - nodes[i][1])
                if nc < best.get(j, math.inf):
                    best[j], prev[j] = nc, i
                    heapq.heappush(heap, (nc, j))
        if 1 not in best:
            return None
        path, i = [], 1
        while i != 0:
            path.append(nodes[i])
            i = prev[i]
        return path[::-1]

    def _act(self, ctx, e):
        p = self.params
        if self._arrived(ctx, e):
            return self._finish("arrived_behind", True)
        if not self._moved_enough(ctx):
            return self._finish("blocked", False)
        pos = pos2d(ctx)
        goal = behind_point(e, p["behind_dist"])
        cones = self.cones(ctx)
        sig = (e.id, tuple((g.id, g.x, g.z, g.yaw) for g, _ in cones))
        if not self._path or sig != self._path_sig or self._path_age >= p["replan_steps"]:
            found = self.find_path(pos, goal, e, cones)
            self._path = found or []
            self._path_sig, self._path_age = sig, 0
            if found is None:
                if self._count("no_path") > p["no_path_limit"]:
                    return self._finish("no_safe_path", False)
            else:
                self._counters["no_path"] = 0
        self._path_age += 1
        aim = goal
        if self._path:
            while (
                len(self._path) > 1 and math.hypot(self._path[0][0] - pos[0], self._path[0][1] - pos[1]) < p["wp_reach"]
            ):
                self._path.pop(0)
            aim = self._path[0]
        buttons = self.plan(ctx, aim, cones)
        self._last_dir = buttons
        return Move(
            "move", buttons, p["step_hold_s"], "approach: around the view cones toward the point behind the guard"
        )


# -- punch_combo -----------------------------------------------------------------------------------------------------
@register
class PunchCombo(CombatSkill):
    name = "punch_combo"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "The timed three-press attack sequence (punch, punch, kick) as one bounded combo Move, after "
        "closing in and turning toward the guard.",
        "when": "A guard is within engage_dist; own life above the floor; a play frame. The skill closes to "
        "punch_dist_max and turns if the guard is more than auto_turn_deg off the facing, then fires the combo.",
        "inputs": "player position and yaw, guard position and life; action button EAST (PC key Space, confirmed "
        "as the action key by the owner); timings in game ticks (30 per second).",
        "outputs": "combo of three EAST presses: press 2 chain1_tick ticks after press 1, press 3 chain2_tick ticks "
        "after press 2, then a recover gap; done after max_combos or on abort (target down or gone, player hit, "
        "life low, timeout).",
        "risks": "Impact and chain windows are decompilation tick counts, not measured live; punches do no life "
        "damage and the kick only knocks the guard down; the guard stays targetable after hits 1 and 2 and can "
        "retaliate; unknown whether a punch works with a weapon equipped.",
        "source": "r1-combat/summary.md section 1 (impacts at ticks 4, 11, 22; chain windows ticks 0-5 and 6-12)",
        "verified_by": "Live experiment P1: from 1.0 m, fire the combo 10 times at an idle guard, recording video at "
        "30 fps; count how often all three hits land and the guard goes down; sweep chain1_tick over 1..5 and "
        "chain2_tick over 6..12. Promote the pair with 10/10 full combos; promote punch_dist_max from the "
        "largest distance with 10/10 hits.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 8.0,
        "abort_alert": 99,
        "punch_dist_max": 1000.0,
        "engage_dist": 1600.0,
        "auto_turn_deg": 90.0,
        "turn_steps_max": 4,
        "turn_hold_s": 0.1,
        "close_steps_max": 8,
        "tick_s": 1.0 / 30.0,
        "press_hold_s": 0.05,
        "chain1_tick": 3,
        "chain2_tick": 9,
        "recover_ticks": 15,
        "max_combos": 1,
    }

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        return d is not None and d <= self.params["engage_dist"]

    def build_combo(self):
        p = self.params
        b = frozenset({p["action_button"]})
        t, h = p["tick_s"], p["press_hold_s"]
        return combo(
            [
                Step(b, h, max(0.0, p["chain1_tick"] * t - h)),
                Step(b, h, max(0.0, p["chain2_tick"] * t - h)),
                Step(b, h, p["recover_ticks"] * t),
            ],
            why="punch, punch, kick",
        )

    def _act(self, ctx, e):
        p = self.params
        if self._counters.get("combos", 0) >= p["max_combos"]:
            return self._finish("combo_complete", True)
        d = self.dist_to(ctx, e)
        if d > p["punch_dist_max"]:
            if self._count("close") > p["close_steps_max"]:
                return self._finish("cannot_close", False)
            return self._walk(ctx, e, "punch: close to reach")
        fe = self._facing_err(ctx, e)
        if fe is not None and abs(fe) > p["auto_turn_deg"]:
            if self._count("turn") > p["turn_steps_max"]:
                return self._finish("cannot_face", False)
            return self._turn(ctx, e, "punch: turn toward the guard")
        self._count("combos")
        self._acted = True
        return self.build_combo()


# -- grab_hold -------------------------------------------------------------------------------------------------------
class _GripSkill(CombatSkill):
    """Shared by grab_hold and throw: both need an unarmed player and a guard inside close_in_max."""

    def _unarmed_ok(self, ctx) -> bool:
        if not self.params["require_unarmed"]:
            return True
        inv = self._inv(ctx)
        return inv is not None and inv.weapon is None

    def _abort_extra(self, ctx, e):
        if self.params["require_unarmed"]:
            inv = self._inv(ctx)
            if inv is not None and inv.weapon is not None:
                return "weapon_equipped"
        return None


@register
class GrabHold(_GripSkill):
    name = "grab_hold"
    evidence = "UNVERIFIED"
    ALERT_ABORT = 3
    annotation = {
        "summary": "Move to the grab position behind a guard, press the weapon button with no direction held "
        "(grab / choke), settle, then finish with a neck snap (ten weapon-button taps) or release.",
        "when": "Unarmed (no weapon equipped), the guard is within close_in_max, behind-ish (within "
        "behind_half_angle_deg of straight behind) and not aware; own life above the floor; not in alert.",
        "inputs": "player position, guard position and yaw, inventory.weapon (None = unarmed), alert; weapon button "
        "WEST (platform button; the PC key of this install is not decoded, the stock keyboard layout uses Ctrl).",
        "outputs": "move steps to the point grab_behind_dist behind the guard, then tap WEST (no direction), wait, "
        "then a combo of snap_taps WEST taps (finish snap) or nothing (finish release); done afterwards or on abort.",
        "risks": "Pressing the weapon button with a weapon equipped fires it (hence require_unarmed); the real "
        "behind-the-guard rule is unknown (code shows only an axis-aligned box of about 800 units); the grip "
        "breaks after 9 ticks with the button up, so snap_gap_s must stay under 0.3 s; the snap kills the guard.",
        "source": "r1-combat/summary.md section 2 (choke box half 501/600/501, 10 taps, 90-tick and 9-tick limits)",
        "verified_by": "Live experiment G1: with an idle guard, approach from behind, from the side and from the "
        "front at 0.5, 0.7, 0.9 m and press the weapon key 10 times each; record whether the choke starts "
        "(video, animation) to promote grab_dist_max and behind_half_angle_deg; then count snap success for "
        "snap_taps 8, 10, 12 with snap_gap_s 0.06..0.2.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 8.0,
        "abort_alert": 3,
        "require_unarmed": True,
        "require_behind": True,
        "allow_aware": False,
        "behind_half_angle_deg": 70.0,
        "grab_dist_max": 700.0,
        "close_in_max": 1600.0,
        "close_steps_max": 8,
        "grab_behind_dist": 300.0,
        "grab_press_s": 0.12,
        "settle_s": 0.2,
        "finish": "snap",
        "snap_taps": 10,
        "snap_hold_s": 0.04,
        "snap_gap_s": 0.1,
    }

    def _behind_ok(self, ctx, e) -> bool:
        if not self.params["require_behind"]:
            return True
        ba = back_angle_deg(e, pos2d(ctx))
        return ba is not None and abs(ba) <= self.params["behind_half_angle_deg"]

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        return (
            self._unarmed_ok(ctx)
            and d is not None
            and d <= self.params["close_in_max"]
            and (self.params["allow_aware"] or not self._aware(e))
            and self._behind_ok(ctx, e)
        )

    def _abort_extra(self, ctx, e):
        r = super()._abort_extra(ctx, e)
        if r:
            return r
        if self._phase == "start" and not self.params["allow_aware"] and self._aware(e):
            return "target_alerted"
        return None

    def _act(self, ctx, e):
        p = self.params
        wb = frozenset({p["weapon_button"]})
        if self._phase == "start":
            if self.dist_to(ctx, e) > p["grab_dist_max"]:
                if self._count("close") > p["close_steps_max"]:
                    return self._finish("cannot_close", False)
                goal = behind_point(e, p["grab_behind_dist"]) if e.yaw is not None else None
                return self._walk(ctx, e, "grab: close to the grab position", goal)
            self._phase = "settle"
            self._acted = True
            return Move("tap", wb, p["grab_press_s"], "grab: weapon button, no direction")
        if self._phase == "settle":
            self._phase = "finish"
            return wait(p["settle_s"], "grab: let the grab animation start")
        if self._phase == "snapped":
            return self._finish("snap_issued", True)
        if p["finish"] == "snap":
            self._phase = "snapped"
            return combo([Step(wb, p["snap_hold_s"], p["snap_gap_s"])] * int(p["snap_taps"]), why="neck snap taps")
        return self._finish("grip_released", True)


# -- throw -----------------------------------------------------------------------------------------------------------
@register
class Throw(_GripSkill):
    name = "throw"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Align so the guard is in the front throw boxes, press the weapon button WITH a direction held "
        "(throw), then step away from the landing spot.",
        "when": "Unarmed, the guard within close_in_max; own life above the floor. Works on aware or unaware guards "
        "(it makes noise).",
        "inputs": "player position and yaw, guard position, inventory.weapon; weapon button WEST plus one d-pad "
        "button chosen by `direction` (toward_target, away_from_target or a button name).",
        "outputs": "move steps to line up (a guard within throw_forward_max ahead and throw_lateral_max aside), one "
        "tap WEST+direction, then retreat_steps moves away from the guard; done afterwards or on abort.",
        "risks": "Which direction the held button must point is unknown (direction rule is a guess: toward the "
        "guard); the thrown body noise is 100 and wakes nearby guards; a fall over 3000 units kills the guard; a "
        "missed throw does nothing for about 4 ticks; lying guards cannot be targeted again.",
        "source": "r1-combat/summary.md section 2 (throw boxes (-400,0,600) and (400,0,600); lands at tick 22)",
        "verified_by": "Live experiment T1: with an idle guard at 0.4..1.4 m ahead and 0..1 m aside, tap the weapon "
        "key with each of the 4 directions held and with none; record which combinations throw; promote "
        "throw_forward_max, throw_lateral_max and `direction` from the grid of successes (10 trials per cell).",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 8.0,
        "abort_alert": 99,
        "require_unarmed": True,
        "close_in_max": 1600.0,
        "throw_forward_max": 1100.0,
        "throw_lateral_max": 700.0,
        "align_steps_max": 6,
        "throw_hold_s": 0.15,
        "direction": "toward_target",
        "retreat_steps": 4,
    }

    def _front_offsets(self, ctx, e):
        """(along, lateral) of the guard in the player's facing frame, or None when the player's yaw is unknown."""
        f = forward_vec(ctx.world.player_yaw) if ctx.world is not None else None
        p = pos2d(ctx)
        if f is None or p is None:
            return None
        rx, rz = e.x - p[0], e.z - p[1]
        return (rx * f[0] + rz * f[1], rx * f[1] - rz * f[0])

    def _in_box(self, ctx, e) -> bool:
        o = self._front_offsets(ctx, e)
        return (
            o is not None
            and 0 < o[0] <= self.params["throw_forward_max"]
            and abs(o[1]) <= self.params["throw_lateral_max"]
        )

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        return (
            self._unarmed_ok(ctx)
            and d is not None
            and d <= self.params["close_in_max"]
            and ctx.world.player_yaw is not None
        )

    def _dir_button(self, ctx, e):
        p, d = pos2d(ctx), self.params["direction"]
        tw = cardinal_toward(e.x - p[0], e.z - p[1])
        if d == "toward_target":
            return tw
        if d == "away_from_target":
            return {UP: DOWN, DOWN: UP, LEFT: RIGHT, RIGHT: LEFT}[tw]
        return d if d in (UP, DOWN, LEFT, RIGHT) else tw

    def _act(self, ctx, e):
        p = self.params
        if self._phase == "start":
            if not self._in_box(ctx, e):
                if self._count("align") > p["align_steps_max"]:
                    return self._finish("cannot_align", False)
                o = self._front_offsets(ctx, e)
                if o is not None and o[0] > p["throw_forward_max"]:
                    return self._walk(ctx, e, "throw: close in")
                return self._turn(ctx, e, "throw: face the guard")
            self._phase = "retreat"
            self._acted = True
            return Move(
                "tap",
                frozenset({p["weapon_button"], self._dir_button(ctx, e)}),
                p["throw_hold_s"],
                "throw: weapon button + direction",
            )
        if self._count("retreat") > p["retreat_steps"]:
            return self._finish("thrown", True)
        return self._retreat(ctx, e, "throw: step away from the landing spot")


# -- pistol_shot ------------------------------------------------------------------------------------------------------
@register
class PistolShot(CombatSkill):
    name = "pistol_shot"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Face a guard using the yaw error, enter aim by holding the weapon button and fire on release, "
        "handle an empty magazine with the reload wait, and stop when the total ammo is gone.",
        "when": "The pistol is equipped, the guard is within auto_aim_range, total ammo is not 0 (or unknown) and, "
        "if the magazine is readable, the magazine or the spare rounds are above 0; own life above the floor.",
        "inputs": "player yaw and position, guard position and life, inventory weapon / ammo / magazine / "
        "mag_capacity; weapon button WEST (hold to aim, release to fire).",
        "outputs": "turn moves (d-pad toward the guard) until within auto_aim_half_deg, then a one-step combo: hold "
        "WEST aim_hold_s, release, shot_gap_s; short waits while the magazine reloads; done when the guard is "
        "down, ammo is out, max_shots is reached, or on abort.",
        "risks": "A shot makes noise 200 and alerts nearby guards; the aim time, the reload duration and the "
        "magazine reading (first weapon only) are unverified; a release fires, so a held aim cannot be cancelled "
        "silently; the stage script may override auto-aim.",
        "source": "r1-combat/summary.md section 5 (magazine 12, damage 64, auto-aim 6000 units and 45 deg, "
        "auto-reload at 0)",
        "verified_by": "Live experiment S1: at 3 m, 6 m (and 9 m for the range limit) fire a full magazine at an "
        "idle guard 5 times each; log hits needed to drop the guard, shots until the magazine reads 0, reload "
        "duration, and whether auto-aim turned the player from 0, 30, 60 degrees off. Promote aim_hold_s, "
        "reload_wait_s, auto_aim_half_deg from the logs.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 25.0,
        "abort_alert": 99,
        "weapon_slots": [0],
        "auto_aim_range": 6000.0,
        "auto_aim_half_deg": 45.0,
        "aim_hold_s": 0.5,
        "shot_gap_s": 0.3,
        "max_shots": 14,
        "mag_capacity_default": 12,
        "reload_wait_s": 0.5,
        "reload_wait_steps": 5,
        "turn_steps_max": 4,
        "turn_hold_s": 0.1,
        "close_steps_max": 6,
    }

    def _armed(self, ctx) -> bool:
        return self._weapon(ctx) in _weapon_ids(self.params["weapon_slots"])

    def _rounds(self, ctx):
        """(total, magazine, spare) with None for unknown."""
        inv = self._inv(ctx)
        if inv is None:
            return None, None, None
        return inv.ammo, inv.magazine, inv.spare

    def _ammo_ok(self, ctx) -> bool:
        total, mag, spare = self._rounds(ctx)
        if total is not None and total <= 0:
            return False
        return not (mag is not None and mag <= 0 and spare is not None and spare <= 0)

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        return self._armed(ctx) and self._ammo_ok(ctx) and d is not None and d <= self.params["auto_aim_range"]

    def _abort_extra(self, ctx, e):
        if not self._armed(ctx):
            return "no_weapon"
        if not self._ammo_ok(ctx):
            return "no_ammo"
        if self._counters.get("shots", 0) >= self.params["max_shots"]:
            return "shot_limit"
        return None

    def _act(self, ctx, e):
        p = self.params
        total, mag, spare = self._rounds(ctx)
        cap = (self._inv(ctx).mag_capacity if self._inv(ctx) is not None else None) or p["mag_capacity_default"]
        since = self._counters.get("since_reload", 0)
        reloading = (mag is not None and mag <= 0) or (mag is None and since >= cap)
        if reloading:
            if self._count("reload_waits") > p["reload_wait_steps"]:
                return self._finish("reload_stuck", False)
            if mag is None and self._counters["reload_waits"] >= p["reload_wait_steps"]:
                self._counters["since_reload"] = 0  # unreadable magazine: assume the wait covered the reload
            return wait(p["reload_wait_s"], "reload: wait for the magazine")
        self._counters["reload_waits"] = 0
        if mag is not None:
            self._counters["since_reload"] = max(0, cap - mag)
        d = self.dist_to(ctx, e)
        if d > p["auto_aim_range"]:
            if self._count("close") > p["close_steps_max"]:
                return self._finish("out_of_range", False)
            return self._walk(ctx, e, "shoot: close to auto-aim range")
        fe = self._facing_err(ctx, e)
        if fe is not None and abs(fe) > p["auto_aim_half_deg"]:
            if self._count("turn") > p["turn_steps_max"]:
                return self._finish("cannot_face", False)
            return self._turn(ctx, e, "shoot: turn toward the guard")
        self._count("shots")
        self._count("since_reload")
        self._acted = True
        return combo(
            [Step(frozenset({p["weapon_button"]}), p["aim_hold_s"], p["shot_gap_s"])],
            why="shoot: hold to aim, release to fire",
        )


# -- hold_up ---------------------------------------------------------------------------------------------------------
@register
class HoldUp(CombatSkill):
    name = "hold_up"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Draw a weapon at a guard from the facing the auto-aim needs and distance, and keep the aim "
        "held for a bounded time. Disabled by default: the research found no hold-up or surrender mechanic.",
        "when": "params.enabled is true, a weapon is equipped, the guard is between hold_dist_min and "
        "hold_dist_max; own life above the floor. Otherwise never ready.",
        "inputs": "player yaw and position, guard position, inventory.weapon; weapon button WEST held.",
        "outputs": "turn moves toward the guard, then up to hold_steps_max moves holding WEST for hold_step_s each; "
        "done after the bounded hold (the release fires one shot) or on abort.",
        "risks": "Likely has no in-game effect (no surrender code found); releasing the weapon button fires a shot "
        "with noise 200; between two held moves the runner may release the key and so fire.",
        "source": "r1-combat/summary.md section 3 (no hold-up mechanic) and section 5 (hold to aim, release to fire)",
        "verified_by": "Live experiment H1 (enable the skill in a test copy of the params): aim at an idle guard from "
        "2, 4 and 6 m for 3 s and watch for any guard reaction; promote only if a reaction repeats 10/10; "
        "otherwise mark the mechanic FAILED and leave the skill disabled.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 12.0,
        "abort_alert": 99,
        "enabled": False,
        "weapon_slots": [0, 1],
        "hold_dist_min": 1000.0,
        "hold_dist_max": 6000.0,
        "hold_step_s": 0.5,
        "hold_steps_max": 8,
        "auto_aim_half_deg": 45.0,
        "turn_steps_max": 4,
        "turn_hold_s": 0.1,
    }

    def _ready_extra(self, ctx, e):
        d = self.dist_to(ctx, e)
        p = self.params
        return (
            bool(p["enabled"])
            and self._weapon(ctx) in _weapon_ids(p["weapon_slots"])
            and d is not None
            and p["hold_dist_min"] <= d <= p["hold_dist_max"]
        )

    def _abort_extra(self, ctx, e):
        if not self.params["enabled"]:
            return "disabled"
        if self._weapon(ctx) not in _weapon_ids(self.params["weapon_slots"]):
            return "no_weapon"
        d = self.dist_to(ctx, e)
        if d is not None and d > self.params["hold_dist_max"] * 1.2:
            return "target_left_range"
        return None

    def _act(self, ctx, e):
        p = self.params
        fe = self._facing_err(ctx, e)
        if self._counters.get("held", 0) == 0 and fe is not None and abs(fe) > p["auto_aim_half_deg"]:
            if self._count("turn") > p["turn_steps_max"]:
                return self._finish("cannot_face", False)
            return self._turn(ctx, e, "hold-up: face the guard")
        if self._count("held") > p["hold_steps_max"]:
            return self._finish("hold_ended", True)
        return Move("move", frozenset({p["weapon_button"]}), p["hold_step_s"], "hold-up: keep the aim held")


# -- knock_wall ------------------------------------------------------------------------------------------------------
@register
class KnockWall(CombatSkill):
    name = "knock_wall"
    evidence = "UNVERIFIED"
    ALERT_ABORT = 2
    annotation = {
        "summary": "Lure a guard: lean into a wall (hold the d-pad toward it until the wall bit of the status word "
        "is set), then press the action button to knock, then keep leaning for a short bounded watch.",
        "when": "Not alerted, `wall_dir` is set (set_wall(); the wall bit alone is not enough because the lean needs a "
        "direction), a guard that has not noticed the "
        "player is between lure_dist_min and lure_dist_max away, and the player is outside every guard's view.",
        "inputs": "inventory.status (wall bit), params.wall_dir, guard positions, alert; action button EAST (PC key "
        "Space); d-pad toward the wall.",
        "outputs": "move into the wall (lean_hold_s), then a combo of knock_count EAST presses, then watch moves "
        "into the wall; done afterwards or on abort (no wall, alert, timeout).",
        "risks": "The wall bit is not confirmed live (world_state names the same bit `caution`); the knock sound "
        "needs a wall material the game accepts; the lured guard walks toward the player.",
        "source": "r1-combat/summary.md section 4 (knock after 8 ticks against a wall, noise 100, hearing 8000 units)",
        "verified_by": "Live experiment K1: stand against a wall at 3, 6 and 9 m from an idle guard, knock 2 times, "
        "and log the guard's alert counter, heading change and approach for 10 s; also log the status word while "
        "leaning to confirm the wall bit. Promote lure_dist_max from the farthest distance with 10/10 lures.",
    }
    DEFAULTS = {
        **COMMON,
        "max_duration_s": 8.0,
        "abort_alert": 2,
        "wall_dir": None,
        "wall_status_bit": WALL_STATUS_BIT,
        "lean_hold_s": 0.3,
        "lean_steps_max": 4,
        "trust_without_status": False,
        "knock_count": 2,
        "knock_hold_s": 0.08,
        "knock_gap_s": 0.35,
        "lure_dist_min": 1500.0,
        "lure_dist_max": 8000.0,
        "watch_steps_max": 3,
        "watch_hold_s": 0.3,
        "vision_half_angle_deg": 45.0,
        "vision_range": 5000.0,
    }

    def set_wall(self, direction) -> None:
        """The d-pad button that points into the wall the player stands at."""
        self.params["wall_dir"] = direction

    def _pick(self, ctx):
        p = self.params
        return self._nearest(
            ctx,
            lambda e: not self._aware(e) and p["lure_dist_min"] <= (self.dist_to(ctx, e) or 0.0) <= p["lure_dist_max"],
        )

    def _wall_bit(self, ctx):
        inv = self._inv(ctx)
        st = getattr(inv, "status", None) if inv is not None else None
        return None if not isinstance(st, int) else bool(st & self.params["wall_status_bit"])

    def _seen(self, ctx) -> bool:
        """True if the player is inside any guard's view cone (then knocking is a bad idea)."""
        p = self.params
        pos = pos2d(ctx)
        for g in self._eligible(ctx):
            if (
                g.yaw is not None
                and cone_depth(g, pos, p["vision_half_angle_deg"], _enemy_range(g, p["vision_range"])) > 0
            ):
                return True
        return False

    def _ready_extra(self, ctx, e):
        p = self.params
        d = self.dist_to(ctx, e)
        return (
            p["wall_dir"] in (UP, DOWN, LEFT, RIGHT)
            and not self._aware(e)
            and d is not None
            and p["lure_dist_min"] <= d <= p["lure_dist_max"]
            and not self._seen(ctx)
        )

    def _abort_extra(self, ctx, e):
        if self._phase in ("start",) and self._seen(ctx):
            return "seen"
        if self._phase == "start" and self.params["wall_dir"] not in (UP, DOWN, LEFT, RIGHT):
            return "no_wall_dir"
        return None

    def _act(self, ctx, e):
        p = self.params
        into = Move("move", frozenset({p["wall_dir"]}), p["lean_hold_s"], "knock: lean into the wall")
        if self._phase == "start":
            bit = self._wall_bit(ctx)
            if bit is True or (bit is None and p["trust_without_status"] and self._counters.get("lean", 0) >= 2):
                self._phase = "watch"
                step = Step(frozenset({p["action_button"]}), p["knock_hold_s"], p["knock_gap_s"])
                return combo([step] * int(p["knock_count"]), why="knock on the wall")
            if self._count("lean") > p["lean_steps_max"]:
                return self._finish("no_wall", False)
            return into
        if self._count("watch") > p["watch_steps_max"]:
            return self._finish("knocked", True)
        return Move("move", frozenset({p["wall_dir"]}), p["watch_hold_s"], "knock: stay on the wall and watch")


COMBAT_SKILLS = {c.name: c for c in (ApproachTarget, PunchCombo, GrabHold, Throw, PistolShot, HoldUp, KnockWall)}


# -- engage selector -------------------------------------------------------------------------------------------------
SELECTOR_DEFAULTS = {"prefer_throw": False, "low_ammo": 6, "low_life_frac": 0.5, "life_floor_frac": 0.25}


@dataclass(frozen=True)
class Selection:
    """The engage selector's answer: `skill` (None = do not engage), a human-readable `reason`, the chosen guard id and
    the full ranking [(skill, score, note)] of the options that were ready (best first)."""

    skill: str | None
    reason: str
    target_id: int | None = None
    ranking: tuple = field(default_factory=tuple)


def engage_selector(ctx: Context, table: dict | None = None, instances: dict | None = None, only=None) -> Selection:
    """Rank the ready combat options by distance, facing, alert state, life, ammo and the equipped weapon and return the
    best skill name with a reason. Pure (it only calls ready()). `table` is a load_params() result (or None for the code
    defaults); `instances` may carry existing skill objects to reuse; `only` restricts the candidate names.

    The skills pick their own target (approach / knock_wall filter by awareness and lure range), which can differ from
    `Selection.target_id` (the nearest eligible guard): the runner must call `skill.set_target(selection.target_id)` on
    the chosen skill instance before the Brain enters it, or accept the skill's own pick."""
    table = table or {}
    sp = {**SELECTOR_DEFAULTS, **table.get("engage_selector", {})}
    insts = instances or build_skills(table)
    names = [n for n in insts if only is None or n in only]
    lf = life_frac(ctx)
    if ctx.world is None or pos2d(ctx) is None:
        return Selection(None, "no readable world")
    blocked = next((v["blocked_labels"] for v in table.values() if "blocked_labels" in v), COMMON["blocked_labels"])
    if ctx.label in blocked:
        return Selection(None, f"frame {ctx.label}: not in play")
    if lf is not None and lf < sp["life_floor_frac"]:
        return Selection(None, f"own life {lf:.2f} below {sp['life_floor_frac']}: disengage")
    helper = CombatSkill.__new__(CombatSkill)
    helper.params = {**COMMON, "aware_threshold": 0, "blocked_labels": blocked}
    helper._tid = helper._want_id = None
    tgt = helper._nearest(ctx)
    if tgt is None:
        return Selection(None, "no guard in view")
    d = helper.dist_to(ctx, tgt)
    aware = helper._aware(tgt) or alert_level(ctx) >= 2
    fe = helper._facing_err(ctx, tgt)
    ba = back_angle_deg(tgt, pos2d(ctx))
    inv = getattr(ctx.world, "inventory", None)
    weapon = getattr(inv, "weapon", None) if inv is not None else None
    ammo = getattr(inv, "ammo", None) if inv is not None else None
    scores = {}

    def add(n, s, note):
        if n in names and insts[n].ready(ctx):
            scores[n] = (s, note)

    behind = ba is not None and abs(ba) <= 70.0
    low_life = lf is not None and lf < sp["low_life_frac"]
    if not aware:
        add("grab_hold", 95 if not sp["prefer_throw"] else 80, "guard unaware and behind: silent grab")
        add("throw", 75 if not sp["prefer_throw"] else 96, "guard unaware, in front boxes: throw")
        add("approach_target", 70, "guard unaware, not yet in grab range: approach behind it")
        add("punch_combo", 50 if not behind else 40, "unaware guard in reach but not grabbable: punch combo")
        add("knock_wall", 45, "unaware guard out of sight: lure")
        add("pistol_shot", 20, "unaware guard: a shot is loud (noise 200)")
    else:
        add("punch_combo", 85 if d is not None and d <= 1000 else 60, "aware guard in reach: punch combo")
        add("throw", 70, "aware guard in the front boxes: throw")
        add("pistol_shot", 80 if d is not None and d > 1500 else 60, "aware guard at range: shoot")
        add("grab_hold", 30, "aware guard: grab is a gamble")
    add("hold_up", 10, "hold-up enabled")
    notes = []
    for n, (s, note) in list(scores.items()):
        if n == "pistol_shot":
            if fe is not None and abs(fe) <= 45:
                s += 10
            if isinstance(ammo, int) and ammo <= sp["low_ammo"]:
                s -= 15
                note += f" (ammo {ammo} low)"
            if low_life:
                s += 10
        if n in ("punch_combo", "grab_hold", "throw") and low_life:
            s -= 10
            note += " (life low: melee is riskier)"
        if n in ("grab_hold", "throw", "punch_combo") and weapon is not None:
            note += f" (weapon {weapon} equipped)"
        scores[n] = (s, note)
        notes.append(n)
    if not scores:
        why = []
        if weapon is None:
            why.append("no weapon equipped")
        if isinstance(ammo, int) and ammo <= 0:
            why.append("no ammo")
        return Selection(None, "no engage option ready" + (f" ({', '.join(why)})" if why else ""), tgt.id)
    ranking = tuple(sorted(((n, s, note) for n, (s, note) in scores.items()), key=lambda t: (-t[1], t[0])))
    best = ranking[0]
    state = f"dist {d:.0f}, {'aware' if aware else 'unaware'}" + (
        f", facing err {fe:.0f} deg" if fe is not None else ""
    )
    return Selection(best[0], f"{best[2]} [{state}]", tgt.id, ranking)


class EngageAdvisor:
    """Brain Advisor adapter: choose(ctx, candidates) -> the engage selector's skill if it is among the candidates,
    else None (the Brain's other advisors then decide). Keeps the target id of the last pick in `last_selection`."""

    def __init__(self, table: dict | None = None):
        self.table = table or {}
        self.last_selection = None
        self._insts = build_skills(self.table)

    def choose(self, ctx, candidates):
        names = [c for c in candidates if c in COMBAT_SKILLS]
        if not names:
            return None
        sel = engage_selector(ctx, self.table, self._insts, only=names)
        self.last_selection = sel
        return sel.skill if sel.skill in names else None


__all__ = [
    "COMBAT_SKILLS",
    "COMMON",
    "ApproachTarget",
    "CombatSkill",
    "EngageAdvisor",
    "GrabHold",
    "HoldUp",
    "KnockWall",
    "PunchCombo",
    "Selection",
    "PistolShot",
    "Throw",
    "back_angle_deg",
    "behind_point",
    "build_skills",
    "cone_depth",
    "dpad_toward",
    "engage_selector",
    "forward_vec",
    "front_angle_deg",
    "load_param_table",
    "load_params",
]
