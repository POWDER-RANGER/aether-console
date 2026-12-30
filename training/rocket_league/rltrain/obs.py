"""What the bot sees. Training and the exported bot both use this file, so they always agree.

RLGym's standard view gives field coordinates only. From those alone a bot first has to learn geometry: which way
its nose points against where the ball is. Ten more numbers say it outright, measured from the car.
"""

import numpy as np
from rlgym.rocket_league.common_values import BACK_NET_Y, CAR_MAX_SPEED, ORANGE_TEAM
from rlgym.rocket_league.obs_builders import DefaultObs

GOAL = np.array([0.0, BACK_NET_Y, 0.0])  # the one to score in: orange's view is turned round, so it is the same


class BotObs(DefaultObs):
    def _build_obs(self, agent, state, shared_info) -> np.ndarray:
        car = state.cars[agent]
        turned = car.team_num == ORANGE_TEAM
        me, ball = (car.inverted_physics, state.inverted_ball) if turned else (car.physics, state.ball)
        axes = np.stack([me.forward, np.cross(me.up, me.forward), me.up])  # ahead, to the side, above
        to_ball, to_goal = ball.position - me.position, GOAL - ball.position
        distance, open_field = np.linalg.norm(to_ball), np.linalg.norm(to_goal)
        extra = [
            axes @ to_ball / max(distance, 1.0),  # which way the ball is
            [distance / BACK_NET_Y],
            axes @ (ball.linear_velocity - me.linear_velocity) / CAR_MAX_SPEED,  # how it moves, seen from the car
            axes @ to_goal / max(open_field, 1.0),  # which way the ball has to go
        ]
        return np.concatenate([super()._build_obs(agent, state, shared_info), *extra])
