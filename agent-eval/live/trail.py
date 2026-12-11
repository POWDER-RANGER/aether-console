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
Height (waypoint "y", the recorded height of the human run; absent = ignored): localisation uses |y - recorded y|, a
waypoint counts as reached only when the height also matches, and a player whose height matches no waypoint near it
for LAYER_STEPS steps is on the WRONG LAYER (e.g. deeper in the flooded pipe than the human was): it retraces along the
crumbs that did match, then re-localises by height. Oxygen: with a per-waypoint human oxygen profile (point "o2", or
build_o2_profile) falling more than O2_MARGIN below it, or below O2_FLOOR anywhere, leaves the water by walking the
trail to the nearest waypoint at or above SURFACE_Y. exit_step() is the same walk for the runner's safe exit
before it stops. After an alert or wrong layer the section is logged and the next approach is varied (VARIANTS:
slower or faster steps, a sidestep at the first retreat), never standing still. The sidestep belongs to the approach
labelled with it: the retreat after an alert that happened during an approach labelled [sidestep] starts sideways.
Variants are chosen by alert events only; a section with an oxygen or wrong-layer event is never approached slower.
The in-step oxygen exit is bounded by O2_EXIT_STEPS; the exit count by O2_LIMIT. Everything here is UNVERIFIED live.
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
LAYER_DY = 500  # a waypoint "matches" the player when |y - recorded y| is within this (and it is within LAYER_NEAR)
LAYER_NEAR = 1500  # horizontal radius inside which a waypoint can match by height
LAYER_STEPS = 4  # consecutive steps with no matching waypoint before the player counts as on the wrong layer
STANCE_DY = 800  # a crouched / crawling player reads about this much lower than a standing one (NAV-FINDINGS G1)
LAYER_LIMIT = 3  # wrong-layer events near the same waypoint before giving up
HEIGHT_W = 0.6  # localisation cost per unit of height difference (horizontal distance costs 1 per unit)
SURFACE_Y = -1000  # recorded y at or above this is out of the flooded pipe (UNVERIFIED: from the human run's oxygen)
O2_MARGIN = 120  # oxygen allowed below the human run's own value at the waypoint (full = 1024)
O2_FLOOR = 450  # below this, leave the water even in a planned crawl
O2_REFILL = 990  # a water exit is over when oxygen is back at this and the player is at/above SURFACE_Y
O2_LIMIT = 3  # oxygen exits near the same waypoint before giving up
O2_EXIT_STEPS = 120  # steps one in-step oxygen exit may take before the run is stopped (a blocked walk to the surface)
SECTION_SPAN = 6  # waypoints either side of a logged event that count as the same trail section
SIDESTEP_STEPS = 3  # retreat steps spent sideways when the section's variant has a sidestep
# approach variants by how many events the section has logged: (name, hold-length factor, sidestep at first retreat)
VARIANTS = (
    ("slow", 0.5, False),
    ("sidestep", 1.0, True),
    ("fast", 1.7, False),
    ("slow+sidestep", 0.5, True),
    ("fast+sidestep", 1.7, True),
)
LAYER_RETRACE_MAX = 30  # retrace steps before re-localising by height regardless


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


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def build_o2_profile(points, rows):
    """Human oxygen at each waypoint, from the human run rows ({"t": s, "s": [stage, x, y, z, life, alert, o2]}):
    the oxygen of the row nearest in time to the waypoint's "t". None where the waypoint has no "t" or rows is empty.
    Pure: the caller reads the file."""
    rows = [
        (r["t"], r["s"][6])
        for r in rows
        if isinstance(r, dict)
        and _num(r.get("t"))
        and isinstance(r.get("s"), (list, tuple))
        and len(r["s"]) > 6
        and _num(r["s"][6])
    ]
    if not rows:
        return [None] * len(points)
    rows.sort()
    ts = [r[0] for r in rows]
    out = []
    for p in points:
        t = p.get("t") if isinstance(p, dict) else None
        if not _num(t):
            out.append(None)
            continue
        lo, hi = 0, len(ts)
        while lo < hi:  # first row at or after t
            mid = (lo + hi) // 2
            if ts[mid] < t:
                lo = mid + 1
            else:
                hi = mid
        cands = [k for k in (lo - 1, lo) if 0 <= k < len(ts)]
        out.append(rows[min(cands, key=lambda k: abs(ts[k] - t))][1])
    return out


class Nav:
    def __init__(self, points, stage="s00a", o2_profile=None, layer_dy=LAYER_DY):
        self.pts = [(p["x"], p["z"]) for p in points]
        self.crawl = [bool(p.get("crawl")) for p in points]
        self.ys = [p.get("y") for p in points]  # recorded height per waypoint (None = unknown, height ignored)
        raw_o2 = list(o2_profile) if o2_profile is not None else [p.get("o2") for p in points]
        self.o2s = [v if _num(v) else None for v in raw_o2]  # a non-number (bad file) means no budget at that point
        self.layer_dy = layer_dy  # None switches the height rules off
        arc = [0.0]
        for a, b in zip(self.pts, self.pts[1:]):
            arc.append(arc[-1] + _dist(a, b))
        self.arc = arc
        self.stage = stage
        self.lives = 0
        self.events: list = []  # logged trouble: dicts(kind alert|layer|oxygen, life, i, x, z, y), kept across lives
        self.life_log: list = []  # per life: dicts(life, reached, alert_i)
        self.reset(hard=True)

    def reset(self, hard=False):
        """New life (the runner calls this after a respawn). The event log and the life log survive it, so the next
        approach to a logged section can differ; hard=True forgets them as well."""
        if hard:
            self.lives = 0
            self.events.clear()
            self.life_log.clear()
        self.lives += 1
        self._life = dict(life=self.lives, reached=0, alert_i=None)
        self.life_log.append(self._life)
        self.layer_steps = 0
        self.wrong = 0  # consecutive steps with no height-matching waypoint near the player
        self.good_crumbs: deque = deque(maxlen=60)  # positions where the height matched (the retrace targets)
        self.o2_leave = False  # walking out of the water because the oxygen budget broke
        self.o2_steps = 0  # steps spent in the current oxygen exit
        self.sidestep = None  # (button, steps left) at the first retreat of a varied section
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
    def _dy(self, y, k):
        """Height error of the player against waypoint k, stance-aware: the trail's heights are the human's, taken in
        the human's stance (crawl waypoints sit about STANCE_DY lower). The player's height is first brought to that
        waypoint's stance, so crouching before a standing waypoint (or standing after a crawl one) is not a height
        mismatch. While a stance tap is still taking effect the smaller of the raw and adjusted errors is used."""
        raw = abs(y - self.ys[k])
        if self.crouched == self.crawl[k]:
            return raw
        adj = abs(y + (STANCE_DY if self.crouched else -STANCE_DY) - self.ys[k])
        return min(raw, adj) if self.tap_cool > 0 else adj

    def _cost(self, k, pos, y=None):
        c = _dist(self.pts[k], pos)
        yk = self.ys[k]
        if y is not None and yk is not None and self.layer_dy is not None:
            c += HEIGHT_W * self._dy(y, k)
        return c

    def nearest(self, pos, lo=0, hi=None, y=None):
        """Nearest waypoint in [lo, hi); with a height, height-aware (|y - recorded y| adds to the cost)."""
        hi = len(self.pts) if hi is None else hi
        return min(range(lo, hi), key=lambda k: self._cost(k, pos, y))

    def _matches(self, pos, y, lo, hi):
        """True if some waypoint in [lo, hi) is near the player horizontally AND at its height. Unknown height = True."""
        if y is None or self.layer_dy is None:
            return True
        lo, hi = max(0, lo), min(len(self.pts), hi)
        known = [k for k in range(lo, hi) if self.ys[k] is not None]
        if not known:
            return True
        return any(_dist(self.pts[k], pos) <= LAYER_NEAR and self._dy(y, k) <= self.layer_dy for k in known)

    def _height_ok(self, y, k):
        return y is None or self.ys[k] is None or self.layer_dy is None or self._dy(y, k) <= self.layer_dy

    def _moving(self, pos):
        return len(self.hist) < 3 or _dist(self.hist[0], pos) >= MOVE_MIN

    def in_crawl(self, gs=None):
        """The planned low section: the target is inside or next to a crawl run, or the player reads lower than walking."""
        lo = max(0, self.i - CRAWL_WINDOW[0])
        hi = min(len(self.pts), self.i + CRAWL_WINDOW[1])
        if any(self.crawl[lo:hi]):
            return True
        return bool(gs is not None and gs.y is not None and gs.y < 600 and self.crouched)

    def _localise(self, pos, first=False, y=None):
        """First reading: anywhere on the trail. After a jump: the nearest point in a window starting a little behind
        the furthest reached, so a trail that doubles back cannot send the bot to the start again. Height-aware."""
        if first:
            return self.nearest(pos, y=y)
        lo = max(0, self.best - 8)
        hi = min(len(self.pts), self.best + 40)
        return min(range(lo, hi), key=lambda k: self._cost(k, pos, y) + 40 * max(0, self.best - k))

    # -- trouble log and varied approaches ----------------------------------------------------
    def _near_events(self, i, kinds=None):
        return [e for e in self.events if abs(e["i"] - i) <= SECTION_SPAN and (kinds is None or e["kind"] in kinds)]

    def variant(self, i):
        """The approach variant for the section around waypoint i, or None while it has logged nothing."""
        n = len(self._near_events(i, ("alert",)))  # guard-timing remedy: only alerts choose it
        return None if n == 0 else VARIANTS[(n - 1) % len(VARIANTS)]

    def hold_factor(self, i):
        """Hold-length factor for the approach to waypoint i. A section with an oxygen or wrong-layer event is never
        approached slower than normal (slower in the water costs oxygen)."""
        var = self.variant(i)
        f = var[1] if var else 1.0
        if f < 1.0 and self._near_events(i, ("oxygen", "layer")):
            return 1.0
        return f

    def _log(self, kind, pos, y):
        self.events.append(dict(kind=kind, life=self.lives, i=self.i, x=pos[0], z=pos[1], y=y))
        if kind == "alert" and self._life["alert_i"] is None:
            self._life["alert_i"] = self.i

    def summary(self):
        """Plain dict for the runner's log and run record. guard_free_reach: furthest waypoint reached by a life
        before its first alert (or at its end when it never alerted)."""
        free = [lf["alert_i"] if lf["alert_i"] is not None else lf["reached"] for lf in self.life_log]
        sections: list = []  # clustered by the same rule as _near_events: a gap over SECTION_SPAN starts a new section
        for e in sorted(self.events, key=lambda e: e["i"]):
            if not sections or e["i"] - sections[-1]["_last"] > SECTION_SPAN:
                sections.append(dict(i=e["i"], alert=0, layer=0, oxygen=0, _last=e["i"]))
            sections[-1][e["kind"]] += 1
            sections[-1]["_last"] = e["i"]
        for sec in sections:
            del sec["_last"]
        return dict(
            lives=self.lives,
            reached=self.i,
            best=self.best,
            guard_free_reach=max(free) if free else 0,
            alerts=sum(1 for e in self.events if e["kind"] == "alert"),
            wrong_layer=sum(1 for e in self.events if e["kind"] == "layer"),
            oxygen_exits=sum(1 for e in self.events if e["kind"] == "oxygen"),
            stuck_total=self.stuck_total,
            sections=sections,
        )

    # -- water ------------------------------------------------------------------------------------
    def _o2_limit(self, i):
        """Lowest oxygen the human run's own profile allows around waypoint i, minus the margin; None without one."""
        vals = [v for v in self.o2s[max(0, i - 2) : i + 1] if v is not None]
        return min(vals) - O2_MARGIN if vals else None

    def surface_target(self, pos, y=None):
        """(current waypoint c, nearest waypoint at or above SURFACE_Y by trail length j). j is None without heights."""
        c = self.nearest(pos, y=y)
        safe = [k for k, yk in enumerate(self.ys) if yk is not None and yk >= SURFACE_Y]
        if not safe:
            return c, None
        j = min(safe, key=lambda k: (abs(self.arc[k] - self.arc[c]), -self.ys[k]))
        return c, j

    def exit_step(self, gs):
        """One bounded move of the safe exit: walk the trail to the nearest waypoint at or above SURFACE_Y (surfacing
        out of the water), then nudge about it while the oxygen refills. Never a standing-still move. The caller (the
        runner, with Gate.exit_check) decides when to stop. Without heights it retraces the crumbs instead."""
        pos = gs.pos() if gs is not None else None
        if pos is None:
            return Move("stop", why="no position reading")
        y = gs.y
        c, j = self.surface_target(pos, y)
        if j is None:
            target, why = (self.crumbs[-1] if self.crumbs else self.pts[max(0, c - 3)]), "exit: retrace"
            while self.crumbs and _dist(pos, self.crumbs[-1]) < CRUMB_REACH:
                self.crumbs.pop()
                target = self.crumbs[-1] if self.crumbs else self.pts[max(0, c - 3)]
        elif c == j and _dist(pos, self.pts[j]) < REACH:
            self.hist.append(pos)
            self.slide += 1  # at the surface point: small moves while the oxygen refills
            return Move("move", frozenset({"DPAD_UP" if self.slide % 2 else "DPAD_DOWN"}), 0.1, "exit: at the surface")
        else:
            d = 0 if c == j else (1 if j > c else -1)
            hop = c if _dist(pos, self.pts[c]) > REACH * 0.6 or d == 0 else c + d
            target, why = self.pts[hop], f"exit: toward waypoint {j} (surface) via {hop}"
        moving = self._moving(pos)
        self.hist.append(pos)
        far = _dist(pos, target) > REACH
        if len(self.hist) >= 3 and not moving and far:
            self.stuck += 1
        elif moving or not far:
            self.stuck = 0
        return self._toward(pos, target, why, 0.25)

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
        y = gs.y
        if self.last_pos is None:
            self.i = self._localise(pos, first=True, y=y)
            self.best = self.i
        elif _dist(pos, self.last_pos) > TELEPORT:  # respawn, door or cutscene
            self.crumbs.clear()
            self.good_crumbs.clear()
            self.hist.clear()
            self.stuck = 0
            self.wrong = 0
            self.o2_leave = False
            self.o2_steps = 0
            self.mode = "route"
            self.crouched = False  # the game stands the player up on a transition
            self.i = self._localise(pos, y=y)
        self.last_pos = pos
        self._life["reached"] = max(self._life["reached"], self.i)
        # height bookkeeping (a stance change moves the height briefly; an oxygen exit walks away from the target, so
        # it is no evidence of a wrong layer)
        if self.mode != "layer" and self.tap_cool == 0 and not self.o2_leave:
            if self._matches(pos, y, self.i - 3, self.i + 4):
                self.wrong = 0
                if y is not None and self.layer_dy is not None:
                    self.good_crumbs.append(pos)
            else:
                self.wrong += 1
        moving = self._moving(pos)
        self.hist.append(pos)
        far = _dist(pos, self.pts[min(self.i, len(self.pts) - 1)]) > REACH
        if len(self.hist) >= 3 and not moving and far:
            self.stuck += 1
            self.stuck_total += 1
            self.no_progress += 1
        elif moving or not far:
            self.stuck = 0
        if self.no_progress > STUCK_LIMIT and not self.o2_leave and self.mode != "layer":
            return Move("stop", why=f"blocked: {STUCK_LIMIT} stuck steps without progress at waypoint {self.i}")
        o2 = gs.raw.get("o2") if gs.raw else None
        # oxygen budget: well under what the human run had at this point, or under the floor anywhere: leave the water
        if o2 is not None and not self.o2_leave:
            limit = self._o2_limit(self.i)
            if o2 < O2_FLOOR or (limit is not None and o2 < limit):
                if len(self._near_events(self.i, ("oxygen",))) >= O2_LIMIT:
                    return Move(
                        "stop", why=f"oxygen budget broken {O2_LIMIT + 1} times near waypoint {self.i}: giving up"
                    )
                self._log("oxygen", pos, y)
                self.o2_leave = True
                self.o2_steps = 0
                self.wrong = 0
        if self.o2_leave:
            self.o2_steps += 1
            if self.o2_steps > O2_EXIT_STEPS:
                return Move(
                    "stop", why=f"oxygen exit took more than {O2_EXIT_STEPS} steps at waypoint {self.i}: giving up"
                )
            if (y is None or y >= SURFACE_Y) and (o2 is None or o2 >= O2_REFILL):  # out of the water and refilled
                self.o2_leave = False
                self.crumbs.clear()
                self.wrong = self.layer_steps = 0  # the walk to the surface is not a wrong layer
                self.no_progress = self.stuck = 0  # nor are its steps a block
                self.i = self.nearest(pos, max(0, self.i - 12), min(len(self.pts), self.i + 12), y)
            else:
                mv = self.exit_step(gs)
                return Move(mv.kind, mv.buttons, mv.hold_s, "oxygen budget: " + mv.why)
        hunted = gs.alert in (2, 3)
        panic = o2 is not None and o2 < O2_PANIC and not self.in_crawl(gs)
        if hunted or panic:
            why = "hunted" if hunted else "oxygen low"
            if self.mode != "retreat":  # a new retreat: count it against this stretch of the trail
                self.retreats = [r for r in self.retreats if abs(r - self.i) <= RETREAT_SPAN] + [self.i]
                if len(self.retreats) > RETREAT_LIMIT:
                    return Move("stop", why=f"{why} {len(self.retreats)} times near waypoint {self.i}: giving up")
                n_prior = len(self._near_events(self.i, ("alert",)))  # alerts this section logged before this one
                if hunted:
                    self._log("alert", pos, y)
                # the sidestep belongs to the approach being retreated from: the one variant() labelled for the n_prior
                # events logged so far (the 2nd alert retreats from the [slow] approach, the 3rd from [sidestep], ...)
                if hunted and n_prior > 0 and VARIANTS[(n_prior - 1) % len(VARIANTS)][2]:
                    self.sidestep = ("PERP", SIDESTEP_STEPS, n_prior % 2)
            self.mode = "retreat"
            while self.crumbs and _dist(pos, self.crumbs[-1]) < CRUMB_REACH:
                self.crumbs.pop()
            back_to = self.crumbs[-1] if self.crumbs else self.pts[max(0, self.i - 3)]
            if (
                self.sidestep is not None and hunted
            ):  # the first retreat steps go sideways (a hunt only): a different timing and position
                _, left, side = self.sidestep
                dx, dz = back_to[0] - pos[0], back_to[1] - pos[1]
                if abs(dx) >= abs(dz):
                    btn = "DPAD_DOWN" if side else "DPAD_UP"
                else:
                    btn = "DPAD_RIGHT" if side else "DPAD_LEFT"
                self.sidestep = ("PERP", left - 1, side) if left > 1 else None
                self.last_buttons = frozenset({btn})
                return Move("move", self.last_buttons, 0.3, f"{why}: sidestep while backing out")
            if self.crumbs:
                return self._toward(pos, back_to, f"{why}: back out along the walked path", 0.3)
            return self._toward(pos, back_to, f"{why}: back to the trail", 0.3)
        # wrong layer: the height matches no waypoint near the player. Retrace the crumbs that did match.
        if self.mode != "layer" and self.wrong >= LAYER_STEPS:
            if len(self._near_events(self.i, ("layer",))) >= LAYER_LIMIT:
                return Move("stop", why=f"wrong layer {LAYER_LIMIT + 1} times near waypoint {self.i}: giving up")
            self._log("layer", pos, y)
            self.mode = "layer"
            self.crumbs.clear()
            self.wrong = 0
            self.layer_steps = 0
        if self.mode == "layer":
            self.layer_steps += 1
            while self.good_crumbs and _dist(pos, self.good_crumbs[-1]) < CRUMB_REACH:
                self.good_crumbs.pop()
            if self._matches(pos, y, self.i - 3, self.i + 4) or self.layer_steps > LAYER_RETRACE_MAX:
                self.mode, self.wrong = (
                    "route",
                    0,
                )  # back on the layer (or the retrace ran out of steps): re-localise by height
                self.i = min(range(len(self.pts)), key=lambda k: self._cost(k, pos, y) + 8 * max(0, self.best - k))
            else:
                back_to = self.good_crumbs[-1] if self.good_crumbs else self.pts[max(0, self.i - 3)]
                return self._toward(pos, back_to, "wrong layer: retrace to the last matching point", 0.3)
        if self.mode == "retreat":  # safe again: rejoin the trail at its nearest point behind or just ahead
            self.mode = "route"
            self.sidestep = None  # an unused sidestep must not fire on a later, unrelated retreat
            self.i = self.nearest(pos, max(0, self.i - 12), min(len(self.pts), self.i + 6), y)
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
            if (
                _dist(pos, self.pts[k]) <= REACH
                and self._height_ok(y, k)  # a waypoint straight above or below does not count
                and (k == self.i or self.arc[k] - self.arc[self.i] <= 1.5 * _dist(self.pts[self.i], self.pts[k]) + 200)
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
        var = self.variant(self.i)  # a section that alerted before is approached with a different step length
        return self._toward(
            pos,
            target,
            f"waypoint {self.i}/{len(self.pts) - 1}" + (f" [{var[0]}]" if var else ""),
            HOLD_S * self.hold_factor(self.i),
        )
