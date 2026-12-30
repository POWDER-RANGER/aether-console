"""Running a game faster than normal, and proving that it is still the same game.

Three parts:
  OpenSpeedy   talks to OpenSpeedy's own 32-bit bridge program and always puts the game back to normal on the way out
  find_ceiling replays one recorded run at each speed and reports the fastest one that still ends the same way
  per_hour     attempts an hour from stage length, restart time, speed and number of copies

NOT TESTED against the real tool or the game: the commands were read from OpenSpeedy's source (GPL-3.0, commit 3d0b948,
src-bridge/src/main.rs). None of its code is copied here. See README.md for what is still open.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass

from world_state import angle_diff_deg, dist2d, yaw_to_deg

from . import safety

PIPE = r"\\.\pipe\OpenSpeedyBridge32"


# ------------------------------------------------------------------------------------------------- the speed tool


def pipe(name=PIPE, wait_s=5.0):
    """Open the bridge's pipe; returns send(command) -> reply."""
    until = time.monotonic() + wait_s
    while True:
        try:
            fh = open(name, "r+b", buffering=0)
            break
        except FileNotFoundError:
            if time.monotonic() > until:
                raise
            time.sleep(0.1)

    def send(command):
        fh.write(f"{command}\n".encode())
        return fh.read(256).decode("utf-8", "replace").strip()

    return send


class OpenSpeedy:
    """with OpenSpeedy(bridge32.exe, pid, program, sha256) as tool: tool.set(4)

    Only the bridge program is started, never OpenSpeedy's own window. Leaving the block, for any reason, sets the
    speed to 1, detaches from the game and closes the bridge."""

    def __init__(self, bridge, pid, program, sha256, *, ceiling, send=None, names=safety.running):
        seen = names()
        safety.check(seen)
        safety.check_no_speed_tool(seen)
        safety.confirm_program(program, sha256)
        self.bridge, self.pid, self.ceiling, self.send = bridge, int(pid), float(ceiling), send
        self.process = None
        self.attached = False

    def _ask(self, command):
        reply = self.send(command)
        if not reply.startswith("OK"):
            raise RuntimeError(f"OpenSpeedy answered {reply!r} to {command.split()[0]}")
        return reply

    def __enter__(self):
        try:
            if self.send is None:
                self.process = subprocess.Popen([str(self.bridge)])
                self.send = pipe()
            self._ask("SETSPEED 1")
            self.attached = True  # from here on the way out must detach, even if attaching half failed
            self._ask(f"INJECT {self.pid}")
        except BaseException:
            self.__exit__()
            raise
        return self

    def set(self, factor):
        if not 1.0 <= factor <= self.ceiling:
            raise ValueError(f"speed must be between 1 and the measured ceiling of {self.ceiling:g}")
        self._ask(f"SETSPEED {factor:g}")

    def __exit__(self, *_):
        commands = ["SETSPEED 1", f"DISABLE {self.pid}", f"EJECT {self.pid}"] if self.attached else []
        for command in [*commands, "SHUTDOWN"]:
            try:
                self.send and self.send(command)
            except OSError:
                break  # the bridge is gone already
        self.attached = False
        if self.process:
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()


# ------------------------------------------------------------------------------------------------- is it the same game?


@dataclass(frozen=True)
class Run:
    outcome: str | None
    decisions: int
    path: tuple  # per decision: (player (x, z), {guard number: (x, z, degrees)})
    late: int
    seconds: float


def replay(ground, stage, actions, clock=time.perf_counter):
    """Play a fixed list of moves and write down where everyone was after each one."""
    began = clock()
    obs = ground.reset(stage)
    path, late, outcome, n = [_where(obs)], 0, None, 0
    for a in actions:
        step = ground.step(a)
        n += 1
        path.append(_where(step.obs))
        late += step.frames > ground.frames_per_decision
        if step.outcome:
            outcome = step.outcome
            break
    return Run(outcome, n, tuple(path), late, clock() - began)


def _where(obs):
    # Guards are numbered by the order they are read in at the start; their memory addresses change on every load.
    guards = sorted(obs.world.guards(), key=lambda e: e.id)
    return obs.world.player_xz, tuple((e.x, e.z, yaw_to_deg(e.yaw)) for e in guards)


def gap(a, b):
    """The worst distance, in world units, between two runs at the same moment; a guard's turn counts 10 a degree.
    Infinite when they ended differently or do not have the same guards."""
    if (a.outcome, a.decisions) != (b.outcome, b.decisions):
        return float("inf")
    worst = 0.0
    for (me, guards), (you, others) in zip(a.path, b.path):
        if len(guards) != len(others):
            return float("inf")
        worst = max(worst, dist2d(me, you))
        for g, o in zip(guards, others):
            worst = max(worst, dist2d(g[:2], o[:2]), 10 * abs(angle_diff_deg(g[2], o[2])))
    return worst


def find_ceiling(
    ground, stage, actions, speeds=(2, 4, 8), repeats=3, slack=100.0, margin=0.75, clock=time.perf_counter
):
    """Raise the speed step by step until a recorded run no longer ends as it does at normal speed.

    Normal speed is replayed first, against itself: if the game does not repeat even then, no speed can be judged and
    the answer is 1. Training speed is `margin` of the fastest speed that matched, and is itself checked the same way."""
    normal = [replay(ground, stage, actions, clock) for _ in range(repeats)]
    own = max(gap(normal[0], r) for r in normal)
    allowed = max(slack, 2 * own)
    rows = [_row(1, normal, own, clock)]
    report = {"stage": stage, "allowed_gap": allowed, "rows": rows, "ceiling": 1.0, "training_speed": 1.0}
    if own == float("inf"):
        report["why"] = "the same moves do not end the same way twice at normal speed"
        return report

    def test(speed):
        ground.set_speed(speed)
        try:
            runs = [replay(ground, stage, actions, clock) for _ in range(repeats)]
        finally:
            ground.set_speed(1)
        worst = max(gap(normal[0], r) for r in runs)
        rows.append(_row(speed, runs, worst, clock))
        return worst <= allowed and not any(r.late for r in runs)

    for speed in speeds:
        if not test(speed):
            report["why"] = f"the run changed at {speed:g} times"
            break
        report["ceiling"] = float(speed)
    pick = max(1.0, round(report["ceiling"] * margin, 2))
    if pick > 1 and test(pick):
        report["training_speed"] = pick
    return report


def _row(speed, runs, worst, clock):
    mean = sum(r.seconds for r in runs) / len(runs)
    return {
        "speed": speed, "worst_gap": worst, "late_decisions": sum(r.late for r in runs),
        "outcome": runs[0].outcome, "attempts_per_hour": round(3600 / mean, 1) if mean > 0 else None,
    }  # fmt: skip


# ------------------------------------------------------------------------------------------------- attempts an hour


def per_hour(stage_s, restart_s, speed=1.0, copies=1, restart_speeds_up=False):
    """Attempts an hour. `stage_s` is game time at normal speed. Until it is measured, assume restarts do not speed up."""
    if stage_s <= 0 or restart_s < 0 or speed < 1 or copies < 1:
        raise ValueError("stage time must be positive, speed and copies at least 1")
    return copies * 3600 / (stage_s / speed + restart_s / (speed if restart_speeds_up else 1))
