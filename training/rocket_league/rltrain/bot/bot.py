"""Your trained bot, for offline matches run by RLBot v5.

RLBot's own server starts the game in its bot mode and hands this file what is on the field. It cannot join
online matches, and it is not meant to: this bot is for offline play only.
"""

from pathlib import Path

import numpy as np
from policy import Policy
from rlbot.flat import ControllerState, GamePacket
from rlbot.managers import Bot
from rlgym.rocket_league.action_parsers import LookupTableAction
from rlgym.rocket_league.obs_builders import DefaultObs
from rlgym_compat import GameState

HERE = Path(__file__).resolve().parent


class TrainedBot(Bot):
    def initialize(self):
        self.policy = Policy.load(HERE / "policy.npz")
        self.ticks = self.policy.meta["decision_ticks"]
        self.table = LookupTableAction.make_lookup_table()
        self.obs = DefaultObs(
            **{k: np.array(v) if isinstance(v, list) else v for k, v in self.policy.meta["obs"].items()}
        )
        self.state = GameState.create_compat_game_state(self.field_info, self.match_config)
        self.next_decision = None
        self.controls = ControllerState()

    def get_output(self, packet: GamePacket) -> ControllerState:
        if not packet.balls or len(packet.players) <= self.index:
            return ControllerState()
        self.state.update(packet)
        now = packet.match_info.frame_num
        # A new decision every few ticks, as in training. After a pause or a replay, start again.
        if self.next_decision is None or now >= self.next_decision or now < self.next_decision - self.ticks:
            self.next_decision = now + self.ticks
            me = packet.players[self.index].player_id
            seen = self.obs.build_obs([me], self.state, {})[me]
            if len(seen) == self.policy.layers[0][0].shape[1]:
                self.controls = to_controls(self.table[self.policy.choose(seen)])
            self.state.reset_car_ball_touches()
        return self.controls


def to_controls(row) -> ControllerState:
    throttle, steer, pitch, yaw, roll = (float(v) for v in row[:5])
    return ControllerState(
        throttle=throttle, steer=steer, pitch=pitch, yaw=yaw, roll=roll,
        jump=bool(row[5]), boost=bool(row[6]), handbrake=bool(row[7]),
    )  # fmt: skip


if __name__ == "__main__":
    TrainedBot("powder-ranger/aether-trained-bot").run(wants_ball_predictions=False)
