"""The brain: picks which skill acts on each frame, with swappable decision-makers ("advisors"). Pure.

  Brain.step(ctx) -> Move          never raises; falls back to another skill, then to a plain stop / wait
  Advisor.choose(ctx, candidates)  -> skill name or None   (candidates = skills that report ready)
  Arbiter                          hysteresis: a running skill is not flipped every frame
  safety pre-emption               life critical > oxygen low > alert: beats advisor and hysteresis

Advisors: RuleAdvisor (rules + priority table, telemetry/frame-label driven), TableAdvisor (learned scores updated
from outcomes), CallableAdvisor (wraps an external model function with a timeout and a rule fallback) and
EnsembleAdvisor (majority vote). No model is bundled. Nothing here reads a clock (time is `ctx.now`), sends a key or
touches a file; the only I/O helper is load_combos(), called once at start-up, never from step().

One caveat on purity: CallableAdvisor runs the external model function on a daemon worker thread and BLOCKS the
caller (a threading.Event wait, real time) for up to its `timeout_s` on every model call, so Brain.step() can stall
that long (0.25 s default) at most once per `every_s`. Wall-clock waiting is the only time source it touches; decisions
still use `ctx.now`. A model-free brain (fn=None, rule/table/ensemble of those) never blocks.
"""

from __future__ import annotations

import json
import math
import random
import sys
import threading
from collections import Counter
from dataclasses import dataclass, field, fields
from pathlib import Path

_LIVE = str(Path(__file__).resolve().parents[1])
if _LIVE not in sys.path:
    sys.path.insert(0, _LIVE)

import skills.base as sb  # noqa: E402
from skills.base import Context, Move, alert_level, life_frac, move_problems, oxygen, pos2d, stage_of  # noqa: E402

DEFAULT_PRIORITY = ("flee_along_crumbs", "walk_trail", "goto_point")
SAFETY_REASONS = ("life", "oxygen", "alert")  # precedence, most urgent first
COMBOS_PATH = Path(__file__).resolve().parents[3] / "game-packs" / "mgs1" / "brain-combos.json"


# -- configuration ----------------------------------------------------------------------------------------------------
@dataclass
class ArbiterConfig:
    """min_hold_s: a skill keeps control at least this long (ctx.now seconds) before an advisor may replace it.
    confirm_n: the advisor must propose the same other skill this many frames in a row.
    quarantine_s: a skill that raised or returned a bad Move is not used for this long.
    max_waits: consecutive "wait" moves allowed before the skill counts as stalled.
    life_crit / o2_low / alert_min: safety thresholds (life fraction, oxygen reading, alert level).
    safety_map: reason -> skill name that takes over. fallback: skills tried (in order) when the chosen one fails."""

    min_hold_s: float = 1.0
    confirm_n: int = 3
    quarantine_s: float = 5.0
    max_waits: int = 4
    life_crit: float = 0.25
    o2_low: float = 700.0
    alert_min: int = 2
    safety_map: dict = field(
        default_factory=lambda: {
            "life": "flee_along_crumbs",
            "oxygen": "flee_along_crumbs",
            "alert": "flee_along_crumbs",
        }
    )
    fallback: tuple = ("walk_trail", "goto_point", "flee_along_crumbs")

    @classmethod
    def from_dict(cls, d: dict | None):
        d = dict(d or {})
        names = {f.name for f in fields(cls)}
        extra = sorted(set(d) - names)
        if extra:
            raise ValueError(f"unknown arbiter config keys {extra}")
        if "fallback" in d:
            d["fallback"] = tuple(d["fallback"])
        if "safety_map" in d:
            d["safety_map"] = {**cls().safety_map, **d["safety_map"]}
        cfg = cls(**d)
        if cfg.confirm_n < 1 or cfg.min_hold_s < 0 or cfg.quarantine_s < 0 or cfg.max_waits < 0:
            raise ValueError("arbiter config: confirm_n >= 1 and non-negative times required")
        return cfg


def detect_safety(ctx: Context, cfg: ArbiterConfig) -> list[str]:
    """Safety reasons active right now, most urgent first: life (below life_crit of max), oxygen (below o2_low), alert."""
    out = []
    lf = life_frac(ctx)
    if lf is not None and lf < cfg.life_crit:
        out.append("life")
    o2 = oxygen(ctx)
    if o2 is not None and o2 < cfg.o2_low:
        out.append("oxygen")
    if alert_level(ctx) >= cfg.alert_min:
        out.append("alert")
    return out


def state_summary(ctx: Context, candidates=None, active=None) -> dict:
    """A short JSON-able summary of the state: what an external planner model sees. Numbers rounded, no raw memory."""
    lf = life_frac(ctx)
    w = ctx.world
    enemies = list(getattr(w, "enemies", ()) or ()) if w is not None else []
    near = [getattr(e, "dist", None) for e in enemies if isinstance(getattr(e, "dist", None), (int, float))]
    inv = getattr(w, "inventory", None) if w is not None else None
    p = pos2d(ctx)
    return {
        "stage": stage_of(ctx),
        "label": ctx.label,
        "alert": alert_level(ctx),
        "life_frac": None if lf is None else round(lf, 2),
        "o2": oxygen(ctx),
        "pos": None if p is None else [int(p[0]), int(p[1])],
        "enemies": len(enemies),
        "nearest_enemy_dist": None if not near else int(min(near)),
        "weapon": getattr(inv, "weapon", None),
        "ammo": getattr(inv, "ammo", None),
        "stance": getattr(inv, "stance", None),
        "active": active,
        "candidates": list(candidates or []),
    }


# -- rules ------------------------------------------------------------------------------------------------------------
def make_cond(spec: dict | None):
    """Turn {"alert_min": 2, "label_in": [...]} into a predicate over Context. All keys must hold. Unknown key = ValueError.
    Keys: alert_min, alert_max, life_frac_max, life_frac_min, o2_max, label_in, label_not_in, stage_in,
    enemy_within (nearest known enemy distance below this), has_enemies (bool), has_world (bool)."""
    spec = dict(spec or {})
    known = {
        "alert_min",
        "alert_max",
        "life_frac_max",
        "life_frac_min",
        "o2_max",
        "label_in",
        "label_not_in",
        "stage_in",
        "enemy_within",
        "has_enemies",
        "has_world",
    }
    extra = sorted(set(spec) - known)
    if extra:
        raise ValueError(f"unknown rule condition keys {extra}")

    def nearest(ctx):
        es = getattr(ctx.world, "enemies", ()) or ()
        ds = [e.dist for e in es if isinstance(getattr(e, "dist", None), (int, float))]
        return min(ds) if ds else None

    def cond(ctx: Context) -> bool:
        if "alert_min" in spec and alert_level(ctx) < spec["alert_min"]:
            return False
        if "alert_max" in spec and alert_level(ctx) > spec["alert_max"]:
            return False
        lf = life_frac(ctx)
        if "life_frac_max" in spec and (lf is None or lf > spec["life_frac_max"]):
            return False
        if "life_frac_min" in spec and (lf is None or lf < spec["life_frac_min"]):
            return False
        o2 = oxygen(ctx)
        if "o2_max" in spec and (o2 is None or o2 > spec["o2_max"]):
            return False
        if "label_in" in spec and ctx.label not in spec["label_in"]:
            return False
        if "label_not_in" in spec and ctx.label in spec["label_not_in"]:
            return False
        if "stage_in" in spec and stage_of(ctx) not in spec["stage_in"]:
            return False
        if "enemy_within" in spec:
            d = nearest(ctx)
            if d is None or d >= spec["enemy_within"]:
                return False
        if "has_enemies" in spec and bool(getattr(ctx.world, "enemies", ()) or ()) != spec["has_enemies"]:
            return False
        return not ("has_world" in spec and (ctx.world is not None) != spec["has_world"])

    return cond


@dataclass(frozen=True)
class Rule:
    skill: str
    cond: object = None  # callable(ctx) -> bool, or None = always


# -- advisors ---------------------------------------------------------------------------------------------------------
class Advisor:
    """Protocol: choose(ctx, candidates) -> skill name from `candidates` or None. Optional: update(ctx, skill, reward)
    (called by the Brain when a skill the advisor picked stops; ctx is the context at selection). Optional: reset()
    (called by Brain.reset(): drop per-run state such as throttles and cached picks, keep learned values)."""

    def choose(self, ctx: Context, candidates: list[str]):  # pragma: no cover - protocol
        raise NotImplementedError

    def reset(self):
        """Per-run state hook; the default has none."""


class RuleAdvisor(Advisor):
    """First matching rule whose skill is a candidate wins; then the priority table; then alphabetical."""

    def __init__(self, priority=None, rules=None):
        self.priority = tuple(DEFAULT_PRIORITY if priority is None else priority)
        self.rules = [r if isinstance(r, Rule) else Rule(r["skill"], make_cond(r.get("if"))) for r in (rules or [])]

    def rank(self, name: str):
        return (self.priority.index(name), name) if name in self.priority else (len(self.priority), name)

    def choose(self, ctx, candidates):
        if not candidates:
            return None
        for r in self.rules:
            if r.skill in candidates and (r.cond is None or r.cond(ctx)):
                return r.skill
        return min(candidates, key=self.rank)


def default_state_key(ctx: Context):
    """Coarse state for the learned table: hunted or not, life bucket, frame label."""
    lf = life_frac(ctx)
    bucket = "?" if lf is None else "low" if lf < 0.34 else "mid" if lf < 0.67 else "high"
    return f"alert={int(alert_level(ctx) >= 2)}|life={bucket}|label={ctx.label or '-'}"


class TableAdvisor(Advisor):
    """Learned skill scores per coarse state, updated from outcomes: value += alpha * (reward - value). Unseen skills
    start at `init`; ties fall back to the rule order; `epsilon` explores with a seeded RNG (deterministic)."""

    def __init__(
        self, alpha=0.3, init=0.0, epsilon=0.0, seed=0, key_fn=default_state_key, rules: RuleAdvisor | None = None
    ):
        self.alpha, self.init, self.epsilon, self.key_fn = alpha, init, epsilon, key_fn
        self.rules = rules or RuleAdvisor()
        self.rng = random.Random(seed)
        self.values: dict[str, dict[str, list]] = {}  # key -> skill -> [value, n]

    def choose(self, ctx, candidates):
        if not candidates:
            return None
        if self.epsilon > 0 and self.rng.random() < self.epsilon:
            return self.rng.choice(sorted(candidates))
        row = self.values.get(self.key_fn(ctx), {})
        return min(candidates, key=lambda n: (-(row[n][0] if n in row else self.init), self.rules.rank(n)))

    def update(self, ctx, skill, reward):
        row = self.values.setdefault(self.key_fn(ctx), {})
        v, n = row.get(skill, [self.init, 0])
        row[skill] = [v + self.alpha * (reward - v), n + 1]

    def to_dict(self) -> dict:
        return {"schema": "aether.brain-table.v1", "values": self.values}

    def load_dict(self, d: dict):
        if d.get("schema") != "aether.brain-table.v1":
            raise ValueError("not a brain table")
        self.values = {k: {s: [float(v[0]), int(v[1])] for s, v in row.items()} for k, row in d["values"].items()}
        return self


class CallableAdvisor(Advisor):
    """Wraps an external model function.

        fn(state: dict, candidates: list[str]) -> str | None

    `state` is state_summary(ctx, ...) (JSON-able); the return value must be one of `candidates`, else it counts as
    invalid. The call runs on a daemon thread and is abandoned after `timeout_s` (the decision then comes from the
    rule `fallback`; a late answer is used on a later frame if still valid). While an abandoned call is still running,
    no second call is started. `every_s` (in ctx.now seconds) spaces the calls; between them the last answer is reused
    while it is a candidate and `ctx.now` has not gone backwards. fn=None means "no model loaded": always the fallback.
    Exceptions never propagate.

    BLOCKING: choose() waits (threading.Event.wait, real time) up to `timeout_s` for the model on every call it makes,
    so Brain.step() can stall that long, at most once per `every_s`. reset() clears the throttle, the cached pick and
    any abandoned call (a late answer from before the reset is discarded)."""

    def __init__(
        self,
        fn=None,
        fallback: Advisor | None = None,
        timeout_s=0.25,
        every_s=0.5,
        summarizer=state_summary,
        name="callable",
    ):
        self.fn, self.fallback = fn, fallback or RuleAdvisor()
        self.timeout_s, self.every_s, self.summarizer, self.name = timeout_s, every_s, summarizer, name
        self.stats = Counter()
        self._last_choice = None
        self._last_call_t = None
        self._inflight = None  # (event, box)

    def reset(self):
        self._last_choice = None
        self._last_call_t = None
        self._inflight = None
        self.fallback.reset()

    def _collect_late(self):
        if self._inflight is not None and self._inflight[0].is_set():
            box = self._inflight[1]
            self._inflight = None
            if "r" in box:
                self._last_choice = box["r"]
                self.stats["late_answer"] += 1
            else:
                self.stats["exception"] += 1

    def _call(self, state, candidates):
        ev, box = threading.Event(), {}

        def run():
            try:
                box["r"] = self.fn(state, list(candidates))
            except BaseException as e:  # noqa: BLE001 - a model wrapper may raise anything; it must not reach the brain
                box["e"] = e
            finally:
                ev.set()

        threading.Thread(target=run, daemon=True, name=f"advisor-{self.name}").start()
        if ev.wait(self.timeout_s):
            if "e" in box:
                self.stats["exception"] += 1
                return None
            return box["r"]
        self._inflight = (ev, box)
        self.stats["timeout"] += 1
        return None

    def choose(self, ctx, candidates):
        if not candidates:
            return None
        if self.fn is None:
            self.stats["no_model"] += 1
            return self.fallback.choose(ctx, candidates)
        self._collect_late()
        reuse = (
            self._last_call_t is not None
            and 0 <= ctx.now - self._last_call_t < self.every_s
            and self._last_choice in candidates
        )
        if reuse:
            return self._last_choice
        got = None
        if self._inflight is not None:
            self.stats["busy"] += 1  # an abandoned call is still running: do not pile up threads
        else:
            self._last_call_t = ctx.now
            got = self._call(self.summarizer(ctx, candidates), candidates)
            if got is not None:
                self._last_choice = got
        pick = got if got is not None else self._last_choice
        if isinstance(pick, str) and pick in candidates:
            self.stats["model_choice"] += 1
            return pick
        if pick is not None:
            self.stats["invalid"] += 1
        self.stats["fallback"] += 1
        return self.fallback.choose(ctx, candidates)


class EnsembleAdvisor(Advisor):
    """Strict majority of the member advisors wins; no majority (or members failing) = the rule fallback decides."""

    def __init__(self, advisors, fallback: Advisor | None = None):
        self.advisors = list(advisors)
        self.fallback = fallback or RuleAdvisor()
        self.stats = Counter()

    def choose(self, ctx, candidates):
        if not candidates:
            return None
        votes = Counter()
        for a in self.advisors:
            try:
                c = a.choose(ctx, list(candidates))
            except Exception:  # noqa: BLE001
                self.stats["member_error"] += 1
                continue
            if c in candidates:
                votes[c] += 1
        if votes:
            name, n = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            if n * 2 > len(self.advisors):
                return name
        self.stats["no_majority"] += 1
        return self.fallback.choose(ctx, candidates)

    def reset(self):
        for a in self.advisors:
            fn = getattr(a, "reset", None)
            if fn is not None:
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    self.stats["member_error"] += 1
        fb = getattr(self.fallback, "reset", None)
        if fb is not None:
            fb()

    def update(self, ctx, skill, reward):
        for a in self.advisors:
            up = getattr(a, "update", None)
            if up is not None:
                try:
                    up(ctx, skill, reward)
                except Exception:  # noqa: BLE001
                    self.stats["member_error"] += 1


def deterministic_stub_planner(state: dict, candidates: list[str]):
    """The stub for an external language-model planner (no model is bundled). Same signature a real planner has:
    given the short state summary and the candidate skill names, return one name. Deterministic: danger -> a retreat
    skill; an enemy close by -> a skill whose name looks like combat or stealth; otherwise the first of walk_trail,
    goto_point, else the alphabetically first candidate."""
    if state.get("alert", 0) >= 2:
        for n in candidates:
            if "flee" in n or "hide" in n:
                return n
    d = state.get("nearest_enemy_dist")
    if d is not None and d < 1500:
        for n in sorted(candidates):
            if any(k in n for k in ("sneak", "stealth", "punch", "choke", "throw", "attack")):
                return n
    for n in ("walk_trail", "goto_point"):
        if n in candidates:
            return n
    return sorted(candidates)[0] if candidates else None


# -- arbiter ----------------------------------------------------------------------------------------------------------
class Arbiter:
    """Holds the active skill and applies hysteresis to the advisor's proposals."""

    def __init__(self, cfg: ArbiterConfig):
        self.cfg = cfg
        self.epoch = 0  # counts activations, so the same skill picked again after a release is a new episode
        self.reset()

    def reset(self):
        self.active = None
        self.since = 0.0
        self.by_safety = False
        self.pending = (None, 0)

    def force(self, name, now, by_safety=False):
        self.active, self.since, self.by_safety, self.pending = name, now, by_safety, (None, 0)
        self.epoch += 1

    def release(self):
        self.active, self.by_safety, self.pending = None, False, (None, 0)

    def decide(self, now, ready, proposed, active_done=False):
        """The skill that should act. `ready`: ready, non-quarantined names. A finished or no-longer-ready active skill is
        released at once; a different proposal replaces a running skill only after min_hold_s and confirm_n frames in a
        row."""
        if self.active is not None and (self.active not in ready or active_done):
            self.release()
        if self.active is None:
            pick = proposed if proposed in ready else (ready[0] if ready else None)
            if pick is not None:
                self.force(pick, now)
            return self.active
        if proposed is None or proposed == self.active or proposed not in ready:
            self.pending = (None, 0)
            return self.active
        name, n = self.pending
        self.pending = (proposed, n + 1 if name == proposed else 1)
        if max(0.0, now - self.since) >= self.cfg.min_hold_s and self.pending[1] >= self.cfg.confirm_n:
            self.force(proposed, now)
        return self.active


# -- rewards ----------------------------------------------------------------------------------------------------------
def default_reward(prev: Context, cur: Context) -> float:
    """Outcome of one frame transition for the learned table: life lost -5 x fraction, alert raised -1, alert cleared
    +0.5, moved >= 40 units +0.05, stage changed +5."""
    r = 0.0
    a, b = life_frac(prev), life_frac(cur)
    if a is not None and b is not None:
        r += 5.0 * (b - a)
    pa, pb = alert_level(prev) >= 2, alert_level(cur) >= 2
    r += -1.0 if (pb and not pa) else 0.5 if (pa and not pb) else 0.0
    p, q = pos2d(prev), pos2d(cur)
    if p is not None and q is not None and math.hypot(p[0] - q[0], p[1] - q[1]) >= 40:
        r += 0.05
    s0, s1 = stage_of(prev), stage_of(cur)
    if s0 and s1 and s0 != s1:
        r += 5.0
    return r


def _registry_dict(registry) -> dict:
    """name -> Skill class or instance, from None (every registered skill), a dict, a list of instances or a module."""
    if registry is None:
        sb.load_builtin()
        registry = sb
    if hasattr(registry, "all") and not isinstance(registry, dict):
        return dict(registry.all())
    if isinstance(registry, dict):
        return dict(registry)
    return {x.name: x for x in registry}


# -- brain ------------------------------------------------------------------------------------------------------------
@dataclass
class Decision:
    skill: str | None = None
    why: str = ""
    proposed: str | None = None
    candidates: tuple = ()
    safety: tuple = ()
    preempted: bool = False


@dataclass
class _Episode:
    skill: str
    ctx: Context
    by_advisor: bool
    reward: float = 0.0
    n: int = 0  # frames whose reward is in `reward`


class Brain:
    """Brain(registry, advisor, arbiter_cfg).

    registry: None (every registered skill, default params), a dict {name: Skill instance or class}, a list of Skill
    instances, or anything with an all() method returning {name: class} (the skills.base module).
    advisor: an Advisor (default RuleAdvisor). arbiter_cfg: ArbiterConfig, dict or None."""

    def __init__(self, registry=None, advisor=None, arbiter_cfg=None, *, skill_params=None, reward_fn=default_reward):
        skill_params = skill_params or {}
        self.skills: dict = self._build(registry, skill_params)
        self.advisor = advisor if advisor is not None else RuleAdvisor()
        self.cfg = arbiter_cfg if isinstance(arbiter_cfg, ArbiterConfig) else ArbiterConfig.from_dict(arbiter_cfg)
        self._sync_thresholds(skill_params)
        self.arb = Arbiter(self.cfg)
        self.rules = RuleAdvisor()  # the safe chooser when the advisor fails or answers nonsense
        self.reward_fn = reward_fn
        self.stats: Counter = Counter()
        self.last = Decision()
        self.reset()

    @staticmethod
    def _build(registry, skill_params):
        registry = _registry_dict(registry)
        out = {}
        for n, s in registry.items():
            out[n] = s(skill_params.get(n)) if isinstance(s, type) else s
        return out

    def _sync_thresholds(self, skill_params):
        """One source for the danger thresholds: a skill with its own life_crit / o2_low takes the arbiter's values.
        Setting them differently on purpose (explicit skill_params) is refused: the brain would detect a danger the skill
        then reports not ready for."""
        for n, s in self.skills.items():
            params = getattr(s, "params", None)
            if not isinstance(params, dict):
                continue
            for key in ("life_crit", "o2_low"):
                if key not in params:
                    continue
                want = getattr(self.cfg, key)
                if key in (skill_params.get(n) or {}) and params[key] != want:
                    raise ValueError(f"skill {n}: {key}={params[key]} differs from the arbiter's {key}={want}")
                params[key] = want

    # -- lifecycle --------------------------------------------------------------------------------------------------
    def reset(self):
        """Forget the run: all skills, hysteresis, quarantine, episode. The open learning episode is closed first (its
        reward reaches the advisor). The advisor's learned values are kept; its per-run state (Advisor.reset) is not."""
        if getattr(self, "_episode", None) is not None:
            self._close_episode()
        for s in self.skills.values():
            self._safely(s.reset)
        self.arb.reset()
        fn = getattr(self.advisor, "reset", None)
        if fn is not None:
            self._safely(fn)
        self._entered = None
        self._entered_epoch = -1
        self._episode = None
        self._quarantine = {}
        self._prev = None
        self._stage = None
        self._waits = 0

    def undo_tap(self):
        """Forward a refused crouch/stand tap to the skill that issued it."""
        s = self.skills.get(self._entered)
        fn = getattr(s, "undo_tap", None)
        if fn is not None:
            self._safely(fn)

    def _safely(self, fn, *a):
        try:
            return fn(*a)
        except Exception:  # noqa: BLE001 - a skill hook must never take the brain down
            self.stats["hook_errors"] += 1
            return None

    # -- bookkeeping ------------------------------------------------------------------------------------------------
    def _close_episode(self):
        ep, self._episode = self._episode, None
        if ep is not None and ep.by_advisor and ep.n > 0:
            up = getattr(self.advisor, "update", None)
            if up is not None:  # the mean per-frame reward: a long-running skill must not out-weigh a short one
                self._safely(up, ep.ctx, ep.skill, ep.reward / ep.n)

    def _sync(self, name, ctx, by_advisor):
        """Make `name` (or None) the skill whose enter/exit hooks and learning episode are running."""
        if name == self._entered and (name is None or self.arb.epoch == self._entered_epoch):
            return
        if self._entered is not None:
            self._safely(self.skills[self._entered].on_exit, ctx)
            self._close_episode()
        self._entered, self._entered_epoch = name, self.arb.epoch
        self._waits = 0
        if name is not None:
            self._safely(self.skills[name].on_enter, ctx)
            self._episode = _Episode(name, ctx, by_advisor)

    def _ready(self, ctx):
        out = []
        for n, s in self.skills.items():
            if self._quarantine.get(n, -math.inf) > ctx.now:
                continue
            try:
                if s.ready(ctx):
                    out.append(n)
            except Exception:  # noqa: BLE001
                self.stats["ready_errors"] += 1
        return out

    def _is_done(self, name, ctx):
        try:
            return bool(self.skills[name].done(ctx))
        except Exception:  # noqa: BLE001
            self.stats["done_errors"] += 1
            return True

    def _choose(self, ctx, ready):
        if not ready:
            return None
        try:
            c = self.advisor.choose(ctx, list(ready))
        except Exception:  # noqa: BLE001
            self.stats["advisor_errors"] += 1
            c = None
        if c in ready:
            return c
        if c is not None:
            self.stats["advisor_invalid"] += 1
        try:
            c = self.rules.choose(ctx, list(ready))
        except Exception:  # noqa: BLE001
            c = None
        return c if c in ready else ready[0]

    def _safety_target(self, ctx, reasons, ready):
        active = self.skills.get(self.arb.active)
        for reason in reasons:
            if reason == "oxygen" and active is not None:
                exempt = self._safely(active.preempt_exempt, ctx, "oxygen")
                if exempt:
                    self.stats["oxygen_exempt"] += 1
                    continue
            tgt = self.cfg.safety_map.get(reason)
            if tgt in ready:
                return tgt
        return None

    # -- one frame --------------------------------------------------------------------------------------------------
    def step(self, ctx: Context) -> Move:
        """The Move for this frame. Never raises."""
        try:
            return self._step(ctx)
        except Exception as e:  # noqa: BLE001
            self.stats["brain_errors"] += 1
            self.last = Decision(None, f"brain error {type(e).__name__}")
            try:
                return self._emergency(ctx)
            except Exception:  # noqa: BLE001
                return Move("stop", why=f"brain error {type(e).__name__}: no usable skill")

    def _emergency(self, ctx):
        for n in self.cfg.fallback:
            s = self.skills.get(n)
            if s is None:
                continue
            try:
                if s.ready(ctx):
                    mv = s.step(ctx)
                    if not move_problems(mv):
                        return mv
            except Exception:  # noqa: BLE001
                continue
        return Move("stop", why="brain error: no usable skill")

    def _step(self, ctx):
        self.stats["steps"] += 1
        stage = stage_of(ctx)
        if stage and self._stage and stage != self._stage:
            self._on_stage_change(ctx)
        if stage:
            self._stage = stage
        for s in self.skills.values():
            self._safely(s.observe, ctx)
        if self._prev is not None and self._episode is not None:
            self._episode.reward += self._safely(self.reward_fn, self._prev, ctx) or 0.0
            self._episode.n += 1
        self._prev = ctx

        ready = self._ready(ctx)
        reasons = detect_safety(ctx, self.cfg)
        target = self._safety_target(ctx, reasons, ready) if reasons else None
        preempted = False
        if target is not None:
            preempted = True
            self.stats["preemptions"] += 1
            if self.arb.active != target:
                self.arb.force(target, ctx.now, by_safety=True)
            self.arb.by_safety = True
            proposed = target
        else:
            if reasons:
                self.stats["safety_unhandled"] += 1
            if self.arb.by_safety:  # danger over: the retreat does not stay sticky
                self.arb.release()
            proposed = self._choose(ctx, ready)
            done = self.arb.active is not None and self._is_done(self.arb.active, ctx)
            self.arb.decide(ctx.now, ready, proposed, done)
        self._sync(self.arb.active, ctx, by_advisor=not preempted)
        self.last = Decision(self.arb.active, "", proposed, tuple(ready), tuple(reasons), preempted)
        return self._execute(ctx, ready)

    def _on_stage_change(self, ctx):
        self._sync(None, ctx, False)
        self.arb.release()
        for s in self.skills.values():
            self._safely(s.reset)
        self._quarantine.clear()
        self.stats["stage_changes"] += 1

    def _run(self, name, ctx):
        """(Move or None, outcome) where outcome is ok | finished | error | invalid | stalled."""
        skill = self.skills[name]
        try:
            mv = skill.step(ctx)
        except Exception:  # noqa: BLE001
            self.stats["skill_errors"] += 1
            return None, "error"
        if move_problems(mv):
            self.stats["invalid_moves"] += 1
            return None, "invalid"
        if mv.kind == "done" and not skill.terminal:
            return None, "finished"
        if mv.kind == "wait":
            self._waits += 1
            if self._waits > self.cfg.max_waits:
                return None, "stalled"
        else:
            self._waits = 0
        return mv, "ok"

    def _execute(self, ctx, ready):
        tried = set()
        for _ in range(len(self.skills) + 1):
            name = self.arb.active
            if name is None:
                break
            mv, outcome = self._run(name, ctx)
            if mv is not None:
                self.last.skill, self.last.why = name, mv.why
                return mv
            tried.add(name)
            if outcome != "finished":
                self._quarantine[name] = ctx.now + self.cfg.quarantine_s
            self.arb.release()
            self._sync(None, ctx, False)
            nxt = self._fallback_pick(ready, tried)
            if nxt is None:
                break
            self.stats["fallbacks"] += 1
            self.arb.force(nxt, ctx.now)
            self._sync(nxt, ctx, False)
        self.last.skill = None
        if not sb.is_play_label(ctx.label):  # a cutscene / Codec / black screen is up and nothing can act: settle
            return sb.wait(0.3, f"brain: nothing to do while the screen shows {ctx.label}")
        return Move("stop", why="brain: no usable skill")

    def _fallback_pick(self, ready, tried):
        order = [n for n in self.cfg.fallback if n in ready] + [n for n in ready if n not in self.cfg.fallback]
        return next((n for n in order if n not in tried), None)


# -- combos (declarative) ---------------------------------------------------------------------------------------------
COMBO_KEYS = ("advisor", "skills", "perception", "models", "notes")
ADVISOR_TYPES = ("rule", "table", "callable", "ensemble")


def validate_combos(d: dict) -> list[str]:
    """Problems in a brain-combos dict (empty = fine)."""
    out = []
    for name, c in d.items():
        if name.startswith("_"):
            continue
        if not isinstance(c, dict):
            out.append(f"{name}: combo must be an object")
            continue
        missing = [k for k in COMBO_KEYS if k not in c]
        if missing:
            out.append(f"{name}: missing {missing}")
            continue
        if not isinstance(c["advisor"], str) or c["advisor"] not in ADVISOR_TYPES:
            out.append(f"{name}: advisor {c['advisor']!r} not in {ADVISOR_TYPES}")
        if not isinstance(c["skills"], list) or not c["skills"]:
            out.append(f'{name}: skills must be a non-empty list ("*" = every registered skill)')
        if not isinstance(c["models"], list):
            out.append(f"{name}: models must be a list")
            continue
        for m in c["models"]:
            if not isinstance(m, dict) or not all(k in m for k in ("role", "name", "license_note")):
                out.append(f"{name}: model entry needs role, name, license_note")
        if c["advisor"] == "ensemble":
            if not c.get("members"):
                out.append(f"{name}: ensemble needs members")
            else:
                allowed = tuple(t for t in ADVISOR_TYPES if t != "ensemble")
                for m in c["members"]:
                    if not isinstance(m, str) or m not in allowed:
                        out.append(f"{name}: ensemble member {m!r} not in {allowed}")
    return out


def load_combos(path=COMBOS_PATH) -> dict:
    """Read and validate brain-combos.json (start-up helper; not called from step())."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    bad = validate_combos(d)
    if bad:
        raise ValueError("; ".join(bad))
    return d


def _advisor(kind, combo, planner_fn, policy_fn, seed):
    rules = RuleAdvisor(combo.get("priority"), combo.get("rules"))
    if kind == "rule":
        return rules
    if kind == "table":
        return TableAdvisor(seed=seed, rules=rules, **combo.get("advisor_params", {}))
    if kind == "callable":
        fn = policy_fn if combo.get("model_role") == "policy" else planner_fn
        if fn is None and combo.get("model_role") != "policy":
            fn = deterministic_stub_planner  # the planner stub is deterministic; a policy model has no stub
        return CallableAdvisor(fn, rules, name=combo.get("model_role", "planner"), **combo.get("advisor_params", {}))
    raise ValueError(kind)


def build_brain(
    name, combos=None, registry=None, *, planner_fn=None, policy_fn=None, skill_params=None, seed=0
) -> Brain:
    """Build the Brain for a named combo. planner_fn / policy_fn are external model functions (see CallableAdvisor);
    when a combo needs one and none is given, llm_planner uses the deterministic stub and nitrogen_policy has no model
    (every decision comes from the rule fallback; CallableAdvisor.stats["no_model"] counts it)."""
    combos = combos if combos is not None else load_combos()
    c = combos[name]
    if c["advisor"] == "ensemble":
        members = [_advisor(m, c, planner_fn, policy_fn, seed) for m in c["members"]]
        advisor = EnsembleAdvisor(members, RuleAdvisor(c.get("priority"), c.get("rules")))
    else:
        advisor = _advisor(c["advisor"], c, planner_fn, policy_fn, seed)
    allc = _registry_dict(registry)
    reg = allc
    if "*" not in c["skills"]:
        unknown = [n for n in c["skills"] if n not in allc]
        if unknown:
            raise ValueError(f"combo {name!r}: unknown skills {unknown} (registered: {sorted(allc)})")
        reg = {n: allc[n] for n in c["skills"]}
    brain = Brain(reg, advisor, c.get("arbiter"), skill_params=skill_params)
    brain.combo = name
    return brain


__all__ = [
    "ADVISOR_TYPES",
    "Advisor",
    "Arbiter",
    "ArbiterConfig",
    "Brain",
    "CallableAdvisor",
    "Decision",
    "EnsembleAdvisor",
    "Rule",
    "RuleAdvisor",
    "TableAdvisor",
    "build_brain",
    "default_reward",
    "default_state_key",
    "detect_safety",
    "deterministic_stub_planner",
    "load_combos",
    "make_cond",
    "state_summary",
    "validate_combos",
]
