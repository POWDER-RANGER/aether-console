"""Runs a saved bot in the simulator: to score it, or to watch it."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np

from .env import make_env
from .policy import Policy
from .settings import Stage

TICKS = 120


def moments(
    policy: Policy, stage: Stage, *, arena: str, ticks: int, seed: int | None, best: bool
) -> Iterator[tuple[object, bool]]:
    """Endless matches, one decision at a time, as (state, match is over). Set .send(policy) to swap the bot."""
    env = make_env(stage, arena, ticks, seed)
    random = np.random.default_rng(seed)
    while True:
        obs, over = env.reset(), False
        newer = yield env.state, False
        policy = newer or policy
        while not over:
            choice = {agent: np.array([policy.choose(o, None if best else random)]) for agent, o in obs.items()}
            obs, _, ended, cut = env.step(choice)
            over = any(ended.values()) or any(cut.values())
            newer = yield env.state, over
            policy = newer or policy


def score(policy: Policy, stage: Stage, *, arena: str, ticks: int, matches: int, seed: int, best: bool) -> dict:
    """The same starts for every bot scored with the same seed, so two bots can be compared."""
    touches, first, goals, steps = [], [], [], 0
    count, reached, began = 0, None, None
    for state, over in moments(policy, stage, arena=arena, ticks=ticks, seed=seed, best=best):
        if began is None:
            began, count, reached = state.tick_count, 0, None
            continue
        steps += 1
        if any(car.ball_touches > 0 for car in state.cars.values()):
            count += 1
            reached = reached if reached is not None else (state.tick_count - began) / TICKS
        if over:
            touches.append(count)
            first.append(reached)
            goals.append(state.scoring_team if state.goal_scored else None)
            began = None
            if len(touches) == matches:
                break
    hit = [t for t in first if t is not None]
    spread = float(np.std(touches, ddof=1) / np.sqrt(matches)) if matches > 1 else 0.0
    return {
        "matches": matches,
        "touches_per_match": float(np.mean(touches)),
        "touches_error": 1.96 * spread,
        "matches_with_touch": len(hit) / matches,
        "seconds_to_first_touch": float(np.median(hit)) if hit else None,
        "goals_blue": sum(g == 0 for g in goals),
        "goals_orange": sum(g == 1 for g in goals),
        "minutes": steps * ticks / TICKS / 60,
    }
