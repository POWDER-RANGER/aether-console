"""One simulated match: how it starts, what the bot sees, when it ends."""

from __future__ import annotations

import math

import numpy as np
from rlgym.api import DoneCondition, RLGym, StateMutator
from rlgym.rocket_league import common_values as rl
from rlgym.rocket_league.action_parsers import LookupTableAction, RepeatAction
from rlgym.rocket_league.done_conditions import (
    AnyCondition,
    GoalCondition,
    NoTouchTimeoutCondition,
    TimeoutCondition,
)
from rlgym.rocket_league.obs_builders import DefaultObs
from rlgym.rocket_league.state_mutators import FixedTeamSizeMutator, KickoffMutator, MutatorSequence

from .arena import start_simulator
from .rewards import WeightedRewards
from .settings import Stage


def make_obs() -> DefaultObs:
    """What the bot sees: 92 numbers. The same with and without an opponent, so stages share one bot."""
    return DefaultObs(
        zero_padding=1,
        pos_coef=np.array([1 / rl.SIDE_WALL_X, 1 / rl.BACK_NET_Y, 1 / rl.CEILING_Z]),
        ang_coef=1 / math.pi,
        lin_vel_coef=1 / rl.CAR_MAX_SPEED,
        ang_vel_coef=1 / rl.CAR_MAX_ANG_VEL,
        boost_coef=1 / 100,
    )


OBS_SIZE = 92
ACTION_COUNT = 90


class StartPositions(StateMutator):
    """Random spots on the ground, or a kickoff."""

    def __init__(self, stage: Stage, seed: int | None = None):
        self.stage = stage
        self.random = np.random.default_rng(seed)
        self.kickoff = KickoffMutator()

    def apply(self, state, shared_info) -> None:
        pick = self.random
        if pick.random() < self.stage.kickoff_share:
            self.kickoff.apply(state, shared_info)
            return
        zero = np.zeros(3, dtype=np.float32)
        ball = np.array([pick.uniform(-3000, 3000), pick.uniform(-4000, 4000), rl.BALL_RESTING_HEIGHT])
        state.ball.position = ball.astype(np.float32)
        state.ball.linear_velocity = zero.copy()
        state.ball.angular_velocity = zero.copy()
        placed: list[np.ndarray] = []
        for car in state.cars.values():
            for _ in range(100):
                angle = pick.uniform(-math.pi, math.pi)
                distance = pick.uniform(400, max(401, self.stage.start_distance))
                spot = ball[:2] + distance * np.array([math.cos(angle), math.sin(angle)])
                inside = abs(spot[0]) < 3500 and abs(spot[1]) < 4500 and abs(spot[0]) + abs(spot[1]) < 7000
                if inside and all(np.hypot(*(spot - other)) > 300 for other in placed):
                    break
            else:
                spot = np.array([0.0, -4000.0 + 300 * len(placed)])
            placed.append(spot)
            car.physics.position = np.array([*spot, 17.0], dtype=np.float32)
            car.physics.linear_velocity = zero.copy()
            car.physics.angular_velocity = zero.copy()
            car.physics.euler_angles = np.array([0, pick.uniform(-math.pi, math.pi), 0], dtype=np.float32)
            car.boost_amount = float(pick.uniform(0, 100))


class TouchCondition(DoneCondition):
    def reset(self, agents, initial_state, shared_info) -> None:
        pass

    def is_done(self, agents, state, shared_info):
        done = any(car.ball_touches > 0 for car in state.cars.values())
        return dict.fromkeys(agents, done)


def make_env(stage: Stage, arena: str = "generated", decision_ticks: int = 8, seed: int | None = None) -> RLGym:
    from rlgym.rocket_league.sim import RocketSimEngine

    start_simulator(arena)
    ends = [GoalCondition()] + ([TouchCondition()] if stage.end_on_touch else [])
    return RLGym(
        state_mutator=MutatorSequence(
            FixedTeamSizeMutator(blue_size=1, orange_size=1 if stage.opponent else 0), StartPositions(stage, seed)
        ),
        obs_builder=make_obs(),
        action_parser=RepeatAction(LookupTableAction(), repeats=decision_ticks),
        reward_fn=WeightedRewards(stage.rewards),
        termination_cond=AnyCondition(*ends),
        truncation_cond=AnyCondition(
            NoTouchTimeoutCondition(timeout_seconds=stage.no_touch_seconds),
            TimeoutCondition(timeout_seconds=stage.episode_seconds),
        ),
        transition_engine=RocketSimEngine(),
    )
