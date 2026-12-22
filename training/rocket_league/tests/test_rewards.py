"""Each reward pays for what rewards.toml says it pays for. Positions are SYNTHETIC."""

import math

import numpy as np
import pytest
from rlgym.rocket_league.api import Car, GameState, PhysicsObject
from rltrain.rewards import REWARDS, WeightedRewards


def body(position, velocity=(0, 0, 0), yaw=0.0):
    physics = PhysicsObject()
    physics.position = np.array(position, dtype=np.float32)
    physics.linear_velocity = np.array(velocity, dtype=np.float32)
    physics.angular_velocity = np.zeros(3, dtype=np.float32)
    physics.euler_angles = np.array([0, yaw, 0], dtype=np.float32)
    return physics


def moment(*, car=(0, 0, 17), moving=(0, 0, 0), yaw=0.0, ball=(1000, 0, 17), rolling=(0, 0, 0), team=0, **facts):
    state = GameState()
    state.ball = body(ball, rolling)
    state.goal_scored = facts.get("goal", False)
    it = Car()
    it.team_num, it.physics = team, body(car, moving, yaw)
    it.ball_touches, it.boost_amount = facts.get("touches", 0), facts.get("boost", 0.0)
    state.cars = {"me": it}
    return it, state


@pytest.mark.parametrize(
    ("name", "good", "bad"),
    [
        ("touch_ball", {"touches": 2}, {"touches": 0}),
        ("move_to_ball", {"moving": (2300, 0, 0)}, {"moving": (-2300, 0, 0)}),
        ("face_ball", {"yaw": 0.0}, {"yaw": math.pi}),
        ("speed", {"moving": (0, 2300, 0)}, {}),
        ("ball_to_goal", {"ball": (0, 0, 0), "rolling": (0, 6000, 0)}, {"ball": (0, 0, 0), "rolling": (0, -6000, 0)}),
        ("keep_boost", {"boost": 100.0}, {"boost": 0.0}),
    ],
)
def test_pays_one_for_the_best_case_and_nothing_for_the_opposite(name, good, bad):
    assert REWARDS[name](*moment(**good)) == pytest.approx(1.0, abs=1e-3)
    assert REWARDS[name](*moment(**bad)) == pytest.approx(0.0, abs=1e-3)


def test_goal_is_plus_one_for_the_scorer_and_minus_one_for_the_other_side():
    in_orange_net = {"ball": (0, 5300, 100), "goal": True}
    assert REWARDS["goal"](*moment(team=0, **in_orange_net)) == 1.0
    assert REWARDS["goal"](*moment(team=1, **in_orange_net)) == -1.0
    assert REWARDS["goal"](*moment(ball=(0, 5000, 100))) == 0.0


def test_each_team_is_paid_for_its_own_direction():
    toward_blue_net = {"ball": (0, 0, 0), "rolling": (0, -6000, 0)}
    assert REWARDS["ball_to_goal"](*moment(team=1, **toward_blue_net)) == pytest.approx(1.0)


def test_weights_add_up_and_zero_switches_off():
    _, state = moment(touches=1, moving=(2300, 0, 0))
    rewards = WeightedRewards({"touch_ball": 10.0, "move_to_ball": -0.5, "face_ball": 0.0})
    assert len(rewards.active) == 2
    assert rewards.get_rewards(["me"], state, {}, {}, {})["me"] == pytest.approx(9.5, abs=1e-3)


def test_standing_on_the_ball_does_not_divide_by_zero():
    assert REWARDS["move_to_ball"](*moment(car=(0, 0, 0), ball=(0, 0, 0))) == 0.0
