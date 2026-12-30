"""What the learner looks at: for each move it could make, a short row of numbers read off the Observation.

Every number is about the MOVE ("does this take me nearer the goal, into a cone, into a wall?"), not about the screen
or the map. So up and left share what they learn, and so do two stages, or two games, that fill the same Observation.
Only things the live reader can also give are used: guard positions, yaw and vision length, the goal, and how far it is
clear in each direction. Cones here ignore walls, because the live reader does not know the walls either.
"""

from __future__ import annotations

import numpy as np
from world_state import angle_diff_deg, bearing_deg, dist2d, yaw_to_deg

from .env import ACTIONS, MOVES

NAMES = (
    "bias", "is_wait", "nearer", "blocked", "clear_ahead", "cone_now", "cone_next", "cone_soon", "inside_now",
    "inside_next", "guard_near", "guard_closing", "been_here", "turns_back", "goal_distance", "stands_in_cone",
)  # fmt: skip
STEP = 500.0  # world units one decision walks
HALF_ANGLE, NEAR, DEFAULT_RANGE = 45.0, 500.0, 6000.0  # game-packs/mgs1/stealth-params.json
BACK = {"up": "down", "down": "up", "left": "right", "right": "left"}


def cone_margin(point, guard, yaw_deg, reach):
    """How far outside a guard's cone a point is: below 0 inside, above 0 outside, held to -1..1."""
    d = dist2d(guard, point)
    if d <= NEAR:
        return -1.0
    off = abs(angle_diff_deg(bearing_deg(guard, point), yaw_deg))
    return max(-1.0, min(1.0, max((off - HALF_ANGLE) / 45.0, (d - reach) / 1500.0)))


class Senses:
    """Remembers one attempt: where each guard was a moment ago, and which spots were already walked."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.poses, self.walked, self.last = {}, {}, None

    def look(self, obs):
        """[one row per action, one column per NAME]"""
        w = obs.world
        me = w.player_xz
        spot = (round(me[0] / STEP), round(me[1] / STEP))
        self.walked[spot] = self.walked.get(spot, 0) + 1
        guards, now = [], {}
        for e in w.guards():
            if e.x is None or e.z is None or e.yaw is None:
                continue
            deg = yaw_to_deg(e.yaw)
            x0, z0, deg0 = self.poses.get(e.id, (e.x, e.z, deg))
            now[e.id] = (e.x, e.z, deg)
            guards.append((e.x, e.z, deg, e.x - x0, e.z - z0, angle_diff_deg(deg, deg0), e.vision_len or DEFAULT_RANGE))
        self.poses = now
        rows = np.zeros((len(ACTIONS), len(NAMES)), np.float32)
        goal_now = dist2d(me, obs.goal) if obs.goal else 0.0
        for i, a in enumerate(ACTIONS):
            clear = STEP if a == "wait" else obs.clearance.get(a, 0.0)
            blocked = clear < STEP
            to = me if blocked else (me[0] + MOVES[a][0] * STEP, me[1] + MOVES[a][1] * STEP)
            m = [1.0, 1.0, 1.0]
            near, closing = 1.0, 0.0
            for x, z, deg, vx, vz, turn, reach in guards:
                for k, ahead in enumerate((0, 1, 3)):
                    g = (x + vx * ahead, z + vz * ahead)
                    m[k] = min(m[k], cone_margin(to, g, deg + turn * ahead, reach))
                d = dist2d((x, z), to) / 6000.0
                if d < near:
                    near, closing = d, d - dist2d((x + vx, z + vz), to) / 6000.0
            here = (round(to[0] / STEP), round(to[1] / STEP))
            rows[i] = (
                1.0, a == "wait", (goal_now - dist2d(to, obs.goal)) / STEP if obs.goal else 0.0, blocked,
                0.0 if a == "wait" else clear / 3000.0, m[0], m[1], m[2], m[0] < 0, m[1] < 0, near, closing * 10,
                min(self.walked.get(here, 0), 5) / 5.0, self.last is not None and BACK.get(self.last) == a,
                min(goal_now / 8000.0, 1.0), 0.0,
            )  # fmt: skip
        rows[:, -1] = rows[0, 8]
        return rows

    def did(self, action):
        self.last = action
