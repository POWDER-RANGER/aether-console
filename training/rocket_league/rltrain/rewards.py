"""The reward formulas. Weights are in rewards.toml.

Each function gets one car's view of one moment and returns a plain number, about 0 to 1 at best.
To add a reward: write a function here with @reward, then give it a weight in rewards.toml.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from rlgym.api import RewardFunction
from rlgym.rocket_league.common_values import BACK_NET_Y, BALL_MAX_SPEED, CAR_MAX_SPEED

REWARDS: dict[str, Callable] = {}


def reward(function):
    REWARDS[function.__name__] = function
    return function


def _direction(vector: np.ndarray) -> np.ndarray:
    length = float(np.sqrt(vector @ vector))
    return vector / length if length > 1e-6 else vector * 0.0


@reward
def touch_ball(car, state) -> float:
    return 1.0 if car.ball_touches > 0 else 0.0


@reward
def move_to_ball(car, state) -> float:
    toward = _direction(state.ball.position - car.physics.position)
    return max(0.0, float(car.physics.linear_velocity @ toward) / CAR_MAX_SPEED)


@reward
def face_ball(car, state) -> float:
    toward = _direction(state.ball.position - car.physics.position)
    return max(0.0, float(car.physics.forward @ toward))


@reward
def speed(car, state) -> float:
    velocity = car.physics.linear_velocity
    return float(np.sqrt(velocity @ velocity)) / CAR_MAX_SPEED


@reward
def ball_to_goal(car, state) -> float:
    goal = np.array([0.0, -BACK_NET_Y if car.team_num else BACK_NET_Y, 0.0])
    toward = _direction(goal - state.ball.position)
    return max(0.0, float(state.ball.linear_velocity @ toward) / BALL_MAX_SPEED)


@reward
def goal(car, state) -> float:
    if not state.goal_scored:
        return 0.0
    return 1.0 if state.scoring_team == car.team_num else -1.0


@reward
def keep_boost(car, state) -> float:
    # Square root: the first bit of boost is worth more than the last.
    return float(np.sqrt(max(0.0, car.boost_amount) / 100.0))


class WeightedRewards(RewardFunction):
    """Adds up the formulas with your weights. A weight of 0 costs no time."""

    def __init__(self, weights: dict[str, float]):
        self.active = [(REWARDS[name], weight) for name, weight in weights.items() if weight]

    def reset(self, agents, initial_state, shared_info) -> None:
        pass

    def get_rewards(self, agents, state, is_terminated, is_truncated, shared_info):
        return {
            agent: float(sum(weight * formula(state.cars[agent], state) for formula, weight in self.active))
            for agent in agents
        }
