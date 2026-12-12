"""Brain runner: drives the game window with a Brain built from a named combo in game-packs/mgs1/brain-combos.json.

python brain_runner.py <hwnd> --combo <name> [--start new|current|save:<name>] [--cap-s N] [--max-game-overs N]
                       [--goal-stage ID | --goal-new-stages N] [--target stock] [--attempt N] [--no-record]
                       [--no-world] [--seed N] [--combos <json>] [--stop-file <path>] [--allow-close]

Same safety design as nav_runner.py (the model for this file): input goes only through LatchedOutput +
KeyboardMouseAdapter (one refusal neutralises everything), the game is brought to the front once and a focus guard
then stops the run when it loses focus, the stop file ends it, every attempt is recorded to the Aether-runs folder
(target.recorder, outside the repo), a run record is written outside the repo with run_record.write_record, finish() is
exception safe, and the run time is capped (the cap is checked BETWEEN moves: a run can overshoot by up to one move's length). Skills, brains and advisors are PURE: this file is the only place that
sends keys or reads a clock.

Executes Move kinds move, tap, combo and wait (done and stop end the run). Every Move is re-validated here
(skills.base.move_problems) and buttons the key map does not know are dropped and counted, never sent.

Supervision is the runner's, not the skills': nav_gate.Gate (skip codec/black only with a fresh label and a still
player; START only on the Continue screen with life 0 for 3 reads; stall clock on play time) is COMPOSED, not edited,
by StageGate below, which makes it work for any stage: a stage change is logged as a stage transition event (the run
goes on) and the run record lists the transitions. The run stops on the cap, the stop file, focus loss, repeated
deaths (> --max-game-overs, and never more than nav_gate.MAX_GAME_OVERS), a lost telemetry reading, a skill that
ends the run, or a goal predicate (from the combo's optional "goal" object or --goal-stage / --goal-new-stages).

A goal is only a "goal stage reached" candidate: the runner never claims a game clear; a person confirms from the
recording. Declared models in a combo are NOT loaded here (no model function is plumbed in): llm_planner uses the
deterministic stub, nitrogen_policy has no model and every decision comes from the rule fallback; the run record says
so. NOT RUN live: everything in this file is SYNTHETIC-tested only (tests/agent_eval/test_brain_runner.py).
Not wired in (NOT IMPLEMENTED): nav_runner's safe-exit routine for low oxygen (it needs Nav.exit_step); the brain's own
oxygen pre-emption is the only low-oxygen protection.

Events: one JSON object per line on stdout: {"t":..,"kind":..,...}. kinds include start, start_point, warning, telemetry,
world, recording, brain, transition, respawn, game_over, goal, summary, stop, run_record. compare.py reads "run_record" and "stop".
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE), str(HERE.parent), str(HERE.parent.parent / "src"), str(HERE.parent.parent / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nav_gate as ng  # noqa: E402
import skills.base as sb  # noqa: E402
from run_record import ModelUse, default_root, write_record  # noqa: E402
from skills.base import Context, Move, move_problems  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402

GAME = "mgs1-brain"
RUNNER = "brain_runner"
STOP = HERE / "dock_runner.stop"
COMBOS = HERE.parent.parent / "game-packs" / "mgs1" / "brain-combos.json"
TICK_S = 0.03  # key-hold check period (stop file and focus are looked at this often)
TAP_S = 0.07
TAP_GAP_S = 0.12
START_TAP_S = 0.12
SKIP_TAP_S = 0.06
GOAL_KEYS = ("stage", "stage_in", "new_stages")
RESULT_KEYS = ("why", "outcome", "seconds", "goal_reached")


# -- configuration ----------------------------------------------------------------------------------------------------
@dataclass
class Config:
    hwnd: int
    combo: str
    start: str = "current"
    cap_s: float = 240.0
    max_game_overs: int = 3
    goal: dict | None = None
    target: str = "stock"
    record: bool = True
    world: bool = True
    attempt: int | None = None
    seed: int = 0
    combos_path: Path = COMBOS
    stop_file: Path = STOP
    allow_close: bool = False


def parse_args(argv=None) -> Config:
    p = argparse.ArgumentParser(prog="brain_runner.py", description=__doc__.split("\n\n")[0])
    p.add_argument("hwnd", type=int)
    p.add_argument("--combo", required=True)
    p.add_argument(
        "--start",
        default="current",
        help="new | current | save:<name>; 'new' relaunches (KILLS) the game and needs --allow-close",
    )
    p.add_argument("--cap-s", type=float, default=240.0)
    p.add_argument("--max-game-overs", type=int, default=3)
    p.add_argument("--goal-stage", default=None, help="stop (goal candidate) on entering this stage id")
    p.add_argument("--goal-new-stages", type=int, default=None, help="stop after entering N new stages")
    p.add_argument("--target", default="stock")
    p.add_argument("--attempt", type=int, default=None)
    p.add_argument("--no-record", action="store_true")
    p.add_argument("--no-world", action="store_true")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--combos", default=str(COMBOS))
    p.add_argument("--stop-file", default=str(STOP))
    p.add_argument("--allow-close", action="store_true", help="let a 'new' start close and relaunch the running game")
    a = p.parse_args(argv)
    if not (a.cap_s > 0 and math.isfinite(a.cap_s)):
        p.error("--cap-s must be a positive number")
    if a.max_game_overs < 0:
        p.error("--max-game-overs must be >= 0")
    goal = None
    if a.goal_stage:
        goal = {"stage": a.goal_stage}
    elif a.goal_new_stages is not None:
        goal = {"new_stages": a.goal_new_stages}
    return Config(
        a.hwnd,
        a.combo,
        a.start,
        a.cap_s,
        a.max_game_overs,
        goal,
        a.target,
        not a.no_record,
        not a.no_world,
        a.attempt,
        a.seed,
        Path(a.combos),
        Path(a.stop_file),
        a.allow_close,
    )


# -- goal predicate (pure) ---------------------------------------------------------------------------------------------
def goal_problems(goal) -> list[str]:
    """Why a goal object is unusable (empty = fine). None / {} = no goal. Keys: stage (one id), stage_in (list of ids),
    new_stages (int >= 1: that many distinct stages entered after the first one seen)."""
    if not goal:
        return []
    if not isinstance(goal, dict):
        return ["goal must be an object"]
    out = [f"unknown goal key {k!r}" for k in sorted(set(goal) - set(GOAL_KEYS))]
    if "stage" in goal and not (isinstance(goal["stage"], str) and goal["stage"]):
        out.append("goal.stage must be a non-empty string")
    if "stage_in" in goal and not (
        isinstance(goal["stage_in"], list) and goal["stage_in"] and all(isinstance(s, str) for s in goal["stage_in"])
    ):
        out.append("goal.stage_in must be a non-empty list of strings")
    n = goal.get("new_stages")
    if "new_stages" in goal and not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
        out.append("goal.new_stages must be an integer >= 1")
    if not any(k in goal for k in GOAL_KEYS):
        out.append(f"goal needs one of {GOAL_KEYS}")
    return out


def goal_reached(goal, entered: list[str], first_stage: str | None = None) -> bool:
    """`entered` = the stages entered by transitions, in order. The stage the run began in (`first_stage`) never counts,
    not even after leaving it and coming back (a stray stage reading, e.g. on a load screen, must not end a run), so a
    goal naming the first stage cannot fire; "new_stages" counts distinct stages other than the first one."""
    if not goal or goal_problems(goal):
        return False
    new = {s for s in entered if s != first_stage}
    if "stage" in goal and goal["stage"] in new:
        return True
    if "stage_in" in goal and any(s in new for s in goal["stage_in"]):
        return True
    return "new_stages" in goal and len(new) >= goal["new_stages"]


# -- supervision: nav_gate.Gate composed for any stage -----------------------------------------------------------------
class StageGate:
    """nav_gate.Gate for a run that may cross stages. A Gate treats a stage other than its own as "candidate" (stop); here
    the first stage seen becomes the gate's stage, and a later stage change swaps in a fresh Gate for the new stage
    (so the stall clock restarts, as it should after a stage change) that carries the death count over. The change is
    exposed once through take_transition(). nav_gate.py itself is not touched. Pure: time and readings come in."""

    def __init__(self, gate_factory=ng.Gate):
        self.factory = gate_factory
        self.stage: str | None = None
        self.gate = gate_factory("?")  # placeholder until the first stage name is read (telemetry gaps are tolerated)
        self._pending: dict | None = None
        self.first_stage: str | None = None

    @property
    def game_overs(self) -> int:
        return self.gate.game_overs

    def _swap(self, stage):
        old = self.gate
        self.gate = self.factory(stage)
        # dead_since/dead_reads/last_start too: a stage change during a death sequence must not restart the Continue budget
        for k in ("game_overs", "seen_play", "dead_reads", "dead_since", "last_start"):
            if hasattr(old, k):
                setattr(self.gate, k, getattr(old, k))

    def decide(self, gs, label, seq, now):
        st = getattr(gs, "stage", None) if gs is not None else None
        if st:
            if self.stage is None:
                self.stage = self.first_stage = st
                self._swap(st)
            elif st != self.stage:
                self._pending = {"from": self.stage, "to": st}
                self.stage = st
                self._swap(st)
        return self.gate.decide(gs, label, seq, now)

    def take_transition(self):
        t, self._pending = self._pending, None
        return t


# -- statistics (pure) -------------------------------------------------------------------------------------------------
@dataclass
class RunStats:
    """What a run did, for the run record and compare.py. Pure bookkeeping."""

    reads: int = 0
    life_sum: float = 0.0
    life_n: int = 0
    alerts: int = 0  # rising edges of an alert reading >= 2 (evasion or alert)
    min_life_frac: float | None = None
    transitions: list = field(default_factory=list)  # {"t","from","to"}
    skill_steps: Counter = field(default_factory=Counter)
    move_kinds: Counter = field(default_factory=Counter)
    dropped_buttons: Counter = field(default_factory=Counter)
    respawns: int = 0
    skips: int = 0
    stages_seen: list = field(default_factory=list)
    _hunted: bool = False

    def note_stage(self, stage):
        """Record a stage the gate has seen, so a run that ends right on a transition still counts the new stage."""
        if stage and stage not in self.stages_seen:
            self.stages_seen.append(stage)

    def observe(self, ctx: Context):
        self.reads += 1
        lf = sb.life_frac(ctx)
        if lf is not None:
            self.life_sum += lf
            self.life_n += 1
            self.min_life_frac = lf if self.min_life_frac is None else min(self.min_life_frac, lf)
        hunted = sb.alert_level(ctx) >= 2
        if hunted and not self._hunted:
            self.alerts += 1
        self._hunted = hunted
        st = sb.stage_of(ctx)
        if st and st not in self.stages_seen:
            self.stages_seen.append(st)

    def summary(self) -> dict:
        first = self.transitions[0]["t"] if self.transitions else None
        return dict(
            reads=self.reads,
            mean_life_frac=None if not self.life_n else round(self.life_sum / self.life_n, 3),
            min_life_frac=None if self.min_life_frac is None else round(self.min_life_frac, 3),
            alerts=self.alerts,
            stages_seen=list(self.stages_seen),
            stages_reached=len(self.stages_seen),
            transitions=list(self.transitions),
            time_to_first_new_stage_s=first,
            respawns=self.respawns,
            skips=self.skips,
            skill_steps=dict(self.skill_steps),
            move_kinds=dict(self.move_kinds),
            dropped_buttons=dict(self.dropped_buttons),
        )


# -- the loop (all side effects injected) ------------------------------------------------------------------------------
@dataclass
class Io:
    """Every side effect the loop has, so tests run it without the game.
    read_gs() -> telemetry.GameState | None; read_world() -> world_state.WorldState | None; latest() -> (frame, label,
    seq); out: LatchedOutput-like with apply(GamepadFrame) -> bool and neutral(); focused() / stop_requested() -> bool;
    now() -> seconds (monotonic); sleep(s); emit(kind, **fields); mapped: the buttons the key map can press (None = all)."""

    read_gs: Callable
    read_world: Callable
    latest: Callable
    out: object
    focused: Callable
    stop_requested: Callable
    now: Callable
    sleep: Callable
    emit: Callable = lambda kind, **kw: None  # noqa: E731
    mapped: frozenset | None = None


class Runner:
    """The supervised brain loop. run() returns a result dict and never raises; the keys are always released."""

    def __init__(self, brain, io: Io, *, cap_s=240.0, max_game_overs=3, goal=None, gate: StageGate | None = None):
        self.brain, self.io = brain, io
        self.cap_s, self.max_game_overs, self.goal = cap_s, max_game_overs, goal
        self.gate = gate or StageGate()
        self.stats = RunStats()
        self.steps = 0
        self.why: str | None = None
        self.goal_reached = False
        self.t0 = 0.0
        self.seconds = 0.0

    # -- output primitives (every one checks stop file and focus, and refuses when the guard latched) ----------------
    def _check(self):
        if self.io.stop_requested():
            return "stop_file"
        if not self.io.focused():
            return "focus_loss"
        return None

    def _frame(self, buttons):
        keep = frozenset(buttons)
        if self.io.mapped is not None:
            for b in sorted(keep - self.io.mapped):
                self.stats.dropped_buttons[b] += 1
            keep &= self.io.mapped
        return GamepadFrame(buttons=keep)

    def _hold(self, buttons, secs):
        """Hold `buttons` for `secs` with TICK_S checks. Returns "ok" or why it ended. One frame is always applied
        first, so a refusal (focus latch) is seen even for a zero-length hold."""
        io = self.io
        end = io.now() + max(0.0, float(secs))
        frame = self._frame(buttons)
        while True:
            why = self._check()
            if why:
                return why
            if not io.out.apply(frame):
                return "refused"
            if io.now() >= end:
                break
            io.sleep(min(TICK_S, max(0.0, end - io.now())) or TICK_S)
        io.out.neutral()
        return "ok"

    def _idle(self, secs):
        """Neutral for `secs` (waits, combo gaps), still watching the stop file and focus."""
        io = self.io
        io.out.neutral()
        end = io.now() + max(0.0, float(secs))
        while io.now() < end:
            why = self._check()
            if why:
                return why
            io.sleep(min(TICK_S, max(0.0, end - io.now())) or TICK_S)
        return "ok"

    def _tap(self, button, secs=TAP_S):
        return self._hold({button}, secs or TAP_S)

    def _combo(self, mv):
        for st in mv.steps:
            r = self._hold(st.buttons, st.hold_s) if st.buttons else self._idle(st.hold_s)
            if r != "ok":
                return r
            r = self._idle(st.gap_s)
            if r != "ok":
                return r
        return "ok"

    def execute(self, mv) -> str:
        """Run one validated Move; "ok" or the reason it ended early. Kinds: move, tap, combo, wait."""
        if mv.kind == "move":
            return self._hold(mv.buttons, mv.hold_s)
        if mv.kind == "tap":
            for b in sorted(mv.buttons):
                r = self._tap(b, mv.hold_s)
                if r != "ok":
                    if hasattr(self.brain, "undo_tap"):
                        self.brain.undo_tap()  # not delivered (refused, stop file, focus loss): no stance change
                    return r
            return self._idle(TAP_GAP_S)
        if mv.kind == "combo":
            return self._combo(mv)
        if mv.kind == "wait":
            return self._idle(mv.hold_s)
        return f"unsupported move kind {mv.kind}"

    # -- the loop ---------------------------------------------------------------------------------------------------
    def _read(self, fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001 - a failed read is a missing reading, never a crash
            return None

    def _brain_step(self, ctx):
        try:
            return self.brain.step(ctx)
        except Exception as e:  # noqa: BLE001 - Brain.step never raises; a replacement might
            return Move("stop", why=f"brain raised {type(e).__name__}")

    def run(self) -> dict:
        io = self.io
        self.t0 = io.now()
        try:
            self.why = self._loop()
        except Exception as e:  # noqa: BLE001 - reported, then everything is released below
            self.why = f"exception: {type(e).__name__}: {str(e)[:200]}"
        finally:
            try:
                io.out.neutral()
            except Exception:  # noqa: BLE001
                pass
            self.seconds = round(io.now() - self.t0, 2)
        return self.result()

    def result(self) -> dict:
        why = self.why or "not run"
        outcome = "goal_stage_candidate" if self.goal_reached else f"stopped:{why}"
        return dict(
            why=why,
            outcome=outcome,
            seconds=self.seconds,
            goal_reached=self.goal_reached,
            steps=self.steps,
            game_overs=self.gate.game_overs,
            stage=self.gate.stage,
            first_stage=self.gate.first_stage,
            **self.stats.summary(),
        )

    def _loop(self) -> str:
        io, st = self.io, self.stats
        while True:
            why = self._check()
            if why:
                return why
            t = io.now() - self.t0
            if t > self.cap_s:
                return "cap"
            gs = self._read(io.read_gs)
            world = self._read(io.read_world)
            frame_info = self._read(io.latest) or (None, None, 0)
            _, label, seq = frame_info
            now = io.now()
            act = self.gate.decide(gs, label, seq, now)
            st.note_stage(self.gate.stage)
            tr = self.gate.take_transition()
            if tr is not None:
                tr = dict(tr, t=round(now - self.t0, 2))
                st.transitions.append(tr)
                io.emit("transition", **tr)
                if goal_reached(self.goal, [x["to"] for x in st.transitions], self.gate.first_stage):
                    self.goal_reached = True
                    io.emit(
                        "goal",
                        at=tr["t"],
                        stage=tr["to"],
                        note="goal stage reached; a person confirms from the recording",
                    )
                    return "goal_reached"
            if self.gate.game_overs > self.max_game_overs:
                return f"game over limit ({self.max_game_overs}) reached"
            if act.kind == "stop":
                return act.why
            if act.kind == "wait":
                io.out.neutral()
                io.sleep(0.08)
                continue
            if act.kind == "respawned":
                self.brain.reset()
                st.respawns += 1
                io.emit("respawn", game_overs=self.gate.game_overs)
                continue
            if act.kind in ("skip", "start"):
                r = self._tap(
                    "EAST" if act.kind == "skip" else "START", SKIP_TAP_S if act.kind == "skip" else START_TAP_S
                )
                if r != "ok":
                    return r
                if act.kind == "start":
                    io.emit("game_over", n=self.gate.game_overs)
                else:
                    st.skips += 1
                io.sleep(0.12)
                continue
            # act.kind == "nav" (a stale "candidate" cannot occur: StageGate swaps the gate to the new stage first)
            ctx = Context(gs=gs, world=world, label=label, now=now - self.t0, seq=seq)
            st.observe(ctx)
            mv = self._brain_step(ctx)
            self.steps += 1
            skill = getattr(getattr(self.brain, "last", None), "skill", None)
            st.move_kinds[mv.kind] += 1
            if skill:
                st.skill_steps[skill] += 1
            if self.steps % 4 == 0 or mv.kind != "move":
                io.emit(
                    "brain",
                    move=mv.kind,
                    skill=skill,
                    buttons=sorted(mv.buttons),
                    why=mv.why,
                    stage=sb.stage_of(ctx),
                    pos=sb.pos2d(ctx),
                    alert=sb.alert_level(ctx),
                    label=label,
                )
            if mv.kind == "done":
                return "brain_done"
            if mv.kind == "stop":
                return f"brain_stop: {mv.why}"
            bad = move_problems(mv)
            if bad:
                return f"invalid_move: {'; '.join(bad)[:160]}"
            r = self.execute(mv)
            if r != "ok":
                return r
            io.sleep(0.005)


# -- combos and the run record -----------------------------------------------------------------------------------------
def build(cfg: Config):
    """(brain, combo dict, goal). Builds the Brain for cfg.combo from the combos file. Raises ValueError for an unknown
    combo or an unusable goal. Never touches the game."""
    from brain import build_brain, load_combos

    combos = load_combos(cfg.combos_path)
    if cfg.combo not in combos or cfg.combo.startswith("_"):
        raise ValueError(f"unknown combo {cfg.combo!r}; known: {sorted(k for k in combos if not k.startswith('_'))}")
    combo = combos[cfg.combo]
    goal = cfg.goal if cfg.goal is not None else combo.get("goal")
    bad = goal_problems(goal)
    if bad:
        raise ValueError(f"combo {cfg.combo!r}: " + "; ".join(bad))
    brain = build_brain(cfg.combo, combos, seed=cfg.seed)  # registry None: every registered skill
    return brain, combo, goal


def model_uses(combo: dict) -> list[ModelUse]:
    """Run-record model entries. Declared models are NOT loaded by this runner (no function is plumbed in), and the
    entries say so; a combo without models records an explicit none."""
    uses = [
        ModelUse(
            m.get("role", "?"),
            str(m.get("name", "?"))[:120],
            "none",
            {"loaded": False, "declared": True, "license_note": str(m.get("license_note", ""))[:200]},
        )
        for m in combo.get("models", [])
        if isinstance(m, dict)
    ]
    return uses or [ModelUse("policy", "none", "none", {"brain": f"advisor {combo.get('advisor')}, no model declared"})]


def effective_game_overs(n: int) -> int:
    """The death budget really in force: nav_gate.Gate stops at nav_gate.MAX_GAME_OVERS whatever --max-game-overs says."""
    return min(n, ng.MAX_GAME_OVERS)


def run_extra(cfg: Config, combo: dict, result: dict, live: dict) -> dict:
    """The run-record "extra" object (compare.py reads these keys; keep them stable)."""
    return dict(
        combo=cfg.combo,
        advisor=combo.get("advisor"),
        start=cfg.start,
        attempt=cfg.attempt,
        goal=cfg.goal if cfg.goal is not None else combo.get("goal"),
        cap_s=cfg.cap_s,
        max_game_overs=cfg.max_game_overs,
        max_game_overs_effective=effective_game_overs(cfg.max_game_overs),
        models_loaded=False,
        **{k: v for k, v in result.items() if k != "outcome"},
        **live,
        note="runner outcome only; a goal stage is a candidate and a clear is decided from the screen",
    )


# -- live shell --------------------------------------------------------------------------------------------------------
def main(argv=None) -> int:  # pragma: no cover - live shell, needs the game
    cfg = parse_args(argv)
    try:
        brain, combo, goal = build(cfg)
        from start_points import parse_start

        parse_start(cfg.start)
    except (ValueError, KeyError, OSError) as e:
        print(json.dumps(dict(kind="error", why=f"setup: {e}")), flush=True)
        return 2
    cfg.goal = goal
    if cfg.max_game_overs > ng.MAX_GAME_OVERS:
        print(
            json.dumps(
                dict(
                    kind="warning",
                    why=f"--max-game-overs {cfg.max_game_overs} is capped to nav_gate.MAX_GAME_OVERS={ng.MAX_GAME_OVERS}",
                )
            ),
            flush=True,
        )
    t0 = time.monotonic()

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw), default=str), flush=True)

    h = cfg.hwnd
    live: dict = dict(video=None, shots=[], start_result=None, refused_frames=None, world_reader=None)
    result: dict = dict(why="not run", outcome="stopped:not run", seconds=0.0, goal_reached=False)
    out = adapter = feed = tele_close = rec = world_close = None
    try:
        from dock_plan import FrameFeed
        from game_target import get as get_target
        from game_target import keymap
        from mgs_dock_brain import scene_motion
        from mgs_intel import load_intel
        from output_guard import LatchedOutput
        from recorder import DEFAULT_DIR
        from recorder import name as video_name
        from scene_watch import classify
        from start_points import apply_start
        from telemetry import open_for_window
        from winfocus import bring_to_front, u

        from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

        target = get_target(cfg.target)
        if cfg.start != "current":
            sr = apply_start(cfg.start, h, allow_close=cfg.allow_close)
            live["start_result"] = dict(ok=sr.ok, why=sr.why, seconds=sr.seconds, spec=sr.spec)
            ev("start_point", **live["start_result"])
            if not sr.ok:
                result.update(why=f"start_failed: {sr.why}", outcome="not_started")
                return 3
            h = sr.hwnd or h
        _, keys, _, _ = load_intel()
        keys = keymap(keys, target)
        focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
        bring_to_front(h, 3.0)  # the guard still stops the run if focus is lost afterwards
        try:
            tele, tele_close = open_for_window(h)
        except (ValueError, OSError, ImportError) as e:
            result.update(why="telemetry_unavailable", outcome="stopped:telemetry_unavailable")
            ev("telemetry", status="unavailable", error=str(e)[:200])
            return 4
        ev("telemetry", status="open")
        world = None
        if cfg.world:
            try:
                from world_reader import open_for_window as open_world

                world, world_close = open_world(h)
                live["world_reader"] = "open"
            except (ValueError, OSError, ImportError) as e:
                live["world_reader"] = f"unavailable: {str(e)[:120]}"
        else:
            live["world_reader"] = "disabled"
        ev("world", status=live["world_reader"])

        def read_world():
            if world is None:
                return None
            ws = world.read()
            return ws if ws.readable else None

        if cfg.record:  # every attempt is recorded to the Aether-runs folder (outside the repo)
            tag = f"brain-{cfg.combo}"
            n = cfg.attempt or len(list(DEFAULT_DIR.glob(f"*_{tag}_attempt*.mp4"))) + 1
            rec = target.recorder(str(video_name(tag, n)), h)
            ev("recording", started=rec.start(), path=str(rec.path))
            live["video"] = str(rec.path)
        adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
        out = LatchedOutput(adapter, focused)
        feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
        if feed.wait_newer(0, timeout=3.0) is None:
            result.update(why="no_frames", outcome="stopped:no_frames")
            return 5
        io = Io(
            read_gs=tele.read,
            read_world=read_world,
            latest=feed.latest,
            out=out,
            focused=focused,
            stop_requested=cfg.stop_file.exists,
            now=time.monotonic,
            sleep=time.sleep,
            emit=ev,
            mapped=frozenset(keys) | {"START"},
        )
        out.arm(RUNNER)
        ev(
            "start",
            combo=cfg.combo,
            advisor=combo.get("advisor"),
            cap_s=cfg.cap_s,
            goal=goal,
            start=cfg.start,
            max_game_overs_effective=effective_game_overs(cfg.max_game_overs),
        )
        runner = Runner(brain, io, cap_s=cfg.cap_s, max_game_overs=cfg.max_game_overs, goal=goal, gate=StageGate())
        result = runner.run()
        live["brain_stats"] = dict(brain.stats)
        return 0
    except Exception as e:  # noqa: BLE001 - report it, then release everything below
        result.update(why=f"exception: {type(e).__name__}: {str(e)[:200]}", outcome="stopped:exception")
        return 1
    finally:
        for name, fn in (
            ("neutral", lambda: out and out.stop("exit")),
            ("adapter", lambda: adapter and adapter.close()),
            ("feed", lambda: feed and feed.stop()),
            ("recording", lambda: rec and ev("recording_stopped", **(rec.stop() or {}))),
            ("telemetry", lambda: tele_close and tele_close()),
            ("world", lambda: world_close and world_close()),
        ):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - every cleanup step runs even if one fails
                ev("cleanup_failed", step=name, error=str(e)[:200])
        live["refused_frames"] = getattr(out, "refused", None)
        try:
            ev(
                "summary",
                max_game_overs_effective=effective_game_overs(cfg.max_game_overs),
                **{k: v for k, v in result.items() if k not in ("transitions",)},
            )
        except Exception as e:  # noqa: BLE001
            ev("cleanup_failed", step="summary", error=str(e)[:200])
        ev("stop", why=result.get("why"))
        try:
            path = write_record(
                GAME, RUNNER, model_uses(combo), result.get("outcome", "stopped:unknown"),
                extra=run_extra(cfg, combo, result, live),
            )  # fmt: skip
            ev("run_record", path=str(path), outcome=result.get("outcome"), root=str(default_root()))
        except Exception as e:  # noqa: BLE001
            ev("run_record_failed", error=str(e)[:300])


if __name__ == "__main__":
    sys.exit(main())
