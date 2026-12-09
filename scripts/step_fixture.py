"""SYNTHETIC offline fixture for the workbench's supervised one-step.

Replays ranger_console.py's timer sequence (demo_step -> await_focus -> step_tick -> stop) on a
fake clock against a real Governor and a SyntheticReceiver. Every number this produces is
simulated time on the Governor path. It says nothing about Windows focus, SendInput, ViGEm or a
game accepting input.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import supervised_step as step

from aether.control.governor import Governor
from aether.control.intent_log import IntentLog
from aether.control.motor import MotorModel
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch
from aether.sim.receiver import SyntheticReceiver


class FakeClock:
    def __init__(self, t: float = 100.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> float:
        self.t += dt
        return self.t


@dataclass
class StepRun:
    outcome: str  # completed | aborted_focus | stopped | focus_lost
    requested_at: float
    started_at: float | None = None
    ended_at: float | None = None
    receiver: SyntheticReceiver | None = None
    governor: Governor | None = None
    clock: FakeClock | None = None
    events: list[str] = field(default_factory=list)

    @property
    def response_s(self) -> float | None:
        """Simulated time from the intent being sent to the first receipt holding the button."""
        first = self.receiver.first_move_at() if self.receiver else None
        return None if first is None or self.started_at is None else first - self.started_at

    @property
    def held_s(self) -> float | None:
        first, last = self.receiver.first_move_at(), self.receiver.last_move_at()
        return None if first is None else last - first


def make_governor(log_path: Path, clock: FakeClock, focus, seed: int | None = 0, humanize: bool = True):
    receiver = SyntheticReceiver(clock)
    motor = MotorModel(seed=seed)
    motor.p.humanize = humanize
    gov = Governor(GovernorConfig(), motor, receiver, IntentLog(log_path), KillSwitch(), focus, clock=clock)
    return gov, receiver


def run_supervised_step(
    log_path: Path,
    *,
    seed: int | None = 0,
    humanize: bool = True,
    focus_at: float = 0.0,
    focus_lost_at: float | None = None,
    stop_at: float | None = None,
    window_changes_at: float | None = None,
    ticks_after_end: int = 20,
) -> StepRun:
    """Times are seconds after the step was requested."""
    clock = FakeClock()
    t0 = clock()

    def rel() -> float:
        return clock() - t0

    def focused() -> bool:
        return rel() >= focus_at and (focus_lost_at is None or rel() < focus_lost_at)

    gov, receiver = make_governor(log_path, clock, focused, seed, humanize)
    run = StepRun("completed", t0, receiver=receiver, governor=gov, clock=clock)

    def halt(reason: str, outcome: str) -> StepRun:
        gov.handle("halt", {"reason": reason})
        run.outcome, run.ended_at = outcome, clock()
        run.events.append(f"halt:{reason}")
        for _ in range(ticks_after_end):  # stronger than the console, which stops ticking on halt
            clock.advance(step.TICK_S)
            gov.tick()
        return run

    deadline = t0 + step.FOCUS_WAIT_S
    clock.advance(step.FIRST_FOCUS_CHECK_S)
    while True:
        same = window_changes_at is None or rel() < window_changes_at
        outcome = step.focus_outcome(clock(), deadline, same, focused())
        run.events.append(f"focus:{outcome}")
        if outcome == "abort":
            return halt("Game focus unavailable", "aborted_focus")
        if outcome == "start":
            break
        clock.advance(step.FOCUS_RETRY_S)

    run.started_at = clock()
    for message in step.step_messages(clock(), seq=1):
        gov.handle(*message)
    until = clock() + step.STEP_WINDOW_S
    while True:
        if stop_at is not None and rel() >= stop_at:
            return halt("STOP", "stopped")
        if step.step_finished(clock(), until, focused()):
            return halt("Step ended", "completed" if focused() else "focus_lost")
        gov.tick()
        clock.advance(step.TICK_S)
