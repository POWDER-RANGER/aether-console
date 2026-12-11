"""Stealth and world-interaction skills: crawl_low, avoid_vision_cone, hug_wall_sneak, hide_in_box, heal_when_low,
evade_alert, pass_door, take_elevator, skip_codec and water_surface. Pure.

Nothing here sends a key, reads a clock, a file or a process while a skill runs: time arrives as `Context.now`, the
runner executes the returned Moves. The only file read is `load_params()`, a start-up helper that reads
game-packs/mgs1/stealth-params.json (every number, with unit, source and evidence label, so values can be calibrated
without code edits). Axes: UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x. Yaw: int16, 4096 per turn, 0 = +z, 1024 = +x.

Rules every skill here keeps (tested, SYNTHETIC):
  * never stands still in the open: each step() is a move / tap / combo with buttons, or "done". The only waits are
    short (<= 0.6 s), tagged why="exception:..." and bounded: settling inside a game menu (the game is paused there),
    the explicit time-bounded hiding phase of hide_in_box, the elevator ride, and skip_codec's settle waits (a label
    of codec while the player still moves; at most max_settle_waits in a row, then it answers done).
  * every skill can run again in the same stage: per-episode state (segment, hide phase, door, alert budget, section)
    is cleared when an episode ends, cross-episode state (cooldown, spent doors / sections / walls) is kept apart.
  * a menu sequence is a PLAN of PlanStep(name, buttons, hold_s, settle_s, expect, timeout_s). The key map of the item
    menu is UNVERIFIED; the plan states what it expects after each step, and a step whose expectation is checkable
    (a label is supplied) and not met within its timeout aborts the plan, it never keeps pressing.
  * evidence label of every skill is UNVERIFIED: nothing in this file was seen in the live game.
Numbers that come from the offline decompilation research (vision range, cone half angle, hearing) are UNVERIFIED.
"""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from world_state import ITEM_NAMES, angle_diff_deg, bearing_deg, dist2d, yaw_to_deg

from skills.base import (
    BUTTONS,
    Move,
    Skill,
    alert_level,
    is_play_label,
    life_frac,
    oxygen,
    pos2d,
    register,
    stage_of,
    wait,
)

PARAMS_PATH = Path(__file__).resolve().parents[3] / "game-packs" / "mgs1" / "stealth-params.json"
PARAMS_SCHEMA = "aether.stealth-params.v1"

AXIS = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
# the eight directions a skill may walk in, as (dx, dz) signs
DIRS = tuple((dx, dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1) if (dx, dz) != (0, 0))
MOVE_MIN = 40  # displacement between two steps below which a move counts as blocked (same as trail.MOVE_MIN)

DEFAULT_MENU = {
    # UNVERIFIED key map of the item menu: open it, walk the cursor along the owned items, select, close.
    "open_button": "LEFT_SHOULDER",
    "next_button": "DPAD_RIGHT",
    "prev_button": "DPAD_LEFT",
    "select_button": "EAST",
    "close_button": None,  # None = selecting closes the menu (UNVERIFIED); else this button is pressed after selecting
    "cursor_start": "first",  # "first" = cursor starts on the first owned item; "equipped" = on the equipped item
    "menu_label": None,  # frame label that shows the item menu; None = not checkable, steps advance by settle time
    "play_label": None,  # frame label that shows normal play again; None = not checkable
    "hold_s": 0.1,
    "settle_s": 0.3,
    "timeout_s": 1.5,
    "max_steps": 40,
}


# -- parameters -------------------------------------------------------------------------------------------------------
def load_params(path=None) -> dict:
    """Read game-packs/mgs1/stealth-params.json and return {skill_name: {param: value}} ready for the constructors
    (the {value, unit, source, evidence} wrapper is dropped); raises ValueError for another schema string. A start-up helper, not called from step()."""
    d = json.loads(Path(path or PARAMS_PATH).read_text(encoding="utf-8"))
    if d.get("schema") != PARAMS_SCHEMA:
        raise ValueError(f"stealth params: schema {d.get('schema')!r}, expected {PARAMS_SCHEMA!r}")
    return {
        skill: {k: (v["value"] if isinstance(v, dict) and "value" in v else v) for k, v in params.items()}
        for skill, params in d.get("skills", {}).items()
    }


def is_play(ctx) -> bool:
    """Normal play: the frame label is not black / continue / codec (skills.base.is_play_label) and not 'no_radar'
    (cutscene, lift ride, menus). 'alert', 'evasion' and 'dock_spawn' are play frames; alert gating is done with
    alert_level, not here."""
    return is_play_label(ctx.label) and ctx.label != "no_radar"


# -- reading the context ------------------------------------------------------------------------------------------------
def inventory_of(ctx):
    return getattr(ctx.world, "inventory", None) if ctx.world is not None else None


def stance_of(ctx):
    """0 stand / 1 crouch / 2 prone from the world state, else from telemetry; None when unknown."""
    inv = inventory_of(ctx)
    s = getattr(inv, "stance", None) if inv is not None else None
    if isinstance(s, int) and not isinstance(s, bool):
        return s
    raw = getattr(ctx.gs, "raw", None) if ctx.gs is not None else None
    s = raw.get("stance") if raw else None
    return s if isinstance(s, int) and not isinstance(s, bool) else None


def height_of(ctx):
    w = ctx.world
    p = getattr(w, "player_xyz", None) if w is not None else None
    if p is not None and len(p) >= 3 and p[1] is not None:
        return p[1]
    return getattr(ctx.gs, "y", None) if ctx.gs is not None else None


def guards_of(ctx) -> list:
    """Enemies with a known horizontal position."""
    w = ctx.world
    return [e for e in (getattr(w, "enemies", None) or ()) if e.x is not None and e.z is not None]


def nearest_guard(ctx, p=None):
    """(enemy, distance) of the nearest known guard, or (None, None)."""
    p = p or pos2d(ctx)
    if p is None:
        return None, None
    best, bd = None, None
    for e in guards_of(ctx):
        d = dist2d(p, (e.x, e.z))
        if d is not None and (bd is None or d < bd):
            best, bd = e, d
    return best, bd


def owned_count(ctx, name) -> int:
    inv = inventory_of(ctx)
    return inv.count(name) if inv is not None else 0


def equipped_item(ctx):
    inv = inventory_of(ctx)
    return getattr(inv, "item", None) if inv is not None else None


# -- geometry helpers -----------------------------------------------------------------------------------------------------
def dir_buttons(d) -> frozenset:
    """Buttons for a (dx, dz) direction."""
    b = []
    if d[0] < 0:
        b.append("DPAD_LEFT")
    elif d[0] > 0:
        b.append("DPAD_RIGHT")
    if d[1] < 0:
        b.append("DPAD_UP")
    elif d[1] > 0:
        b.append("DPAD_DOWN")
    return frozenset(b)


def buttons_dir(b):
    """(dx, dz) signs of a button set; (0, 0) when empty."""
    return (
        (1 if "DPAD_RIGHT" in b else -1 if "DPAD_LEFT" in b else 0),
        (1 if "DPAD_DOWN" in b else -1 if "DPAD_UP" in b else 0),
    )


def steer(p, target, diag=350) -> frozenset:
    """Buttons that walk from p towards target: both axes when both errors exceed `diag`, else the larger axis.
    Empty when the two points coincide."""
    ex, ez = target[0] - p[0], target[1] - p[1]
    if ex == 0 and ez == 0:
        return frozenset()
    sx, sz = (ex > 0) - (ex < 0), (ez > 0) - (ez < 0)
    if abs(ex) > diag and abs(ez) > diag:
        return dir_buttons((sx, sz))
    return dir_buttons((sx, 0)) if abs(ex) >= abs(ez) else dir_buttons((0, sz))


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def pop_reached(crumbs, p, reach, pos=lambda c: c):
    """Drop the newest crumbs that are reached (within `reach`) or already passed (the one before is closer): steps are
    longer than the crumb spacing, so a plain reach test would overshoot and turn round."""
    while crumbs:
        if _dist(pos(crumbs[-1]), p) < reach or (
            len(crumbs) >= 2 and _dist(pos(crumbs[-2]), p) < _dist(pos(crumbs[-1]), p)
        ):
            crumbs.pop()
        else:
            break


def _in_rect(p, r, margin=0.0) -> bool:
    x0, x1 = sorted((r["x0"], r["x1"]))
    z0, z1 = sorted((r["z0"], r["z1"]))
    return x0 - margin <= p[0] <= x1 + margin and z0 - margin <= p[1] <= z1 + margin


def closest_on_segment(p, a, b):
    """Closest point to p on segment a-b (all (x, z))."""
    ax, az, bx, bz = a[0], a[1], b[0], b[1]
    dx, dz = bx - ax, bz - az
    L2 = dx * dx + dz * dz
    if L2 == 0:
        return (ax, az)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / L2))
    return (ax + t * dx, az + t * dz)


def exposure_margin(guard, pos, py, cfg):
    """How far (degrees-equivalent) pos lies OUTSIDE the guard's vision cone: <= 0 means seen (UNVERIFIED model from the
    decompilation research: range, vertical band, half angle, angle check skipped inside min_dist). None when the guard
    has no position. A guard without a yaw is treated as seeing everything inside its range."""
    if guard.x is None or guard.z is None:
        return None
    d = _dist((guard.x, guard.z), pos)
    dpd = cfg["dist_per_deg"]
    gy = guard.y
    if gy is not None and py is not None and abs(gy - py) > cfg["vert_range"]:  # another floor: never seen, whatever d
        return (abs(gy - py) - cfg["vert_range"]) / dpd + 1.0
    if d < cfg["min_dist"]:
        return -(cfg["min_dist"] - d) / dpd - 1.0
    vl = getattr(guard, "vision_len", None)  # the guard's own live read (UNVERIFIED), when known: + the 2000 margin
    live = isinstance(vl, (int, float)) and not isinstance(vl, bool) and vl > 0
    vision = vl + cfg.get("vision_margin", 2000) if live else cfg["vision_range"]
    range_margin = (d - vision) / dpd
    gyaw = yaw_to_deg(guard.yaw)
    if gyaw is None:
        return range_margin
    b = bearing_deg((guard.x, guard.z), pos)
    if b is None:  # same point: no bearing, treat as inside the angle
        return range_margin
    ang = abs(angle_diff_deg(b, gyaw))
    return max(range_margin, ang - cfg["half_angle_deg"])


CONE_DEFAULTS = {
    "vision_range": 6000,  # eye length 4000 + 2000 (research; a live read showed 5000 in one place: per-stage override)
    "half_angle_deg": 45.0,  # 512 of 4096 yaw units
    "vision_margin": 2000,  # added to a guard's own live vision_len when world_state supplies one (research: eye + 2000)
    "min_dist": 500,  # the angle test is skipped inside this distance
    "vert_range": 2000,
    "dist_per_deg": 100.0,  # world units that count as one degree when ranking escape directions (a design choice)
}


class _Blocked:
    """Mixin: remember which directions did not move the player and avoid them for a few steps."""

    def _blocked_reset(self):
        self._n = 0
        self._last = None  # (pos, dir)
        self._blocked = {}  # dir -> step index until which it is excluded

    def _note_move(self, p):
        """Call once per step with the current position BEFORE choosing a direction."""
        self._n += 1
        if self._last is not None:
            lp, ld = self._last
            if ld is not None and _dist(lp, p) < self.params["stuck_min"]:
                self._blocked[ld] = self._n + self.params["block_steps"]
        self._blocked = {d: u for d, u in self._blocked.items() if u > self._n}

    def _is_blocked(self, d) -> bool:
        return d in self._blocked

    def _remember(self, p, d):
        self._last = (p, d)

    def _walk_dir(self, p, target):
        """Direction (dx, dz) towards target, moved aside when that direction was just learned as blocked."""
        d = buttons_dir(steer(p, target, self.params["diag"])) or (1, 0)
        if not self._is_blocked(d):
            return d
        alts = [(d[0], 0), (0, d[1])] if d[0] and d[1] else [(d[1], d[0]), (-d[1], -d[0])]
        alts.append((-d[0], -d[1]))
        return next((a for a in alts if a != (0, 0) and not self._is_blocked(a)), d)


COMMON_DEFAULTS = {"hold_s": 0.25, "diag": 350, "block_steps": 5, "stuck_min": MOVE_MIN}


def _mv(buttons, hold_s, why):
    return Move("move", frozenset(buttons), float(hold_s), why)


# -- the item-menu plan -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PlanStep:
    """One key press of a menu plan. expect: the frame label wanted after the press (None = not checkable); the
    step is retried by waiting until `timeout_s`, then the plan fails. settle_s: pause before the next step."""

    name: str
    buttons: frozenset
    hold_s: float = 0.1
    settle_s: float = 0.3
    expect: str | None = None
    timeout_s: float = 1.5


def menu_config(overrides) -> dict:
    """DEFAULT_MENU merged with the caller's overrides; unknown keys or unknown buttons raise ValueError."""
    cfg = {**DEFAULT_MENU, **(overrides or {})}
    extra = set(cfg) - set(DEFAULT_MENU)
    if extra:
        raise ValueError(f"unknown menu params {sorted(extra)}")
    for k in ("open_button", "next_button", "prev_button", "select_button", "close_button"):
        if cfg[k] is not None and cfg[k] not in BUTTONS:
            raise ValueError(f"menu {k}={cfg[k]!r} is not a controller button")
    return cfg


def item_slots(items) -> list:
    """Owned item names in menu order (UNVERIFIED assumption: the menu lists owned items in ITEM_NAMES order)."""
    return [n for n in ITEM_NAMES if n in items]


def plan_item_menu(target, items, equipped=None, menu=None) -> list:
    """The key plan that picks `target` in the item menu (selecting the equipped item again un-equips it, UNVERIFIED).
    Returns [] when the target is not owned or the plan would be longer than menu["max_steps"]. Every step carries the
    state expected after it (menu_label while the menu is open, play_label after the last step) or None."""
    m = menu_config(menu)
    slots = item_slots(items)
    if target not in slots:
        return []
    start = 0
    if m["cursor_start"] == "equipped" and equipped in slots:
        start = slots.index(equipped)
    delta = slots.index(target) - start
    h, s, to = m["hold_s"], m["settle_s"], m["timeout_s"]
    steps = [PlanStep("open_item_menu", frozenset({m["open_button"]}), h, s, m["menu_label"], to)]
    key = m["next_button"] if delta > 0 else m["prev_button"]
    for i in range(abs(delta)):
        steps.append(PlanStep(f"cursor_{i + 1}", frozenset({key}), h, s, m["menu_label"], to))
    last_expect = m["play_label"] if m["close_button"] is None else m["menu_label"]
    steps.append(PlanStep("select_item", frozenset({m["select_button"]}), h, s, last_expect, to))
    if m["close_button"] is not None:
        steps.append(PlanStep("close_item_menu", frozenset({m["close_button"]}), h, s, m["play_label"], to))
    return steps if len(steps) <= m["max_steps"] else []


class PlanRunner:
    """Walks a plan one key per call. Pure: time comes from ctx.now. step(ctx) returns a Move (a tap, or a short
    settling wait inside the menu) or None when the plan has finished or failed (see `failed`)."""

    def __init__(self, steps):
        self.steps = tuple(steps)
        self.i = 0
        self.sent_at = None
        self.failed = None

    @property
    def finished(self) -> bool:
        return self.failed is None and self.i >= len(self.steps)

    @property
    def active(self) -> bool:
        return self.failed is None and self.i < len(self.steps)

    def step(self, ctx):
        if not self.active:
            return None
        s = self.steps[self.i]
        if self.sent_at is None:
            self.sent_at = ctx.now
            return Move("tap", s.buttons, s.hold_s, f"menu plan: {s.name}")
        elapsed = ctx.now - self.sent_at
        if s.settle_s - elapsed > 0.02:  # (small tolerance: float time, and a wait shorter than a frame is pointless)
            return wait(
                max(0.05, min(s.settle_s - elapsed, 0.3)), f"exception:menu settle after {s.name} (game paused in menu)"
            )
        if s.expect is not None and ctx.label is not None and ctx.label != s.expect:
            if elapsed < s.timeout_s:
                return wait(0.2, f"exception:menu waits for {s.expect!r} after {s.name}")
            self.failed = f"{s.name}: expected {s.expect!r}, saw {ctx.label!r}"
            return None
        self.i += 1
        self.sent_at = None
        return self.step(ctx)


# =====================================================================================================================
@register
class CrawlLow(Skill, _Blocked):
    name = "crawl_low"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Go down to the crouch or prone stance before a low section (a rectangle with an exit point), walk "
        "through it and stand up again afterwards, reading the stance from memory.",
        "when": "The stage has a configured section and the player is inside it or within lead_in units of it; not "
        "finished yet.",
        "inputs": "position, stage, stance (world inventory or telemetry raw, 0 stand / 1 crouch / 2 prone, PARTIALLY "
        "VERIFIED: 0 and 2 seen), frame label; params sections [{stage, x0, z0, x1, z1, exit}].",
        "outputs": "tap SOUTH (stance key, cooldown between taps, at most max_taps per phase) and move towards the "
        "exit; done once outside the section by lead_out and standing (or the tap budget is spent).",
        "risks": "Whether one SOUTH tap goes stand to crouch to prone and back is UNVERIFIED; sections come from "
        "calibration, none is shipped; a wall in the section blocks the walk (sidestep on the other axis).",
        "source": "trail.py crawl handling (TAP_COOL), world_state stance, research notes (stance does not change "
        "vision, so crawling is for low passages only)",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "sections": [],
        "target_stance": 2,
        "lead_in": 800,
        "lead_out": 600,
        "reach": 450,
        "tap_button": "SOUTH",
        "tap_cooldown_s": 0.6,
        "max_taps": 4,
        "unknown_stance_taps": 1,
        "tap_hold_s": 0.1,
    }

    def reset(self):
        self._blocked_reset()
        self._done_secs = set()  # cross-episode: indexes of sections already passed (forgotten when left behind)
        self._episode_reset()

    def _episode_reset(self):
        self._sec = None
        self._sec_idx = None
        self._inside = False
        self._taps_down = 0
        self._taps_up = 0
        self._last_tap = None
        self._finished = False
        self._stage = None
        self._heading = None
        self._blocked_reset()

    def _find_idx(self, ctx, p):
        """(index, section) of the first configured section near p that was not passed yet, else (None, None)."""
        s = stage_of(ctx)
        for i, sec in enumerate(self.params["sections"]):
            if i in self._done_secs:
                continue
            if sec.get("stage") in (None, s) and _in_rect(p, sec, self.params["lead_in"]):
                return i, sec
        return None, None

    def _find(self, ctx, p):
        return self._find_idx(ctx, p)[1]

    def observe(self, ctx):
        p = pos2d(ctx)
        if p is not None and self._done_secs:
            secs = self.params["sections"]
            self._done_secs = {
                i for i in self._done_secs if i < len(secs) and _in_rect(p, secs[i], self.params["lead_in"])
            }

    def on_exit(self, ctx):
        if not self._finished:  # interrupted: forget the half-done episode (the section is not marked passed)
            self._episode_reset()

    def ready(self, ctx):
        p = pos2d(ctx)
        if p is None or not self.params["sections"]:
            return False
        if not is_play(ctx):
            return False
        if self._sec is not None and not self._finished:
            return True
        return self._find_idx(ctx, p)[0] is not None

    def done(self, ctx):
        s = stage_of(ctx)
        changed = bool(self._stage and s and s != self._stage)
        return self._finished or changed

    def _exit_point(self, sec, p):
        if sec.get("exit"):
            return tuple(sec["exit"])
        cx, cz = (sec["x0"] + sec["x1"]) / 2, (sec["z0"] + sec["z1"]) / 2
        if abs(sec["x1"] - sec["x0"]) >= abs(sec["z1"] - sec["z0"]):
            far = max(sec["x0"], sec["x1"]) if p[0] <= cx else min(sec["x0"], sec["x1"])
            return (far, cz)
        far = max(sec["z0"], sec["z1"]) if p[1] <= cz else min(sec["z0"], sec["z1"])
        return (cx, far)

    def _tap(self, ctx, why):
        self._last_tap = ctx.now
        return Move("tap", frozenset({self.params["tap_button"]}), self.params["tap_hold_s"], why)

    def _can_tap(self, ctx):
        return self._last_tap is None or ctx.now - self._last_tap >= self.params["tap_cooldown_s"]

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="crawl_low: no position")
        if self._finished:  # the last episode is over: a new section starts a new one, else stay done
            if self._find_idx(ctx, p)[0] is None:
                return Move("done", why="crawl_low: finished")
            self._episode_reset()
        if self._stage is None:
            self._stage = stage_of(ctx)
        if self.done(ctx):
            return Move("done", why="crawl_low: finished")
        if self._sec is None:
            self._sec_idx, self._sec = self._find_idx(ctx, p)
            if self._sec is None:
                return Move("done", why="crawl_low: not near a configured section")
        sec = self._sec
        if _in_rect(p, sec):
            self._inside = True
        stance = stance_of(ctx)
        outside = not _in_rect(p, sec, self.params["lead_out"])
        want = sec.get("stance", self.params["target_stance"])
        if self._inside and outside:  # past the section: stand up, then done
            cap = self.params["max_taps"] if stance is not None else self.params["unknown_stance_taps"]
            if stance == 0 or self._taps_up >= cap:
                self._finished = True
                self._done_secs.add(self._sec_idx)
                return Move("done", why="crawl_low: section passed")
            if self._can_tap(ctx):
                self._taps_up += 1
                return self._tap(ctx, "crawl_low: stand up after the section")
        elif (
            stance != want
            and self._taps_down
            < (self.params["max_taps"] if stance is not None else self.params["unknown_stance_taps"])
            and self._can_tap(ctx)
        ):
            if stance is None or stance < want:
                self._taps_down += 1
                return self._tap(ctx, f"crawl_low: stance {stance} -> {want}")
        exit_pt = self._exit_point(sec, p)
        if self._heading is None:
            self._heading = buttons_dir(steer(p, exit_pt, self.params["diag"])) or (1, 0)
        self._note_move(p)
        if _dist(p, exit_pt) < self.params["reach"]:  # at the exit but not yet past the margin: keep the heading
            d = self._heading
            if self._is_blocked(d):
                d = self._walk_dir(p, exit_pt)
        else:
            d = self._walk_dir(p, exit_pt)
        self._remember(p, d)
        return _mv(dir_buttons(d), self.params["hold_s"], "crawl_low: walk through the low section")


# =====================================================================================================================
@register
class AvoidVisionCone(Skill, _Blocked):
    name = "avoid_vision_cone"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Sidestep out of every guard's vision cone, computed from the guard's position and yaw and the "
        "research cone (range, vertical band, 45 degree half angle, angle test skipped when very close); picks the "
        "direction that leaves the cone fastest. Never stands still.",
        "when": "Alert is below max_alert (clear or jamming), a known guard's cone covers the player or is within "
        "avoid_margin_deg of it, and the frame is normal play.",
        "inputs": "player position and height, world.enemies (x, y, z, yaw) with the cone params vision_range, "
        "half_angle_deg, min_dist, vert_range; frame label.",
        "outputs": "Move move (one of 8 directions, hold_s); done once every guard is clear_margin_deg outside its cone "
        "(hysteresis) or the alert rose.",
        "risks": "The cone numbers are UNVERIFIED (decompilation, a live read showed a different range); the skill "
        "knows no walls (blocked directions are learned by not moving); walking out of a cone can walk into another "
        "guard's; line-of-sight blocking is ignored, so it is conservative; footsteps noise is not modelled.",
        "source": "research r2-enemy facts (enemy.c vision), world_state yaw convention",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        **CONE_DEFAULTS,
        "avoid_margin_deg": 8.0,
        "clear_margin_deg": 15.0,
        "lookahead": 600,
        "max_alert": 1,
    }

    def reset(self):
        self._blocked_reset()

    def _worst(self, ctx, p=None):
        """Smallest exposure margin over the known guards at p, and that guard's margin list; None without guards."""
        p = p or pos2d(ctx)
        if p is None:
            return None
        py = height_of(ctx)
        ms = [exposure_margin(e, p, py, self.params) for e in guards_of(ctx)]
        ms = [m for m in ms if m is not None]
        return min(ms) if ms else None

    def ready(self, ctx):
        if not is_play(ctx):
            return False
        if alert_level(ctx) > self.params["max_alert"]:
            return False
        w = self._worst(ctx)
        return w is not None and w < self.params["avoid_margin_deg"]

    def done(self, ctx):
        if alert_level(ctx) > self.params["max_alert"]:
            return True
        w = self._worst(ctx)
        return w is None or w >= self.params["clear_margin_deg"]

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="avoid_vision_cone: no position")
        if self.done(ctx):
            return Move("done", why="avoid_vision_cone: out of every cone")
        self._note_move(p)
        py, L = height_of(ctx), self.params["lookahead"]
        guards = guards_of(ctx)
        best, best_s = None, None
        for d in DIRS:
            if self._is_blocked(d):
                continue
            n = math.hypot(*d)
            q = (p[0] + d[0] / n * L, p[1] + d[1] / n * L)
            ms = [m for m in (exposure_margin(e, q, py, self.params) for e in guards) if m is not None]
            if not ms:
                continue
            gain = sum(_dist(q, (e.x, e.z)) - _dist(p, (e.x, e.z)) for e in guards) / (1000.0 * len(guards))
            s = (min(ms), gain)
            if best_s is None or s > best_s:
                best, best_s = d, s
        if best is None:  # every direction learned as blocked: forget and try the one least recently blocked
            self._blocked.clear()
            best = (1, 0)
        self._remember(p, best)
        return _mv(dir_buttons(best), self.params["hold_s"], "avoid_vision_cone: sidestep out of the guard's cone")


# =====================================================================================================================
@register
class HugWallSneak(Skill, _Blocked):
    name = "hug_wall_sneak"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "While a guard is near, walk along the nearest configured wall or cover segment, to its end that "
        "is farther from the guard; first walk up to the wall. Never stands still.",
        "when": "Alert below max_alert, a known guard is within guard_near, and a configured cover segment of this stage "
        "is within wall_reach of the player.",
        "inputs": "position, stage, world.enemies positions; params cover {stage: [{x0, z0, x1, z1}]} (wall segments).",
        "outputs": "Move move toward the wall until within hug_gap, then along the segment toward the far end; done at "
        "the end, when the guard is farther than guard_clear, or on alert.",
        "risks": "No segments are shipped (they must come from calibration); wall-hugging footsteps being silent is "
        "UNVERIFIED research; a guard walking along the same wall is not handled; the game's wall-flatten animation "
        "when pressing into the wall is not modelled.",
        "source": "research r2-enemy facts (wall-hug footsteps silent), trail.py movement handling",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "cover": {},
        "guard_near": 8000,
        "guard_clear": 10000,
        "wall_reach": 1500,
        "hug_gap": 150,
        "end_reach": 300,
        "max_alert": 1,
    }

    def reset(self):
        self._blocked_reset()
        self._seg = None
        self._finished = False
        self._spent = set()  # cross-episode: segments whose far end was reached, forgotten once the guard is clear

    def _segments(self, ctx):
        segs = [
            ((s["x0"], s["z0"]), (s["x1"], s["z1"])) for s in (self.params["cover"].get(stage_of(ctx) or "", []) or [])
        ]
        return [sg for sg in segs if sg not in self._spent]

    def _end_episode(self):
        self._seg = None
        self._blocked_reset()

    def observe(self, ctx):
        if self._spent:
            _, gd = nearest_guard(ctx)
            if gd is None or gd > self.params["guard_clear"] or alert_level(ctx) > self.params["max_alert"]:
                self._spent.clear()

    def on_exit(self, ctx):
        if not self._finished:
            self._end_episode()

    def _nearest_segment(self, ctx, p):
        best, bd = None, None
        for a, b in self._segments(ctx):
            d = _dist(p, closest_on_segment(p, a, b))
            if bd is None or d < bd:
                best, bd = (a, b), d
        return best, bd

    def ready(self, ctx):
        p = pos2d(ctx)
        if p is None or alert_level(ctx) > self.params["max_alert"]:
            return False
        _, gd = nearest_guard(ctx, p)
        if gd is None or gd > self.params["guard_near"]:
            return False
        seg, sd = self._nearest_segment(ctx, p)
        return seg is not None and sd <= self.params["wall_reach"]

    def done(self, ctx):
        if self._finished or alert_level(ctx) > self.params["max_alert"]:
            return True
        _, gd = nearest_guard(ctx)
        return gd is None or gd > self.params["guard_clear"]

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="hug_wall_sneak: no position")
        if self._finished:  # the last episode reached its wall end: a fresh episode picks the nearest unspent wall
            self._finished = False
            self._end_episode()
        if self.done(ctx):
            self._end_episode()
            return Move("done", why="hug_wall_sneak: guard clear or alert")
        if self._seg is None:
            self._seg, _ = self._nearest_segment(ctx, p)
            if self._seg is None:
                return Move("done", why="hug_wall_sneak: no cover segment on this stage")
        a, b = self._seg
        g, _ = nearest_guard(ctx, p)
        far = max((a, b), key=lambda e: _dist(e, (g.x, g.z)) if g is not None else 0.0)
        if _dist(p, far) < self.params["end_reach"]:
            self._finished = True
            self._spent.add(self._seg)
            self._seg = None
            return Move("done", why="hug_wall_sneak: reached the end of the cover")
        self._note_move(p)
        q = closest_on_segment(p, a, b)
        if _dist(p, q) > self.params["hug_gap"]:
            target, why = q, "hug_wall_sneak: walk up to the wall"
        else:
            target, why = far, "hug_wall_sneak: slide along the wall away from the guard"
        d = self._walk_dir(p, target)
        self._remember(p, d)
        return _mv(dir_buttons(d), self.params["hold_s"], why)


# =====================================================================================================================
class _MenuSkill(Skill):
    """Shared menu plan handling for skills that use the item menu."""

    def _menu_setup(self):
        self.menu = menu_config(self.params.get("menu"))

    def _plan_for(self, ctx, target):
        inv = inventory_of(ctx)
        return plan_item_menu(target, getattr(inv, "items", {}) or {}, equipped_item(ctx), self.menu)


@register
class HideInBox(_MenuSkill):
    name = "hide_in_box"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Equip a box through the item menu and stay hidden ONLY while a guard passes (explicit, time-bounded "
        "exception to the never-stand-still rule), then take the box off again.",
        "when": "Alert is clear, a box item is owned, a guard is within trigger_dist and its cone is near the player "
        "(or it is within trigger_close), and the cooldown since the last hide has passed (a second guard pass in the "
        "same stage is handled again after the cooldown; a failed menu plan is not retried).",
        "inputs": "inventory items and equipped item, player position, world.enemies (x, z, yaw), alert, frame label; "
        "params box_items, trigger_dist, trigger_close, clear_dist, clear_s, hide_max_s, kick_dist, menu {key map}.",
        "outputs": "menu plan taps (equip), short waits tagged 'exception:hidden' (each <= hide_wait_s), then the menu "
        "plan again to un-equip; done when the guard has been away clear_s, after hide_max_s, on alert, or when a guard "
        "comes within kick_dist (a close guard kicks the box).",
        "risks": "The item menu key map and that selecting the equipped item un-equips are UNVERIFIED; a box only "
        "hides a stationary player (research: moving over 50 units breaks it), so the hidden phase sends nothing; "
        "the brain's max_waits (default 4 in a row) will call the hidden phase stalled unless raised or exempted.",
        "source": "research r2-enemy facts (stationary box ignored unless moved, kick within 1500), "
        "knowledge/doors_items.md (item menu equips items)",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **CONE_DEFAULTS,
        "box_items": ["BoxA", "BoxB", "BoxC"],
        "trigger_dist": 4500,
        "trigger_close": 2500,
        "expose_margin_deg": 25.0,
        "clear_dist": 7000,
        "clear_s": 1.0,
        "hide_max_s": 15.0,
        "kick_dist": 1500,
        "cooldown_s": 20.0,
        "max_alert": 0,
        "hide_wait_s": 0.3,
        "menu": dict(DEFAULT_MENU),
    }

    def reset(self):
        self._menu_setup()
        self._ended_at = None  # cross-episode: when the last hide ended (the cooldown gates the next one)
        self.failed = None  # a failed menu plan is not retried: the key map is probably wrong
        self._episode_reset()

    def _episode_reset(self):
        self._phase = "idle"  # idle | equip | hidden | unequip | finished
        self._plan = None
        self._box = None
        self._we_equipped = False
        self._hide_t0 = None
        self._clear_since = None

    def _box_owned(self, ctx):
        inv = inventory_of(ctx)
        items = getattr(inv, "items", None) or {}
        return next((b for b in self.params["box_items"] if b in items), None)

    def _guard_passing(self, ctx, p):
        py = height_of(ctx)
        for e in guards_of(ctx):
            if e.y is not None and py is not None and abs(e.y - py) > self.params["vert_range"]:
                continue  # another floor
            d = _dist(p, (e.x, e.z))
            if d <= self.params["trigger_close"]:
                return True
            if d <= self.params["trigger_dist"]:
                m = exposure_margin(e, p, py, self.params)
                if m is not None and m < self.params["expose_margin_deg"]:
                    return True
        return False

    def ready(self, ctx):
        if self._phase in ("equip", "hidden", "unequip"):
            return True
        p = pos2d(ctx)
        if p is None or self.failed:  # (a finished episode counts as idle: only the cooldown gates the next one)
            return False
        if self._ended_at is not None and ctx.now - self._ended_at < self.params["cooldown_s"]:
            return False
        if alert_level(ctx) > self.params["max_alert"] or not is_play(ctx):
            return False
        return self._box_owned(ctx) is not None and self._guard_passing(ctx, p)

    def done(self, ctx):
        return self._phase == "finished"

    def _finish(self, ctx, why):
        self._phase = "finished"
        self._ended_at = ctx.now
        return Move("done", why=f"hide_in_box: {why}")

    def _leave(self, ctx, why):
        """Leave the box: take it off through the menu when this skill put it on, else finish."""
        if self._we_equipped and self._box:
            plan = self._plan_for(ctx, self._box)
            if plan:
                self._plan, self._phase, self._we_equipped = PlanRunner(plan), "unequip", False
                return self.step(ctx)
        return self._finish(ctx, why)

    def step(self, ctx):
        p = pos2d(ctx)
        if self._phase == "finished":
            if not self.ready(ctx):  # nothing new to hide from (or still cooling down): stay done
                return Move("done", why="hide_in_box: finished")
            self._episode_reset()
        if self._phase == "idle":
            box = self._box_owned(ctx)
            if box is None:
                return Move("done", why="hide_in_box: no box item owned")
            self._box = box
            if equipped_item(ctx) == box:
                self._phase, self._hide_t0 = "hidden", ctx.now
            else:
                plan = self._plan_for(ctx, box)
                if not plan:
                    self.failed = "no plan"
                    return self._finish(ctx, "cannot plan the item menu")
                self._plan, self._phase = PlanRunner(plan), "equip"
        if self._phase in ("equip", "unequip"):
            mv = self._plan.step(ctx)
            if mv is not None:
                return mv
            if self._plan.failed:
                self.failed = self._plan.failed
                return self._finish(ctx, f"menu plan failed ({self._plan.failed})")
            if self._phase == "unequip":
                return self._finish(ctx, "box taken off")
            self._phase, self._hide_t0, self._clear_since, self._we_equipped = "hidden", ctx.now, None, True
        # hidden: the one allowed standing still, bounded in time and by the guard's presence
        if alert_level(ctx) > self.params["max_alert"]:
            return self._finish(ctx, "alert while hidden, hand over to evade_alert")
        _, gd = nearest_guard(ctx, p)
        if gd is not None and gd < self.params["kick_dist"]:
            return self._finish(ctx, "guard within kick distance, leave the box")
        if ctx.now - self._hide_t0 >= self.params["hide_max_s"]:
            return self._leave(ctx, "hide time budget used")
        if gd is None or gd > self.params["clear_dist"]:
            if self._clear_since is None:
                self._clear_since = ctx.now
            if ctx.now - self._clear_since >= self.params["clear_s"]:
                return self._leave(ctx, "guard has passed")
        else:
            self._clear_since = None
        return wait(self.params["hide_wait_s"], "exception:hidden in the box while a guard passes (time-bounded)")


# =====================================================================================================================
@register
class HealWhenLow(_MenuSkill):
    name = "heal_when_low"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Use a ration through the item menu when life is below a threshold and no guard is near; the key "
        "sequence is a plan with an expected state after each step.",
        "when": "Life fraction below life_low_frac, the heal item is owned (count > 0), alert is clear, no known guard "
        "within safe_dist, attempts left and the cooldown passed.",
        "inputs": "life and max_life, inventory items, player position, world.enemies, alert, frame label; params "
        "life_low_frac, heal_item, safe_dist, max_attempts, cooldown_s, menu {key map}.",
        "outputs": "menu plan taps and short menu settling waits; done after the plan; outcome (ok / no_effect / "
        "failed) is judged check_after_s later from life and the item count.",
        "risks": "The item menu key map is UNVERIFIED, so is that selecting a ration uses it at once; the menu pauses "
        "the game only if the game does so (UNVERIFIED); a guard appearing during the plan is not handled before the "
        "plan ends (the plan is short).",
        "source": "knowledge/memory_notes.md (item counts, ration capacity), world_state ITEM_NAMES",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        "life_low_frac": 0.5,
        "heal_item": "Ration",
        "safe_dist": 9000,
        "max_attempts": 2,
        "cooldown_s": 20.0,
        "check_after_s": 1.5,
        "max_alert": 0,
        "menu": dict(DEFAULT_MENU),
    }

    def reset(self):
        self._menu_setup()
        self._plan = None
        self._attempts = 0
        self._last_end = None
        self._pending = None  # (life_before, count_before, t_end)
        self._finished_plan = False
        self.outcome = None
        self.failed = None

    def observe(self, ctx):
        if self._pending is not None and ctx.now - self._pending[2] >= self.params["check_after_s"]:
            lf, cnt, _ = self._pending
            cur_lf, cur_cnt = life_frac(ctx), owned_count(ctx, self.params["heal_item"])
            if cur_lf is None or lf is None:
                self.outcome = "no_effect"
            else:
                self.outcome = "ok" if (cur_lf > lf or cur_cnt < cnt) else "no_effect"
            self._pending = None

    def ready(self, ctx):
        if self._plan is not None and self._plan.active:
            return True
        lf = life_frac(ctx)
        p = pos2d(ctx)
        if lf is None or lf >= self.params["life_low_frac"] or self._attempts >= self.params["max_attempts"]:
            return False
        if alert_level(ctx) > self.params["max_alert"] or not is_play(ctx):
            return False
        if self._last_end is not None and ctx.now - self._last_end < self.params["cooldown_s"]:
            return False
        if owned_count(ctx, self.params["heal_item"]) <= 0:
            return False
        if p is not None:
            _, gd = nearest_guard(ctx, p)
            if gd is not None and gd < self.params["safe_dist"]:
                return False
        return True

    def done(self, ctx):
        return self._finished_plan

    def step(self, ctx):
        if self._plan is None:
            plan = self._plan_for(ctx, self.params["heal_item"])
            if not plan:
                self._attempts = self.params["max_attempts"]
                return Move("done", why="heal_when_low: heal item not owned or plan too long")
            self._plan, self._finished_plan = PlanRunner(plan), False
            self._attempts += 1
            self._before = (life_frac(ctx), owned_count(ctx, self.params["heal_item"]))
        mv = self._plan.step(ctx)
        if mv is not None:
            return mv
        self._last_end = ctx.now
        if self._plan.failed:
            self.failed = self._plan.failed
            self.outcome = "failed"
        else:
            self._pending = (*self._before, ctx.now)
        self._plan, self._finished_plan = None, True
        return Move("done", why="heal_when_low: menu plan finished")


# =====================================================================================================================
@register
class EvadeAlert(Skill, _Blocked):
    name = "evade_alert"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "While the alert is 3 (alert) or 2 (evasion), move away from the known guards, towards known cover "
        "when a cover point is closer to safety, else straight away; never stands still. Ends when the alert clears.",
        "when": "The alert reading (memory, world state or the frame label) is in alert_levels.",
        "inputs": "alert, position, world.enemies (x, z), stage; params cover_points {stage: [[x, z]]}, cover_reach, "
        "cover_gain, cover_arrive, max_s; crumbs of positions walked while clear (observe).",
        "outputs": "Move move (8 directions); done when the alert is 0 or after max_s.",
        "risks": "Cover points are not shipped (calibration); no map, so a dead end is only found by being blocked; the "
        "game's evasion timer (300 ticks, UNVERIFIED) keeps guards searching after the player is out of sight; "
        "overlaps flee_along_crumbs, the brain's priority decides which runs.",
        "source": "research r2-enemy facts (alert machine, evasion timer), skills/navigate.py FleeAlongCrumbs (crumbs)",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "alert_levels": [2, 3],
        "cover_points": {},
        "cover_reach": 6000,
        "cover_gain": 500,
        "cover_arrive": 400,
        "max_s": 60.0,
        "crumb_spacing": 250,
        "max_crumbs": 40,
        "crumb_reach": 250,
    }

    def reset(self):
        self._blocked_reset()
        self._crumbs = deque(maxlen=self.params["max_crumbs"])
        self._t0 = None

    def _end_episode(self):
        """The alert episode is over: the next one gets a fresh time budget and no stale blocked directions."""
        self._t0 = None
        self._blocked_reset()

    def on_exit(self, ctx):
        self._end_episode()

    def observe(self, ctx):
        p = pos2d(ctx)
        if alert_level(ctx) == 0 and self._t0 is not None:
            self._end_episode()
        if p is not None and alert_level(ctx) == 0:
            if not self._crumbs or _dist(self._crumbs[-1], p) >= self.params["crumb_spacing"]:
                self._crumbs.append(p)

    def ready(self, ctx):
        return alert_level(ctx) in self.params["alert_levels"] and pos2d(ctx) is not None

    def done(self, ctx):
        if alert_level(ctx) == 0:
            return True
        return self._t0 is not None and ctx.now - self._t0 >= self.params["max_s"]

    def _away(self, ctx, p):
        gs = guards_of(ctx)
        if not gs:
            return None
        vx = vz = 0.0
        for e in gs:
            d = max(_dist(p, (e.x, e.z)), 1.0)
            vx += (p[0] - e.x) / d / d
            vz += (p[1] - e.z) / d / d
        return (vx, vz) if (vx or vz) else None

    def _cover_target(self, ctx, p):
        pts = self.params["cover_points"].get(stage_of(ctx) or "", []) or []
        gs = guards_of(ctx)
        if not pts or not gs:
            return None
        my_gd = min(_dist(p, (e.x, e.z)) for e in gs)
        best, bs = None, None
        for c in pts:
            c = (c[0], c[1])
            pd = _dist(p, c)
            if pd < self.params["cover_arrive"] or pd > self.params["cover_reach"]:
                continue
            cg = min(_dist(c, (e.x, e.z)) for e in gs)
            if cg < my_gd + self.params["cover_gain"]:
                continue
            s = cg - 0.5 * pd
            if bs is None or s > bs:
                best, bs = c, s
        return best

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="evade_alert: no position")
        if self._t0 is None:
            self._t0 = ctx.now
        if self.done(ctx):
            if alert_level(ctx) == 0:
                self._end_episode()
            return Move("done", why="evade_alert: alert cleared or time budget used")
        self._note_move(p)
        cov = self._cover_target(ctx, p)
        away = self._away(ctx, p)
        if cov is not None:
            want, why = (cov[0] - p[0], cov[1] - p[1]), "evade_alert: head for cover"
        elif away is not None:
            want, why = away, "evade_alert: move away from the guards"
        else:
            pop_reached(self._crumbs, p, self.params["crumb_reach"])
            if self._crumbs:
                c = self._crumbs[-1]
                want, why = (c[0] - p[0], c[1] - p[1]), "evade_alert: back out along the clear crumbs"
            else:
                return Move("done", why="evade_alert: no guards, cover or crumbs known")
        n = math.hypot(*want) or 1.0
        best, bs = None, None
        for d in DIRS:
            if self._is_blocked(d):
                continue
            s = (d[0] * want[0] + d[1] * want[1]) / (n * math.hypot(*d))
            if bs is None or s > bs:
                best, bs = d, s
        if best is None:
            self._blocked.clear()
            best = (1, 0)
        self._remember(p, best)
        return _mv(dir_buttons(best), self.params["hold_s"], why)


# =====================================================================================================================
@register
class PassDoor(_MenuSkill, _Blocked):
    name = "pass_door"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Walk through the nearest door when the equipped card level meets the door's requirement (an "
        "injected table); equip the card through the item menu first when it is not the equipped item.",
        "when": "A door is within approach_dist, its requirement is known (requirements table or the door's card_level) "
        "and the owned card level is at least that; a level-0 door needs no card.",
        "inputs": "world.doors (id, x, z, card_level), inventory card_level, items, equipped item, position, stage; "
        "params requirements {door key: level} with keys the door id, 'stage@x,z' or the stage name only for one door, "
        "approach_dist, through_dist, reach, timeout_s, equip_card, menu {key map}.",
        "outputs": "menu plan taps when the card must be equipped, then moves to the door and through it (through_dist "
        "beyond); done when through, on a stage change or after timeout_s. blocked_reason says why it is not ready.",
        "risks": "Door requirements are not in memory (the check is in the stage script), so the table must be filled "
        "from the knowledge pack and is UNVERIFIED; door open state is not read; the item menu key map is UNVERIFIED; "
        "no map, so walls between the player and the door are only found by being blocked.",
        "source": "knowledge/doors_keycards.json and doors_items.md (a level N card opens doors <= N, the card must be "
        "equipped), world_state Door",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "requirements": {},
        "approach_dist": 3000,
        "through_dist": 1500,
        "reach": 300,
        "timeout_s": 25.0,
        "equip_card": True,
        "card_item": "Card",
        "menu": dict(DEFAULT_MENU),
    }

    def reset(self):
        self._menu_setup()
        self._passed = set()  # cross-episode: (x, z) of doors already handled, forgotten once the player is far away
        self.blocked_reason = None
        self.failed = None
        self._episode_reset()

    def _episode_reset(self):
        self._blocked_reset()
        self._plan = None
        self._door = None  # (x, z, key)
        self._origin = None
        self._t0 = None
        self._stage = None
        self._finished = False
        self._equip_tried = False

    def _end(self, why, failed=None):
        """Finish the episode (through, timed out or failed) and remember the door so it is not picked again at once."""
        if failed:
            self.failed = failed
        if self._door is not None:
            self._passed.add((self._door[0], self._door[1]))
        self._finished = True
        return Move("done", why=why)

    def observe(self, ctx):
        p = pos2d(ctx)
        if p is not None and self._passed:
            self._passed = {d for d in self._passed if _dist(p, d) <= self.params["approach_dist"]}

    def on_exit(self, ctx):
        if not self._finished:
            self._episode_reset()

    def requirement(self, door, stage):
        """Card level the door needs, from the injected table (by id, then 'stage@x,z'), else the door's own
        card_level; None when unknown."""
        req = self.params["requirements"]
        for k in (str(door.id), f"{stage}@{door.x},{door.z}"):
            if k in req:
                return req[k]
        return getattr(door, "card_level", None)

    def _pick(self, ctx, p):
        best, bd = None, None
        for dr in getattr(ctx.world, "doors", None) or ():
            if dr.x is None or dr.z is None or (dr.x, dr.z) in self._passed:
                continue
            d = _dist(p, (dr.x, dr.z))
            if bd is None or d < bd:
                best, bd = dr, d
        return best, bd

    def ready(self, ctx):
        self.blocked_reason = None
        if self._door is not None and not self._finished:
            return True
        p = pos2d(ctx)
        if p is None or not is_play(ctx):
            return False
        dr, d = self._pick(ctx, p)
        if dr is None or d > self.params["approach_dist"]:
            return False
        req = self.requirement(dr, stage_of(ctx))
        if req is None:
            self.blocked_reason = "door requirement unknown"
            return False
        if req <= 0:
            return True
        inv = inventory_of(ctx)
        lvl = getattr(inv, "card_level", None) if inv is not None else None
        if lvl is None:
            self.blocked_reason = "card level unknown"
            return False
        if lvl < req:
            self.blocked_reason = f"card level {lvl} below the door's {req}"
            return False
        if equipped_item(ctx) != self.params["card_item"] and not (
            self.params["equip_card"] and inv.owns(self.params["card_item"])
        ):
            self.blocked_reason = "card not equipped and cannot be equipped"
            return False
        return True

    def done(self, ctx):
        s = stage_of(ctx)
        return self._finished or bool(self._stage and s and s != self._stage)

    def step(self, ctx):
        p = pos2d(ctx)
        if p is None:
            return Move("stop", why="pass_door: no position")
        if self._finished:  # the last door is handled: another door starts a new episode, else stay done
            if not self.ready(ctx):
                return Move("done", why="pass_door: through the door or stage changed")
            self._episode_reset()
            self.failed = None
        if self._stage is None:
            self._stage = stage_of(ctx)
        if self.done(ctx):
            return Move("done", why="pass_door: through the door or stage changed")
        if self._t0 is None:
            self._t0 = ctx.now
        if ctx.now - self._t0 > self.params["timeout_s"]:
            return self._end("pass_door: time budget used", "timeout")
        if self._door is None:
            dr, d = self._pick(ctx, p)
            if dr is None:
                return Move("done", why="pass_door: no door known")
            req = self.requirement(dr, self._stage) or 0
            self._door = (dr.x, dr.z, req)
            self._origin = p
        dx, dz, req = self._door
        if req > 0 and equipped_item(ctx) != self.params["card_item"] and not self._equip_tried:
            if self._plan is None:
                plan = self._plan_for(ctx, self.params["card_item"]) if self.params["equip_card"] else []
                if not plan:
                    return self._end("pass_door: card cannot be equipped", "cannot equip the card")
                self._plan = PlanRunner(plan)
            mv = self._plan.step(ctx)
            if mv is not None:
                return mv
            if self._plan.failed:
                return self._end(f"pass_door: menu plan failed ({self._plan.failed})", self._plan.failed)
            self._equip_tried = True  # plan done; the equipped reading may lag, do not repeat it
        door = (dx, dz)
        ox, oz = self._origin
        n = _dist(self._origin, door) or 1.0
        through = (dx + (dx - ox) / n * self.params["through_dist"], dz + (dz - oz) / n * self.params["through_dist"])
        passed = ((p[0] - dx) * (dx - ox) + (p[1] - dz) * (dz - oz)) / n >= self.params["through_dist"] - self.params[
            "reach"
        ]
        if passed:
            return self._end("pass_door: through the door")
        target = through if _dist(p, door) < self.params["reach"] * 2 or self._passed_door(p, door) else door
        self._note_move(p)
        d = self._walk_dir(p, target)
        self._remember(p, d)
        return _mv(dir_buttons(d), self.params["hold_s"], "pass_door: walk to and through the door")

    def _passed_door(self, p, door):
        ox, oz = self._origin
        return (p[0] - door[0]) * (door[0] - ox) + (p[1] - door[1]) * (door[1] - oz) > 0


# =====================================================================================================================
@register
class TakeElevator(Skill, _Blocked):
    name = "take_elevator"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Walk into the lift, make the floor choice on its panel (a key plan) and ride until the stage "
        "changes.",
        "when": "The stage has a configured lift and the player is not done yet.",
        "inputs": "position, stage, frame label; params elevators {stage: {entry [x, z], inside [x, z], choice "
        "(a button name or null)}}, panel_button, panel_settle_s, ride_s, walk_reach.",
        "outputs": "moves to entry then inside; then taps panel_button, choice, panel_button (each followed by a "
        "settling wait tagged exception); then short waits tagged 'exception:lift ride' up to ride_s; done when the "
        "stage changes or ride_s passed.",
        "risks": "The whole panel interaction (buttons, order, whether a choice exists at all) is UNVERIFIED; lift "
        "positions are not shipped (calibration); the brain's max_waits stalls a long ride unless raised; a floor "
        "label is not read, so the choice cannot be confirmed.",
        "source": "none measured: designed from the existing nav notes; engineering/STEALTH-SKILLS.md",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "elevators": {},
        "walk_reach": 400,
        "panel_button": "EAST",
        "panel_settle_s": 0.5,
        "panel_hold_s": 0.1,
        "ride_s": 15.0,
        "ride_wait_s": 0.5,
    }

    def reset(self):
        self._blocked_reset()
        self._phase = "entry"  # entry | inside | panel | ride | finished
        self._plan = None
        self._stage = None
        self._ride_t0 = None
        self._finished = False
        self.failed = None

    def _spec(self, ctx):
        return (self.params["elevators"] or {}).get(stage_of(ctx) or "")

    def panel_plan(self, choice):
        """The UNVERIFIED panel plan: open the panel, press the choice, confirm."""
        pb = frozenset({self.params["panel_button"]})
        h, s = self.params["panel_hold_s"], self.params["panel_settle_s"]
        steps = [PlanStep("panel_open", pb, h, s)]
        if choice:
            steps.append(PlanStep("panel_choice", frozenset({choice}), h, s))
        steps.append(PlanStep("panel_confirm", pb, h, s))
        return steps

    def ready(self, ctx):
        if self._finished:
            return False
        if self._phase in ("panel", "ride", "inside"):
            return True
        return self._spec(ctx) is not None and pos2d(ctx) is not None and is_play(ctx)

    def done(self, ctx):
        s = stage_of(ctx)
        return self._finished or bool(self._stage and s and s != self._stage and self._phase in ("panel", "ride"))

    def _walk(self, p, target, why):
        self._note_move(p)
        d = self._walk_dir(p, target)
        self._remember(p, d)
        return _mv(dir_buttons(d), self.params["hold_s"], why)

    def step(self, ctx):
        p = pos2d(ctx)
        if self._stage is None:
            self._stage = stage_of(ctx)
        if self.done(ctx):
            self._finished = True
            return Move("done", why="take_elevator: stage changed, ride over")
        spec = self._spec(ctx) or ({} if self._phase in ("ride", "finished") else None)
        if spec is None:
            return Move("done", why="take_elevator: no lift configured for this stage")
        if self._phase in ("entry", "inside") and p is None:
            return Move("stop", why="take_elevator: no position")
        if self._phase == "entry":
            if _dist(p, tuple(spec["entry"])) < self.params["walk_reach"]:
                self._phase = "inside"
            else:
                return self._walk(p, tuple(spec["entry"]), "take_elevator: walk to the lift entrance")
        if self._phase == "inside":
            if _dist(p, tuple(spec["inside"])) < self.params["walk_reach"]:
                self._phase, self._plan = "panel", PlanRunner(self.panel_plan(spec.get("choice")))
            else:
                return self._walk(p, tuple(spec["inside"]), "take_elevator: walk into the lift")
        if self._phase == "panel":
            mv = self._plan.step(ctx)
            if mv is not None:
                return mv
            if self._plan.failed:
                self.failed = self._plan.failed
                self._finished = True
                return Move("done", why="take_elevator: panel plan failed")
            self._phase, self._ride_t0 = "ride", ctx.now
        if self._phase == "ride":
            if ctx.now - self._ride_t0 >= self.params["ride_s"]:
                self._finished = True
                return Move("done", why="take_elevator: ride time used")
            return wait(self.params["ride_wait_s"], "exception:lift ride (bounded by ride_s)")
        return Move("done", why="take_elevator: finished")


# =====================================================================================================================
@register
class SkipCodec(Skill):
    name = "skip_codec"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Tap the action key (EAST) to advance a Codec call or a black screen while the player is not moving.",
        "when": "The frame label is 'codec' or 'black' and the position has not changed for still_s (a codec label "
        "alone is enough when no position is available).",
        "inputs": "frame label, position history (observe, with ctx.now); params labels, still_s, still_eps, max_taps, "
        "tap_button.",
        "outputs": "tap EAST (tap_hold_s); at most max_settle_waits short waits tagged exception while the player is "
        "still moving under the label, then done; done when the label is gone or after max_taps in a row.",
        "risks": "EAST is the action / punch key in play, so the skill refuses to tap when the label is not codec or "
        "black, or the player moved; a black frame can also be a death or load screen where the tap does nothing; "
        "the 'continue' screen is deliberately NOT handled here (START confirms it).",
        "source": "task knowledge: EAST = Space = action and skips Codec text; scene_watch labels",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        "labels": ["codec", "black"],
        "unknown_pos_labels": ["codec"],
        "still_s": 0.4,
        "still_eps": 30,
        "max_taps": 200,
        "max_settle_waits": 10,
        "tap_button": "EAST",
        "tap_hold_s": 0.08,
    }

    def reset(self):
        self._hist = deque(maxlen=64)  # (now, (x, z))
        self._taps = 0
        self._waits = 0

    def observe(self, ctx):
        p = pos2d(ctx)
        if p is not None:
            self._hist.append((ctx.now, p))
        if ctx.label not in self.params["labels"]:
            self._taps = 0
            self._waits = 0

    def _still(self, ctx, p):
        """True when the position has been within still_eps for at least still_s up to now."""
        oldest = None
        for t, q in reversed(self._hist):
            if _dist(q, p) > self.params["still_eps"]:
                break
            oldest = t
        return oldest is not None and ctx.now - oldest >= self.params["still_s"]

    def ready(self, ctx):
        if ctx.label not in self.params["labels"] or self._taps >= self.params["max_taps"]:
            return False
        p = pos2d(ctx)
        if p is None:
            return ctx.label in self.params["unknown_pos_labels"]
        return self._still(ctx, p)

    def done(self, ctx):
        return ctx.label not in self.params["labels"] or self._taps >= self.params["max_taps"]

    def step(self, ctx):
        if self.done(ctx):
            return Move("done", why="skip_codec: the screen has moved on")
        if not self.ready(ctx):  # label up but the player may be moving: never press the action key then
            p = pos2d(ctx)
            if p is not None and not self._still(ctx, p):
                self._waits += 1
                if self._waits > self.params["max_settle_waits"]:
                    return Move("done", why="skip_codec: the player keeps moving, gave up waiting")
                return wait(0.2, "exception:codec label but the player is still moving, waiting for it to settle")
            return Move("done", why="skip_codec: not safe to tap")
        self._taps += 1
        self._waits = 0
        return Move("tap", frozenset({self.params["tap_button"]}), self.params["tap_hold_s"], "skip_codec: advance")


# =====================================================================================================================
@register
class WaterSurface(Skill, _Blocked):
    name = "water_surface"
    evidence = "UNVERIFIED"
    annotation = {
        "summary": "Leave the water (or any oxygen-draining place) when oxygen is below a margin by retracing the "
        "positions walked while oxygen was still high, up to the surface height; never stands still.",
        "when": "Oxygen is known and below o2_leave (or the skill is already running and oxygen is not yet back at "
        "o2_refill). The height is not used: a gas room drains oxygen on dry land too.",
        "inputs": "oxygen (world o2 or telemetry raw), position and height, stage; crumbs recorded while oxygen >= "
        "crumb_o2 (observe); params o2_leave, o2_refill, surface_points {stage: [[x, z]]}.",
        "outputs": "Move move toward the newest crumb not yet reached (or the nearest surface point when there are "
        "no crumbs); done when oxygen is back at o2_refill or no route is known (then 'done' with a reason).",
        "risks": "Oxygen full = 1024 comes from one human run (UNVERIFIED); there is no surface-height test (a height "
        "test would end the skill at once in a gas room); the same "
        "reading also drops in gas rooms, where retracing is also right; no vertical control exists, so 'ascend' is "
        "only reached by walking the recorded route; overlaps trail Nav's own oxygen exit and flee_along_crumbs.",
        "source": "trail.py (O2_PANIC, O2_REFILL, oxygen exit), research (gas zone drains oxygen)",
        "verified_by": "SYNTHETIC tests only (tests/agent_eval/test_skills_stealth.py); not run in the live game.",
    }
    DEFAULTS = {
        **COMMON_DEFAULTS,
        "o2_leave": 750,
        "o2_refill": 990,
        "crumb_o2": 900,
        "crumb_spacing": 300,
        "max_crumbs": 120,
        "crumb_reach": 250,
        "surface_points": {},
    }

    def reset(self):
        self._blocked_reset()
        self._crumbs = deque(maxlen=self.params["max_crumbs"])
        self._active = False

    def observe(self, ctx):
        o2, p = oxygen(ctx), pos2d(ctx)
        if o2 is None or p is None or o2 < self.params["crumb_o2"]:
            return
        if not self._crumbs or _dist(self._crumbs[-1][0], p) >= self.params["crumb_spacing"]:
            self._crumbs.append((p, height_of(ctx)))

    def ready(self, ctx):
        o2 = oxygen(ctx)
        if o2 is None or pos2d(ctx) is None or not is_play(ctx):
            return False
        return o2 < self.params["o2_leave"] or (self._active and o2 < self.params["o2_refill"])

    def done(self, ctx):
        o2 = oxygen(ctx)
        return o2 is None or o2 >= self.params["o2_refill"]

    def step(self, ctx):
        p = pos2d(ctx)
        o2 = oxygen(ctx)
        if p is None or o2 is None:
            return Move("stop", why="water_surface: no position or oxygen reading")
        if self.done(ctx):
            self._active = False
            return Move("done", why="water_surface: oxygen restored")
        self._active = True
        pop_reached(self._crumbs, p, self.params["crumb_reach"], pos=lambda c: c[0])
        if self._crumbs:
            target, why = self._crumbs[-1][0], "water_surface: retrace the way in"
        else:
            pts = self.params["surface_points"].get(stage_of(ctx) or "", []) or []
            if not pts:
                self._active = False
                return Move("done", why="water_surface: no route to the surface known")
            target, why = (
                min(((c[0], c[1]) for c in pts), key=lambda c: _dist(p, c)),
                "water_surface: go to the surface point",
            )
        self._note_move(p)
        d = self._walk_dir(p, target)
        self._remember(p, d)
        return _mv(dir_buttons(d), self.params["hold_s"], why)


__all__ = [
    "DEFAULT_MENU",
    "PARAMS_PATH",
    "AvoidVisionCone",
    "CrawlLow",
    "EvadeAlert",
    "HealWhenLow",
    "HideInBox",
    "HugWallSneak",
    "PassDoor",
    "PlanRunner",
    "PlanStep",
    "SkipCodec",
    "TakeElevator",
    "WaterSurface",
    "exposure_margin",
    "load_params",
    "plan_item_menu",
    "steer",
]
