"""The practice loop: pick a stage, reset, observe, act, score, end.

It knows nothing about Metal Gear Solid. The ground, the policy, the stage order and the points all come from outside.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .env import ACTIONS, SetupFailure
from .rewards import score
from .senses import Senses


@dataclass
class Attempt:
    stage: str
    outcome: str
    points: float = 0.0
    decisions: int = 0
    frames: int = 0
    late: int = 0  # decisions during which the game ran on for more frames than asked


def attempt(ground, stage, choose, points, *, on_step=None, guard=None, late_share=0.1):
    """Play one stage to its end. `choose(rows, obs)` returns an action index.

    When too many decisions ran late, the input did not land on the frames it was meant for, so the attempt says
    nothing about the policy: it is marked setup_failure and kept out of every score."""
    senses = Senses()
    try:
        obs = ground.reset(stage)
    except SetupFailure:
        return Attempt(stage, "setup_failure")
    rows = senses.look(obs)
    out = Attempt(stage, "")
    while not out.outcome:
        if guard:
            guard()
        i = choose(rows, obs)
        senses.did(ACTIONS[i])
        step = ground.step(ACTIONS[i])
        gained = score(step.events, points)
        after = senses.look(step.obs)
        out.points += gained
        out.decisions += 1
        out.frames += step.frames
        out.late += step.frames > ground.frames_per_decision
        if on_step:
            on_step(rows[i], gained, after, step.outcome is not None)
        rows, out.outcome = after, step.outcome or ""
    if out.late > late_share * out.decisions:
        out.outcome = "setup_failure"
    return out


def judge(ground, stages, choose, points):
    """Clear rate and friends over a list of stages, each tried once, nothing learned."""
    done = [attempt(ground, s, choose, points) for s in stages]
    counted = [a for a in done if a.outcome != "setup_failure"]
    n = len(counted)
    clears = [a for a in counted if a.outcome == "clear"]
    return {
        "attempts": n,
        "setup_failures": len(done) - n,
        "clear_rate": len(clears) / n if n else 0.0,
        "spotted_rate": sum(a.outcome == "spotted" for a in counted) / n if n else 0.0,
        "timeout_rate": sum(a.outcome == "timeout" for a in counted) / n if n else 0.0,
        "decisions_when_clear": sum(a.decisions for a in clears) / len(clears) if clears else None,
    }


class Ladder:
    """Which stage next. Climb a rung when the recent clear rate passes the bar; keep revisiting the rungs below so
    that an old skill is not lost while a new one is learned."""

    def __init__(self, rungs, rng, bar=0.8, window=50, revisit=0.25):
        self.rungs, self.rng, self.bar, self.revisit = [list(r) for r in rungs], rng, bar, revisit
        self.recent = deque(maxlen=window)
        self.rung = 0

    def next(self):
        self.current = self.rung
        if self.rung and self.rng.random() < self.revisit:
            self.current = int(self.rng.integers(self.rung))
        pool = self.rungs[self.current]
        return pool[int(self.rng.integers(len(pool)))]

    def report(self, outcome):
        if self.current != self.rung or outcome == "setup_failure":
            return
        self.recent.append(outcome == "clear")
        full = len(self.recent) == self.recent.maxlen
        if full and sum(self.recent) / len(self.recent) >= self.bar and self.rung < len(self.rungs) - 1:
            self.rung += 1
            self.recent.clear()


def practise(
    ground, learner, next_stage, points, attempts, *, explore=(0.4, 0.05), learn_every=2, guard=None, log=None
):
    """Learn over `attempts` attempts. `guard()` runs before every decision and raises when practice must stop.
    `next_stage` is a Ladder, or anything with next() and report(outcome)."""
    ticks = 0

    def on_step(row, gained, after, over):
        nonlocal ticks
        learner.remember(row, gained, after, over)
        ticks += 1
        if ticks % learn_every == 0:
            learner.learn()

    for n in range(attempts):
        share = min(1.0, n / max(1, attempts * 0.6))
        eps = explore[0] + (explore[1] - explore[0]) * share
        stage = next_stage.next()
        pick = lambda rows, obs, eps=eps: learner.choose(rows, eps)
        done = attempt(ground, stage, pick, points, on_step=on_step, guard=guard)
        next_stage.report(done.outcome)
        learner.attempts += 1
        if log:
            log(done)
    return learner
