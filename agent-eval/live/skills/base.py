"""Skill framework: Context, Move helpers, Skill base class and the Registry. Pure.

No skill reads a clock, a file, a process or a key. Time comes in as `Context.now` (seconds, supplied by the live
runner); controller output exists only in the live runners (KeyboardMouseAdapter + LatchedOutput). A skill answers one
question per frame: "given this state, what is the next bounded Move?".

Move kinds (trail.Move): move | tap | done | stop, plus two added here:
  combo - a ComboMove whose `steps` (tuple of Step(buttons, hold_s, gap_s)) the runner executes in order; fully
          specified and bounded (MAX_COMBO_STEPS steps, MAX_COMBO_S seconds in all).
  wait  - short animation or menu settling only (hold_s <= MAX_WAIT_S); never a way to stand still in the open.
Evidence labels on every skill: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, FAILED, BLOCKED, NOT IMPLEMENTED.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

_LIVE = str(Path(__file__).resolve().parents[1])
if _LIVE not in sys.path:  # skills import the flat modules next to them (trail, telemetry, world_state)
    sys.path.insert(0, _LIVE)

from trail import Move  # noqa: E402

EVIDENCE_LABELS = ("VERIFIED", "PARTIALLY VERIFIED", "UNVERIFIED", "FAILED", "BLOCKED", "NOT IMPLEMENTED")
ANNOTATION_KEYS = ("summary", "when", "inputs", "outputs", "risks", "source", "verified_by")

# Same names as aether.control.intent.BUTTONS (copied so this module needs no src/ on the path; a test compares them).
BUTTONS = frozenset(
    {
        "SOUTH",
        "EAST",
        "WEST",
        "NORTH",
        "LEFT_SHOULDER",
        "RIGHT_SHOULDER",
        "LEFT_THUMB",
        "RIGHT_THUMB",
        "DPAD_UP",
        "DPAD_DOWN",
        "DPAD_LEFT",
        "DPAD_RIGHT",
        "START",
        "BACK",
        "GUIDE",
    }
)
MOVE_KINDS = ("move", "tap", "done", "stop", "combo", "wait")
MAX_WAIT_S = 0.6
MAX_COMBO_STEPS = 16
MAX_COMBO_S = 6.0
MAX_STEP_HOLD_S = 2.0
MAX_MOVE_HOLD_S = 2.0

# Frame-classifier labels (scene_watch.classify) in which the player is not in control of the character.
NON_PLAY_LABELS = frozenset({"black", "continue", "codec"})
# Frame labels that show an alert state on screen (the same scale as the memory reading).
LABEL_ALERT = {"evasion": 2, "alert": 3}


@dataclass(frozen=True)
class Step:
    """One button press inside a combo: hold `buttons` for `hold_s`, then release for `gap_s`."""

    buttons: frozenset = frozenset()
    hold_s: float = 0.1
    gap_s: float = 0.05


@dataclass(frozen=True)
class ComboMove(Move):
    """A Move of kind "combo". `steps` is the whole sequence; `hold_s` is its total duration (informational)."""

    steps: tuple = ()


@dataclass(frozen=True)
class Context:
    """What a skill sees on one frame. gs: telemetry.GameState or None. world: world_state.WorldState or None.
    label: the frame classifier's label or None. now: seconds, supplied by the runner. seq: frame sequence number."""

    gs: object = None
    world: object = None
    label: str | None = None
    now: float = 0.0
    seq: int = 0


# -- move constructors and validation -------------------------------------------------------------------------------
def combo(steps, why="") -> ComboMove:
    """A bounded combo. Raises ValueError if the sequence is empty, too long, too slow or uses unknown buttons."""
    steps = tuple(steps)
    for st in steps:
        if not isinstance(st, Step):
            raise ValueError(f"combo step is not a Step: {type(st).__name__}")
        for v in (st.hold_s, st.gap_s):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or math.isnan(v):
                raise ValueError(f"combo step has a non-numeric time {v!r}")
    m = ComboMove("combo", frozenset(), sum(st.hold_s + st.gap_s for st in steps), why, steps)
    bad = move_problems(m)
    if bad:
        raise ValueError("; ".join(bad))
    return m


def wait(hold_s: float = 0.3, why: str = "") -> Move:
    """A short settling pause, clamped to MAX_WAIT_S."""
    return Move("wait", frozenset(), max(0.0, min(float(hold_s), MAX_WAIT_S)), why)


def move_problems(m) -> list[str]:
    """Why a Move cannot be executed as is (empty list = fine). Used by the Brain to reject a skill's bad output."""
    if not isinstance(m, Move):
        return [f"not a Move: {type(m).__name__}"]
    out = []
    if m.kind not in MOVE_KINDS:
        out.append(f"unknown kind {m.kind!r}")
    unknown = sorted(set(m.buttons) - BUTTONS)
    if unknown:
        out.append(f"unknown buttons {unknown}")
    h = m.hold_s
    if not isinstance(h, (int, float)) or isinstance(h, bool) or math.isnan(h) or h < 0:
        out.append(f"bad hold_s {h!r}")
    elif m.kind in ("move", "tap") and h > MAX_MOVE_HOLD_S:
        out.append(f"hold_s {h} > {MAX_MOVE_HOLD_S}")
    elif m.kind == "wait" and h > MAX_WAIT_S:
        out.append(f"wait hold_s {h} > {MAX_WAIT_S}")
    if m.kind in ("move", "tap") and not m.buttons:
        out.append(f"{m.kind} with no buttons")
    if m.kind == "combo":
        steps = getattr(m, "steps", ())
        if not steps:
            out.append("combo with no steps")
        elif len(steps) > MAX_COMBO_STEPS:
            out.append(f"combo has {len(steps)} steps > {MAX_COMBO_STEPS}")
        else:
            total = 0.0
            for s in steps:
                if not isinstance(s, Step):
                    out.append("combo step is not a Step")
                    break
                if set(s.buttons) - BUTTONS:
                    out.append(f"combo step unknown buttons {sorted(set(s.buttons) - BUTTONS)}")
                if any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in (s.hold_s, s.gap_s)):
                    out.append("combo step hold/gap not numeric")
                    break
                if not (0 <= s.hold_s <= MAX_STEP_HOLD_S) or not (0 <= s.gap_s <= MAX_STEP_HOLD_S):
                    out.append("combo step hold/gap out of range")
                total += s.hold_s + s.gap_s
            if total > MAX_COMBO_S:
                out.append(f"combo lasts {total:.2f}s > {MAX_COMBO_S}s")
    return out


# -- context readers (tolerant of gs / world being None, and of world_state not being importable) -----------------------
def pos2d(ctx):
    """(x, z) of the player from telemetry, else from the world state, else None."""
    gs = ctx.gs
    if gs is not None and gs.pos() is not None:
        return gs.pos()
    w = ctx.world
    p = getattr(w, "player_xyz", None) if w is not None else None
    if p is not None and len(p) >= 3 and p[0] is not None and p[2] is not None:
        return (p[0], p[2])
    return None


def _finite(v) -> bool:
    """A real number that is not NaN / inf (non-finite readings are treated as unknown)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def alert_level(ctx):
    """Highest alert reading available (0 clear, 1 jamming, 2 evasion, 3 alert), from telemetry, the world state and the
    frame label (the screen is the only source when telemetry is down); 0 if none."""
    vals = [
        v
        for v in (
            getattr(ctx.gs, "alert", None) if ctx.gs is not None else None,
            getattr(ctx.world, "alert", None) if ctx.world is not None else None,
            LABEL_ALERT.get(ctx.label),
        )
        if _finite(v)
    ]
    return int(max(vals)) if vals else 0


def life_frac(ctx):
    """life / max_life in 0..1, or None when unknown."""
    for src in (ctx.world, ctx.gs):
        if src is None:
            continue
        life, mx = getattr(src, "life", None), getattr(src, "max_life", None)
        if _finite(life) and _finite(mx) and mx > 0:
            return max(0.0, min(1.0, life / mx))
    return None


def oxygen(ctx):
    """Oxygen reading or None."""
    w = ctx.world
    if w is not None and _finite(getattr(w, "o2", None)):
        return w.o2
    gs = ctx.gs
    raw = getattr(gs, "raw", None) if gs is not None else None
    v = raw.get("o2") if raw else None
    return v if _finite(v) else None


def stage_of(ctx):
    for src in (ctx.gs, ctx.world):
        s = getattr(src, "stage", None) if src is not None else None
        if s:
            return s
    return None


def is_play_label(label) -> bool:
    """True when the frame label does not say a cutscene / Codec call / black / Continue screen is up."""
    return label is None or label not in NON_PLAY_LABELS


# -- Skill ------------------------------------------------------------------------------------------------------------
class Skill:
    """Base class. Subclasses set the class attributes and override ready / step (and usually done).

    name       registry key (lower_snake)
    evidence   one of EVIDENCE_LABELS; anything derived from reading and not seen in the live game is UNVERIFIED
    annotation dict with ANNOTATION_KEYS: summary, when, inputs, outputs, risks, source, verified_by
    DEFAULTS   default parameter values; the constructor's JSON dict overrides them so numbers can be calibrated
               without code edits
    terminal   True if a "done" Move from step() means the whole run is over (the Brain then passes it through);
               False (default) means only this skill finished and the Brain picks another one

    Hooks, all optional, all pure: observe(ctx) runs on EVERY skill every frame (keep memory such as crumbs);
    on_enter(ctx) / on_exit(ctx) run when the Brain starts or stops using the skill; preempt_exempt(ctx, reason)
    lets a skill refuse a safety pre-emption for reason "oxygen" (a planned low-oxygen section).
    """

    name: str = ""
    evidence: str = "UNVERIFIED"
    annotation: dict = {}
    DEFAULTS: dict = {}
    terminal: bool = False

    def __init__(self, params: dict | None = None):
        extra = set(params or {}) - set(self.DEFAULTS) if self.DEFAULTS else set()
        if extra and getattr(self, "STRICT_PARAMS", True):
            raise ValueError(f"{self.name}: unknown params {sorted(extra)}")
        self.params = {**self.DEFAULTS, **(params or {})}
        self.reset()

    def param(self, key):
        return self.params[key]

    # -- contract ---------------------------------------------------------------------------------------------------
    def ready(self, ctx: Context) -> bool:
        return True

    def step(self, ctx: Context) -> Move:
        raise NotImplementedError(f"{type(self).__name__}.step")

    def reset(self) -> None:
        """Forget all run state (a new run, a stage change, a loaded save)."""

    def done(self, ctx: Context) -> bool:
        return False

    # -- optional hooks ---------------------------------------------------------------------------------------------
    def observe(self, ctx: Context) -> None:
        pass

    def on_enter(self, ctx: Context) -> None:
        pass

    def on_exit(self, ctx: Context) -> None:
        pass

    def preempt_exempt(self, ctx: Context, reason: str) -> bool:
        return False


def annotation_problems(cls) -> list[str]:
    """Why a skill class cannot be registered or documented (empty = fine)."""
    out = []
    if not getattr(cls, "name", ""):
        out.append("no name")
    if cls.evidence not in EVIDENCE_LABELS:
        out.append(f"evidence {cls.evidence!r} is not one of {EVIDENCE_LABELS}")
    ann = cls.annotation
    if not isinstance(ann, dict):
        return out + ["annotation is not a dict"]
    missing = [k for k in ANNOTATION_KEYS if not str(ann.get(k, "")).strip()]
    if missing:
        out.append(f"annotation missing {missing}")
    return out


# -- Registry ---------------------------------------------------------------------------------------------------------
_REGISTRY: dict[str, type] = {}


def register(skill_cls):
    """Register a Skill subclass under its `name` (usable as a class decorator). Re-registering the same class (a module
    reload) replaces it; a different class under a taken name raises ValueError."""
    if not (isinstance(skill_cls, type) and issubclass(skill_cls, Skill)):
        raise TypeError("register() takes a Skill subclass")
    bad = annotation_problems(skill_cls)
    if bad:
        raise ValueError(f"cannot register {skill_cls.__name__}: {'; '.join(bad)}")
    old = _REGISTRY.get(skill_cls.name)
    if old is not None and (old.__module__, old.__qualname__) != (skill_cls.__module__, skill_cls.__qualname__):
        raise ValueError(f"skill name {skill_cls.name!r} already registered by {old.__module__}.{old.__qualname__}")
    _REGISTRY[skill_cls.name] = skill_cls
    return skill_cls


def get(name: str) -> type:
    """The registered class for `name` (KeyError if unknown)."""
    return _REGISTRY[name]


def all() -> dict:  # noqa: A001 - the registry API name is fixed by the shared interface spec
    """Copy of {name: class}, in registration order."""
    return dict(_REGISTRY)


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def create(name: str, params: dict | None = None) -> Skill:
    return get(name)(params)


BUILTIN_MODULES = ("navigate", "combat", "stealth")


def load_builtin() -> list[str]:
    """Import the skill modules that exist so they register themselves. Returns the module names that loaded."""
    import importlib

    loaded = []
    for mod in BUILTIN_MODULES:
        try:
            importlib.import_module(f"skills.{mod}")
        except ModuleNotFoundError as e:
            if e.name != f"skills.{mod}":  # a real missing dependency inside the module is a bug, not "not written yet"
                raise
        else:
            loaded.append(mod)
    return loaded


__all__ = [
    "ANNOTATION_KEYS",
    "BUTTONS",
    "EVIDENCE_LABELS",
    "LABEL_ALERT",
    "MAX_COMBO_S",
    "MAX_COMBO_STEPS",
    "MAX_WAIT_S",
    "MOVE_KINDS",
    "NON_PLAY_LABELS",
    "ComboMove",
    "Context",
    "Move",
    "Skill",
    "Step",
    "alert_level",
    "all",
    "annotation_problems",
    "combo",
    "create",
    "get",
    "is_play_label",
    "life_frac",
    "load_builtin",
    "move_problems",
    "oxygen",
    "pos2d",
    "register",
    "stage_of",
    "unregister",
    "wait",
]
