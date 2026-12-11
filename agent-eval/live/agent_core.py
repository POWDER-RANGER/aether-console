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

from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace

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
HOT = ("alert", "evasion")  # red ALERT panel, then the yellow EVASION timer: guards are hunting, never stand still
SNAKE_XY = (160, 120)  # where Snake is assumed to be on the 320x240 frame (the camera only roughly centres him)
CONE_HOLD_FRAMES = 3  # a cone seen on any of the last 3 radar frames still counts (live 2026-12-10: cones flicker)
RETREAT_MAX_S = 2.5  # how far back along the walked path an alert may send Snake
TRAIL_KEEP_S = 4.0  # walked path remembered for that retreat
BAD_LANE = -5.0  # a goal lane scored this badly at a step in earlier runs is approached from the side first
MAX_DETOURS = 2
CODEC_CONFIRM = 3  # consecutive codec frames before a Codec call is believed (the EVASION panel is green too)
ENGAGE_PX = 40  # guard centre this close to Snake (320x240 px) is in reach for a choke
TD_SEARCH_S = 4.0
TD_MAX_DECISIONS = 80
TD_CHECK = 6  # decisions watched after the choke for an alert
STANCE_TAP = "SOUTH"  # toggles crouch (the route's own "Crouch" and "Stand past pipe" steps are this tap)
STAND_AFTER = 6  # clear decisions in a row before a crouched Snake stands up again (no thrashing)
WAIT_STEP_S = 0.4  # one patrol-timing wait; short and purposeful, never a stall
WAIT_CAP_S = 2.4  # most patrol waiting on one step in one life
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


def cone_directions(im, reach=20, min_px=12, half=8):
    """Directions in which a guard's vision cone covers the lane next to Snake on the radar. `reach` and `half`
    (lane half-width) give the wider margin used at steps where earlier runs were seen."""
    r, g, b = np.moveaxis(radar_crop(im), 2, 0)
    cone = cone_mask(r, g, b)
    y, x = np.indices(cone.shape)
    x, y = x - 35, y - 26
    out = set()
    for action, (dx, dy) in DIRV.items():
        along, across = x * dx + y * dy, x * dy - y * dx
        if int(np.count_nonzero(cone & (along >= 0) & (along <= reach) & (abs(across) <= half))) >= min_px:
            out.add(action)
    return frozenset(out)


def _dilate(m, k=3):
    p = k // 2
    pad = np.pad(m, p)
    out = np.zeros_like(m)
    for dy in range(k):
        for dx in range(k):
            out |= pad[dy : dy + m.shape[0], dx : dx + m.shape[1]]
    return out


def guard_blobs(im):
    """Guards in the main game view: white-suited blobs on the dark Dock, as (x, y, area, w, h) on the 320x240
    frame, nearest to Snake first. The radar is a red panel in an alert, so this is the only guard cue then.
    Staff-roll text is white too, but short and thin: blob height, aspect and fill filter it out. Calibrated on
    two recorded alerts (2026-12-10); LIVE-UNVERIFIED beyond them. Snake is only assumed to be near the centre."""
    a = np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)
    r, g, b = np.moveaxis(a, 2, 0)
    lum = (r + g + b) // 3
    m = (lum > 115) & ((a.max(2) - a.min(2)) < 55)
    m[:12, :] = False  # LIFE bar row
    m[16:68, 234:304] = False  # radar / ALERT panel
    m = _dilate(m)
    seen = np.zeros_like(m)
    out = []
    for y0, x0 in zip(*np.nonzero(m), strict=True):
        if seen[y0, x0]:
            continue
        q, pts = deque([(y0, x0)]), []
        seen[y0, x0] = True
        while q:
            y, x = q.popleft()
            pts.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                yy, xx = y + dy, x + dx
                if 0 <= yy < 240 and 0 <= xx < 320 and m[yy, xx] and not seen[yy, xx]:
                    seen[yy, xx] = True
                    q.append((yy, xx))
        if len(pts) < 90:
            continue
        p = np.array(pts)
        h, w = int(np.ptp(p[:, 0])) + 1, int(np.ptp(p[:, 1])) + 1
        if h >= 14 and w >= 10 and w <= 2.2 * h and h <= 70 and w <= 60 and len(pts) / (w * h) >= 0.3:
            out.append((round(float(p[:, 1].mean())), round(float(p[:, 0].mean())), len(pts), w, h))
    return tuple(sorted(out, key=lambda t: (t[0] - SNAKE_XY[0]) ** 2 + (t[1] - SNAKE_XY[1]) ** 2))


def lane_toward(x, y, origin=SNAKE_XY):
    """The lane (arrow key) that heads for a point on the frame, by the larger offset."""
    dx, dy = x - origin[0], y - origin[1]
    if abs(dx) >= abs(dy):
        return "DPAD_RIGHT" if dx > 0 else "DPAD_LEFT"
    return "DPAD_DOWN" if dy > 0 else "DPAD_UP"


def threat_lanes(guards, origin=SNAKE_XY, dead=22):
    """Lanes a guard is in: the offset axes beyond a dead band; a guard right on Snake threatens every lane."""
    out = set()
    for x, y, *_ in guards[:3]:
        dx, dy = x - origin[0], y - origin[1]
        if abs(dx) >= dead:
            out.add("DPAD_RIGHT" if dx > 0 else "DPAD_LEFT")
        if abs(dy) >= dead:
            out.add("DPAD_DOWN" if dy > 0 else "DPAD_UP")
        if abs(dx) < dead and abs(dy) < dead:
            out |= set(DIRV)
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
    guards: tuple = ()  # main-view guard blobs (x, y, area, w, h), only read in an alert or for the takedown
    wide: frozenset = frozenset()  # cones with the wider margin (a bigger reach and lane width)

    @property
    def threat(self):
        return threat_lanes(self.guards)


def identical(a, b):
    """True when two frames are the same picture (a repeated capture). Real game frames carry rain and radar
    animation, so a genuinely new frame is never identical."""
    return a.size == b.size and np.array_equal(np.asarray(a.convert("RGB")), np.asarray(b.convert("RGB")))


def perceive(frame, previous, classify, motion: Callable, dt: float = 0.0, guards: bool = False) -> WorldState:
    m = classify(frame)
    moved = motion(previous, frame) if previous is not None else 0.0
    # In an alert the radar is replaced by the red ALERT panel (live, 2026-12-10), which the pink-cone test reads
    # as every lane watched: cones are only read while the map is up.
    radar = m["label"] in ("play", "dock_spawn")
    cones = cone_directions(frame) if radar else frozenset()
    wide = cone_directions(frame, reach=30, min_px=10, half=13) | cones if radar else frozenset()
    seen = guard_blobs(frame) if (m["label"] in HOT or (guards and radar)) else ()
    stale = previous is not None and identical(previous, frame)
    return WorldState(m["label"], moved, moved >= CUT_MOTION, cones, m, stale, dt, seen, wide)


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
    expect: str  # moved | cut | respawn | evade | approach | takedown | pace | none
    tag: str = ""  # hide | detour: which kind of evasion this is


class Agent:
    def __init__(
        self,
        goals,
        *,
        skip_action=None,
        evade_after=2,
        max_evasions=16,
        max_alert_evasions=120,
        hold_s=0.4,
        policy=None,
        stealth=True,
    ):
        if not goals:
            raise ValueError("agent needs at least one goal")
        self.goals = tuple(goals)
        self.policy = (policy or {}).get("steps", {})  # learned per-step stealth directives, keyed by goal name
        self.stealth = stealth  # crouch near guards, wait out patrol cones; False keeps the plain evade-only behaviour
        self.crouched = False  # assumed: Snake stands at every spawn; the stance tap is the only thing that changes it
        self.stance_mode = "auto"  # auto (learned) | sneak | run, set from the context box
        self.paused = False
        self.wait_left = 0.0  # seconds the player asked to wait
        self.waited: dict[int, float] = defaultdict(float)  # patrol-timing wait spent per step this life
        self.clear_run = 0
        self.user_avoid: set = set()  # (step index, lane) the player said is watched
        self.skip_takedown = False
        self.notes: list[str] = []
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
        self.was_hot = False
        self.codec_run = 0
        self.trail: list[list] = []  # [move, seconds] walked with verified movement: known clear, retreat along it
        self.cone_recent: deque = deque(maxlen=CONE_HOLD_FRAMES)  # hysteresis: one empty frame must not cancel a cone
        self.cone_memory: deque = deque(maxlen=5)  # cone lanes on the last radar frames, kept for when it goes red
        self.remembered: frozenset = frozenset()
        self.retreat_left = 0.0
        self.alert_blocked: set = set()
        self.alert_lane: str | None = None
        self.detours: dict[int, int] = defaultdict(int)
        self.td: dict | None = None
        self.takedown_result: str | None = None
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

    # -- player directives and learned policy -----------------------------------------------------
    def apply(self, directives):
        """Apply parsed context-box directives (directives.Directive). Returns the acknowledgements to show."""
        acks = []
        for d in directives:
            if d.kind == "stance":
                self.stance_mode = d.value
            elif d.kind == "wait":
                self.wait_left = float(d.value)
            elif d.kind == "pause":
                self.paused = True
            elif d.kind == "resume":
                self.paused = False
                self.wait_left = 0.0
            elif d.kind == "avoid":
                self.user_avoid.add((self.index, d.value))
            elif d.kind == "clear":
                self.user_avoid.clear()
            elif d.kind == "takedown":
                self.skip_takedown = not d.value
            elif d.kind == "stop":
                self._stop("player: stop")
            elif d.kind == "note":
                self.notes.append(d.value)
            acks.append(d.ack)
            self.log.append({"step": self.index, "outcome": "directive", "kind": d.kind, "value": d.value})
        return acks

    def _pol(self):
        if self.index >= len(self.goals):
            return {}
        return self.policy.get(self.goals[self.index].name, {})

    def _want_crouch(self, s, pol):
        if self.stance_mode == "sneak":
            return True
        if self.stance_mode == "run":
            return False
        if s.cones or s.wide or pol.get("stance") == "crouch":
            return True
        return self.crouched and self.clear_run < STAND_AFTER  # stand only after a clear stretch

    def _stance(self, crouch, why):
        self.crouched = crouch
        return Decision("tap", STANCE_TAP, 0.15, why, "none", "stance")

    def describe(self):
        """One line for the console: where the bot is and how it is moving."""
        goal = self.goals[self.index].name if self.index < len(self.goals) else "lift"
        mode = "paused" if self.paused else ("crouched" if self.crouched else "standing")
        return f"step {self.index + 1}/{len(self.goals)}: {goal} | {mode} ({self.stance_mode})"

    # -- one step -------------------------------------------------------------------------------
    def step(self, s: WorldState) -> Decision:
        if self.stopped:
            return Decision("stop", None, 0.0, self.stopped, "none")
        if s.scene == "codec":
            self.codec_run += 1
            if self.codec_run < CODEC_CONFIRM:  # one codec-looking frame is the green EVASION panel until proven
                s = replace(s, scene="play")
        else:
            self.codec_run = 0
        if s.scene in ("play", "dock_spawn"):
            self.cone_memory.append(s.wide | s.cones)
            self.cone_recent.append(s.cones)
            self.clear_run = 0 if (s.cones or s.wide) else self.clear_run + 1
        hot = s.scene in HOT
        if hot and not self.was_hot:
            self.retreat_left = RETREAT_MAX_S
            self.alert_blocked.clear()
            self.alert_lane = None
            self.remembered = frozenset().union(*self.cone_memory) if self.cone_memory else frozenset()
            if self.td and self.td["phase"] == "check":
                self.td["alerted"] = True
        self.was_hot = hot
        if s.scene == "alert" and self.prev_scene != "alert" and self.last_goal_move is not None:
            step, move = self.last_goal_move  # the alert is the cost of the move that walked into sight
            self.bad_moves[step][move] = self.bad_moves[step].get(move, 0.0) + SCORES["alert"]
            self.log.append({"step": step, "outcome": "alert_after", "score": SCORES["alert"], "sent": move})
            self.score += SCORES["alert"]
            self.last_goal_move = None
        if not hot:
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
    def wants_guards(self):
        """Whether the next frame's main view should be searched for guards (costly): in a hunt, or for the takedown."""
        return self.prev_scene in HOT or (self.index < len(self.goals) and self.goals[self.index].exit == "takedown")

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
        if s.scene not in ("play", "dock_spawn", "alert", "evasion"):
            return self._stop("unknown scene: " + s.scene)
        if self.phase == "lift":
            if self.lift_s >= LIFT_BUDGET_S:
                return self._stop("lift budget used up: no scene change seen")
            if s.scene in HOT:
                return self._hide(None, s, "hunted at the lift")
            return self._pace(s, "lift: keep Snake moving")
        goal = self.goals[self.index]
        if s.scene in HOT:
            return self._hide(goal, s, "alert" if s.scene == "alert" else "evasion")
        if self.paused:
            return Decision("wait", None, 0.3, "paused by the player: say go to continue", "none", "player")
        if self.wait_left > 1e-9:
            if self.stealth and not self.crouched and goal.exit == "moved":
                return self._stance(True, "stance: crouch while waiting")
            hold = min(0.5, self.wait_left)
            self.wait_left -= hold
            return Decision("wait", None, hold, "player asked to wait: watching the patrol", "none", "player")
        if goal.exit == "takedown":
            return self._takedown(goal, s)
        if goal.action not in DIRV:
            if goal.action == STANCE_TAP:
                self.crouched = not self.crouched  # the route's own Crouch / Stand taps
            return Decision("tap", goal.action, 0.15, goal.name, "none")
        pol = self._pol()
        if goal.exit == "moved" and self.stealth:
            crouch = self._want_crouch(s, pol)
            if crouch != self.crouched:
                return self._stance(crouch, "stance: crouch near guards" if crouch else "stance: clear, stand and run")
        cones = self._cones(s)
        watched = goal.action in cones  # live 2026-12-10: unflagged steps 10-11 walked straight into a cone
        cap = min(WAIT_CAP_S, max(0.8, 1.5 * pol.get("wait_s", 0.0))) if pol.get("wait_s") else 0.0
        if self.stealth and watched and goal.exit == "moved" and self.waited[self.index] + WAIT_STEP_S <= cap + 1e-9:
            self.waited[self.index] += WAIT_STEP_S  # a patrol that came and went here before: let it pass, crouched
            return Decision("wait", None, WAIT_STEP_S, "patrol: wait for the cone to pass", "none", "patrol")
        if watched or self.blocked >= self.evade_after:
            return self._evade(goal, s, "goal lane watched" if watched else "goal lane blocked", cones)
        bad = self.bad_moves.get(self.index, {}).get(goal.action, 0.0)
        if bad <= BAD_LANE and self.detours[self.index] < MAX_DETOURS:
            side = next((m for m in self._ranked(SIDES[goal.action]) if m not in cones), None)
            if side:  # earlier runs died on this lane here: come at it from the side
                self.detours[self.index] += 1
                return Decision("move", side, 0.5, "detour: earlier runs died on this lane here", "evade", "detour")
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

    def _risky(self):
        """Steps where earlier runs failed (or the route flags a guard) get the wider cone margin."""
        if self.index >= len(self.goals):
            return False
        bad = self.bad_moves.get(self.index, {})
        return self.goals[self.index].exposed or any(p <= BAD_LANE for p in bad.values())

    def _cones(self, s):
        held = frozenset().union(*self.cone_recent) if self.cone_recent else s.cones
        base = (s.wide | held) if self._risky() else held
        typed = {lane for step, lane in self.user_avoid if step == self.index}
        return base | typed if typed else base

    def _hide(self, goal, s, why):
        """Alert or evasion: the radar is a red or yellow panel, so steer by what was seen before it (the last cone
        lanes) and by the guards in the main view. First back out along the path just walked (known clear), then
        move away from the threat, trying another lane whenever one is shut (a wall or crate is cover). Never a
        wait, never a stop short of its budget."""
        self.alert_evasions += 1
        if self.alert_evasions > self.max_alert_evasions:
            return self._stop(why + ": hunt outlasted the evasion budget")
        threat = set(s.threat) | set(self.remembered)
        if len(self.alert_blocked) >= 4 or self.alert_evasions % 10 == 0:
            self.alert_blocked.clear()  # a crate that shut a lane may have been passed: look again
        blocked = self.alert_blocked
        why = f"{why}: break line of sight"
        if self.retreat_left > 1e-9 and self.trail:
            move, secs = self.trail[-1]
            want = OPPOSITE[move]
            if want in threat or want in blocked:
                self.retreat_left = 0.0  # the guard is on the way back, or the way is shut
            else:
                hold = max(0.1, min(0.4, secs, self.retreat_left))
                self.trail[-1][1] = secs - hold
                if self.trail[-1][1] <= 1e-9:
                    self.trail.pop()
                self.retreat_left -= hold
                return Decision("move", want, hold, why + ", back along the path walked", "evade", "hide")
        act = goal.action if goal is not None and goal.action in DIRV else None
        order = []
        if self.alert_lane:
            order.append(self.alert_lane)
        order += [OPPOSITE[m] for m in sorted(threat) if m in DIRV]
        if act:  # no threat to steer by: back out the way the goal was heading, then each side
            order += [OPPOSITE[act]] + list(SIDES[act])
        order += list(DIRV)
        order = list(dict.fromkeys(order))
        lanes = [m for m in order if m not in threat and m not in blocked]
        if not lanes:
            lanes = [m for m in order if m not in blocked]
        if not lanes:
            blocked.clear()
            lanes = order
        return Decision("move", lanes[0], 0.4, why + ", away from the threat", "evade", "hide")

    def _evade(self, goal, s, why, cones=None):
        """Keep moving: sidestep away from the cone, never into one, and never stand still."""
        cones = s.cones if cones is None else cones
        self.evasions += 1
        if self.evasions > self.max_evasions:
            return self._stop(why + ": evasion budget used up")
        act = goal.action if goal else None
        lanes = SIDES.get(act, tuple(DIRV)) + (OPPOSITE.get(act, "DPAD_DOWN"),)
        free = [m for m in self._ranked(lanes) if m not in cones]
        if not free:
            free = [m for m in self._ranked(tuple(DIRV)) if m not in cones]
        if not free:
            # Standing in a cone is worse than leaving it: back away from the goal, and let the budget end it.
            return Decision(
                "move", OPPOSITE.get(act, "DPAD_DOWN"), 0.25, why + ": every lane watched, retreating", "evade"
            )
        return Decision("move", free[0], 0.25, why, "evade")

    # -- takedown -------------------------------------------------------------------------------
    def _walk(self, move, secs):
        """Remember seconds walked with verified movement, for the retreat along the path in an alert."""
        if secs <= 0:
            return
        if self.trail and self.trail[-1][0] == move:
            self.trail[-1][1] += secs
        else:
            self.trail.append([move, secs])
        while sum(t[1] for t in self.trail) > TRAIL_KEEP_S:
            over = sum(t[1] for t in self.trail) - TRAIL_KEEP_S
            if self.trail[0][1] > over:
                self.trail[0][1] -= over
            else:
                self.trail.pop(0)

    def _td_done(self, result, note, s):
        self.log.append({"step": self.index, "outcome": "takedown", "result": result, "note": note,
                         "tries": self.td["tries"] if self.td else 0})  # fmt: skip
        self.takedown_result = result
        self.td = None
        self.index += 1
        self.blocked = self.evasions = 0
        self.progress = 0.0
        return self._decide(s)

    def _sneeze_watch(self, g):
        """A visual proxy for the sneeze: a guard blob that has stopped moving while its outline jumps. The sneeze
        itself is audio, which this agent does not hear, so the cue is only logged, never waited for."""
        prev = self.td["last"]
        self.td["last"] = g
        if (
            prev
            and g
            and abs(g[0] - prev[0]) <= 3
            and abs(g[1] - prev[1]) <= 3
            and abs(g[2] - prev[2]) >= 0.2 * prev[2]
        ):
            self.log.append({"step": self.index, "outcome": "sneeze_cue_proxy", "area": [prev[2], g[2]]})

    def _takedown(self, goal, s):
        """Take out one guard without being seen: close on him from the lane his cone is not on, choke him when in
        reach, then keep moving and watch for an alert. Skips the step when no guard shows up."""
        if self.td is None:
            self.td = {"phase": "search", "spent": 0.0, "n": 0, "tries": 0, "checks": 0, "last": None,
                       "lost": 0, "alerted": False}  # fmt: skip
        td = self.td
        td["n"] += 1
        if self.skip_takedown:
            return self._td_done("skipped", "the player said skip", s)
        if td["n"] > TD_MAX_DECISIONS:
            return self._td_done("skipped", "decision budget used up", s)
        g = s.guards[0] if s.guards else None
        self._sneeze_watch(g)
        nxt = self.goals[self.index + 1].action if self.index + 1 < len(self.goals) else "DPAD_UP"
        nxt = nxt if nxt in DIRV else "DPAD_UP"
        cones = s.wide or s.cones
        if td["phase"] == "check":
            if td["alerted"]:
                td["alerted"] = False
                if td["tries"] < 2 and g:
                    td["phase"], td["checks"] = "approach", 0
                else:
                    return self._td_done("failed", "an alert followed the choke", s)
            else:
                td["checks"] += 1
                if td["checks"] > TD_CHECK:
                    return self._td_done("no_alert_after_choke", "unconfirmed: check the recording", s)
                return Decision(
                    "move", nxt if nxt not in cones else SIDES[nxt][0], 0.3, "takedown: move on, watch", "approach"
                )
        if g is None:
            td["lost"] += 1
            td["spent"] += 0.3
            if td["spent"] > TD_SEARCH_S:
                return self._td_done("skipped", "no guard in view", s)
            lane = nxt if nxt not in cones else SIDES[nxt][0]
            return Decision("move", lane, 0.3, "takedown: look for the guard", "approach")
        td["phase"] = "approach"
        if self.stealth and not td.get("crept") and not self.crouched and self.stance_mode != "run":
            td["crept"] = True  # crouch once on the way in; the choke stands him up again
            return self._stance(True, "takedown: crouch, creep up on him")
        dist = ((g[0] - SNAKE_XY[0]) ** 2 + (g[1] - SNAKE_XY[1]) ** 2) ** 0.5
        lane = lane_toward(g[0], g[1])
        if lane in cones:  # his cone is on this lane: he faces it. Back out of sight and come again, or flank
            if td["n"] % 3:
                return Decision(
                    "move", OPPOSITE[lane], 0.4, "takedown: he faces this lane, back out of sight", "approach"
                )
            flank = next((m for m in SIDES[lane] if m not in cones), None) or SIDES[lane][0]
            return Decision("move", flank, 0.4, "takedown: he faces this lane, flank him", "approach")
        if dist <= ENGAGE_PX:
            if self.crouched and self.stealth:
                return self._stance(False, "takedown: stand to choke him")
            td["tries"] += 1
            td["phase"] = "engaged"
            td["pre"] = (g[3], g[4])
            return Decision("move", "EAST", 2.5, "takedown: choke him from behind", "takedown")
        return Decision("move", lane, 0.3, "takedown: close on him from behind", "approach")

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
        if s.scene == "evasion" and d.expect in ("moved", "cut", "approach", "takedown"):
            return None  # the hunt began: the next decision hides
        if d.tag == "stance":
            return None  # a stance tap is not progress on the goal
        if d.expect == "respawn":
            if s.scene == "dock_spawn":
                self.index = self.blocked = self.evasions = 0
                self.progress = self.lift_s = 0.0
                self.trail.clear()
                self.detours.clear()
                self.waited.clear()
                self.crouched, self.clear_run = False, 0  # Snake spawns standing
                self.td = None
                return self._score("progress", seen="respawn", **sent)
            return self._score("blocked", seen=s.scene, **sent)
        if d.expect == "approach":
            if s.motion >= MOVE_MOTION:
                self._walk(d.action, self._spent(d, s))
            return None
        if d.expect == "takedown":
            if self.td:
                self.td["phase"], self.td["checks"] = "check", 0
            return self._score("moved", seen="choke held", **sent)
        if d.expect == "evade" and d.tag == "hide":
            if s.motion >= MOVE_MOTION:
                self.alert_lane = d.action
                return self._score("evaded", seen=round(s.motion, 4), **sent)
            self.alert_blocked.add(d.action)  # a wall or crate: cover on that side, take another lane
            if self.alert_lane == d.action:
                self.alert_lane = None
            return self._score("blocked", seen=round(s.motion, 4), **sent)
        if d.expect == "evade":
            if s.motion >= MOVE_MOTION:
                self._walk(d.action, self._spent(d, s))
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
            self._walk(d.action, self._spent(d, s))
            if self.progress + 1e-9 >= goal.need_s:
                return self._advance(round(s.motion, 4), **sent)
            return self._score("moved", seen=round(s.motion, 4), progress=round(self.progress, 2), **sent)
        self.blocked += 1
        return self._score("blocked", seen=round(s.motion, 4), **sent)

    def _advance(self, seen, **sent):
        if sent.get("expect") == "cut":
            self.trail.clear()  # the pipe cannot be crawled back through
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


def insert_takedown(goals, after, name="Take out the sneezing guard", action="EAST"):
    """Add the takedown step after the route step whose name starts with `after` (or at the end of the route if
    none does). Returns (goals, index of the new step)."""
    goals = list(goals)
    at = next((i + 1 for i, g in enumerate(goals) if g.name.lower().startswith(after.lower())), len(goals))
    goals.insert(at, Goal(name, action, "takedown", 20.0))
    return tuple(goals), at


def replay(frames, agent, classify, motion):
    """Run the agent over recorded frames (no output). Returns [(state, decision)] for review."""
    out, previous = [], None
    for frame in frames:
        s = perceive(frame, previous, classify, motion)
        out.append((s, agent.step(s)))
        previous = frame
    return out
