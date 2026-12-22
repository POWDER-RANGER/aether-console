"""A stand-in sneaking room, drawn from a number, that runs anywhere. SYNTHETIC: it is not the game.

Top-down, in the game's axes and units: reach the goal without entering a guard's view cone. The cone's half angle and
its always-seen distance come from game-packs/mgs1/stealth-params.json. The cone is SHORTER than the game's (3000 units
against 5000 or 6000) so that a small room can be crossed at all, and guards never hear, chase or react.

A stage name is "<level>:<number>". Same name, same room, same guards, every time, as in a real VR stage:
    walk    no guard, only walls
    turner  one guard who stands and turns
    patrol  one guard who walks a line and turns at its ends
    pair    two patrols
Every room is checked to be winnable by a search that knows the guards' future.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from world_state import Enemy, WorldState, bearing_deg, deg_to_yaw, dist2d

from . import ROOT
from .env import ACTIONS, MOVES, Observation, Step

LEVELS = ("walk", "turner", "patrol", "pair")
CELL = 500  # world units walked in one decision: 6 frames at 30 a second is 2500 a second (measured on foot: 2700)
COLS, ROWS = 16, 12
RANGE = 3000
LIMIT = 90  # decisions before the attempt times out: 18 seconds of game time


def _param(name):
    doc = json.loads((ROOT / "game-packs" / "mgs1" / "stealth-params.json").read_text(encoding="utf-8"))
    return float(doc["skills"]["avoid_vision_cone"][name]["value"])


HALF_ANGLE, NEAR = _param("half_angle_deg"), _param("min_dist")


@dataclass(frozen=True)
class Room:
    name: str
    walls: np.ndarray  # [row, col] True where solid
    start: tuple  # (col, row)
    goal: tuple
    guards: tuple  # per guard: ((x, z, degrees), ...) one pose per decision
    seen: np.ndarray  # [decision, row, col] True where a guard would see the player
    best: int  # fewest decisions that clear it


def centre(cell):
    return (cell[0] * CELL + CELL / 2, cell[1] * CELL + CELL / 2)


def _patrol(a, b, speed=250, pause=2):
    """Poses for walking a to b and back: a stop at each end, turning 45 degrees a decision."""
    out = []
    for p, q in ((a, b), (b, a)):
        head = bearing_deg(p, q)
        n = max(1, round(dist2d(p, q) / speed))
        out += [(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n, head) for i in range(n)]
        out += [(q[0], q[1], head)] * pause
        out += [(q[0], q[1], (head + 45 * k) % 360) for k in (1, 2, 3)]
    return out


def view(walls, x, z, degrees):
    """Which cells a guard at (x, z) sees: in range, inside the cone, and no wall on the line between."""
    cols, rows = np.meshgrid(np.arange(COLS), np.arange(ROWS))
    dx, dz = cols * CELL + CELL / 2 - x, rows * CELL + CELL / 2 - z
    dist = np.hypot(dx, dz)
    off = np.abs((np.degrees(np.arctan2(dx, dz)) - degrees + 180) % 360 - 180)
    hit = (dist <= NEAR) | ((dist <= RANGE) & (off <= HALF_ANGLE))
    t = np.linspace(0, 1, 4 * RANGE // CELL)[:, None, None]
    c = np.clip(((x + dx * t) // CELL).astype(int), 0, COLS - 1)
    r = np.clip(((z + dz * t) // CELL).astype(int), 0, ROWS - 1)
    return hit & ~walls[r, c].any(axis=0) & ~walls


def _fewest(walls, seen, start, goal):
    """Fewest decisions to the goal unseen, knowing where every guard will be; None when it cannot be done."""
    here = np.zeros((ROWS, COLS), bool)
    here[start[1], start[0]] = True
    for t in range(1, LIMIT + 1):
        n = here.copy()
        n[1:] |= here[:-1]
        n[:-1] |= here[1:]
        n[:, 1:] |= here[:, :-1]
        n[:, :-1] |= here[:, 1:]
        here = n & ~walls & ~seen[t]
        if here[goal[1], goal[0]]:
            return t
        if not here.any():
            return None
    return None


@lru_cache(maxsize=4096)
def room(name):
    level, number = name.split(":")
    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}")
    rng = random.Random(f"{level}/{int(number)}")
    while True:
        walls = np.zeros((ROWS, COLS), bool)
        for _ in range(rng.randint(4, 7)):
            w, h = rng.choice(((1, 3), (3, 1), (2, 2), (1, 4), (4, 1)))
            c, r = rng.randint(1, COLS - w - 1), rng.randint(1, ROWS - h - 1)
            walls[r : r + h, c : c + w] = True
        start, goal = (rng.randint(0, 2), rng.randrange(ROWS)), (rng.randint(COLS - 3, COLS - 1), rng.randrange(ROWS))
        if walls[start[1], start[0]] or walls[goal[1], goal[0]]:
            continue
        guards = []
        for _ in range({"walk": 0, "turner": 1, "patrol": 1, "pair": 2}[level]):
            g = _guard(rng, walls, turner=level == "turner")
            if g:
                guards.append(g)
        if len(guards) != {"walk": 0, "turner": 1, "patrol": 1, "pair": 2}[level]:
            continue
        views = [{p: view(walls, *p) for p in set(g)} for g in guards]
        seen = np.zeros((LIMIT + 1, ROWS, COLS), bool)
        for g, v in zip(guards, views):
            for t in range(LIMIT + 1):
                seen[t] |= v[g[t]]
        if seen[:2, start[1], start[0]].any():
            continue
        best = _fewest(walls, seen, start, goal)
        if best is None:
            continue
        return Room(name, walls, start, goal, tuple(guards), seen, best)


def _guard(rng, walls, turner):
    c, r = rng.randint(4, COLS - 4), rng.randrange(ROWS)
    if walls[r, c]:
        return None
    if turner:
        first, hold = 90 * rng.randrange(4), rng.randint(5, 9)
        x, z = centre((c, r))
        turn = []
        for q in range(4):
            turn += [(x, z, (first + 90 * q) % 360)] * hold + [(x, z, (first + 90 * q + 45) % 360)]
        poses = turn
    else:
        along = rng.choice(((1, 0), (0, 1)))
        end = (c, r)
        for _ in range(rng.randint(3, 8)):
            n = (end[0] + along[0], end[1] + along[1])
            if not (0 <= n[0] < COLS and 0 <= n[1] < ROWS) or walls[n[1], n[0]]:
                break
            end = n
        if dist2d(end, (c, r)) < 3:
            return None
        poses = _patrol(centre((c, r)), centre(end))
    shift = rng.randrange(len(poses))
    return tuple(poses[(shift + t) % len(poses)] for t in range(LIMIT + 1))


class StandIn:
    name = "stand-in"
    evidence = "SYNTHETIC"
    frames_per_decision = 6
    game_fps = 30.0

    def __init__(self, names):
        self._names = list(names)
        self.speed = 1.0
        self.room = None

    def stages(self):
        return list(self._names)

    def set_speed(self, factor):
        self.speed = float(factor)

    def close(self):
        self.room = None

    def reset(self, stage):
        self.room = room(stage)
        self.cell, self.t, self.over = self.room.start, 0, False
        return self._observe()

    def _free(self, cell):
        c, r = cell
        return 0 <= c < COLS and 0 <= r < ROWS and not self.room.walls[r, c]

    def _observe(self):
        x, z = centre(self.cell)
        enemies = []
        for i, g in enumerate(self.room.guards):
            gx, gz, deg = g[self.t]
            enemies.append(
                Enemy(id=i + 1, x=round(gx), y=0, z=round(gz), yaw=deg_to_yaw(deg), vision_len=RANGE,
                      dist=dist2d((x, z), (gx, gz)), bearing=bearing_deg((x, z), (gx, gz)))
            )  # fmt: skip
        clearance = {}
        for a in ACTIONS[1:]:
            n, cell = 0, self.cell
            while n < 6:
                cell = (cell[0] + MOVES[a][0], cell[1] + MOVES[a][1])
                if not self._free(cell):
                    break
                n += 1
            clearance[a] = n * CELL
        frame = self.t * self.frames_per_decision
        world = WorldState(
            t=frame / self.game_fps, stage=self.room.name, player_xyz=(x, 0, z), alert=0, enemies=tuple(enemies)
        )
        return Observation(world, centre(self.room.goal), clearance, frame)

    def step(self, action):
        if self.room is None or self.over:
            raise RuntimeError("reset the stage first")
        before = dist2d(centre(self.cell), centre(self.room.goal))
        events = {"decision": 1}
        to = (self.cell[0] + MOVES[action][0], self.cell[1] + MOVES[action][1])
        if self._free(to):
            self.cell = to
        else:
            events["blocked"] = 1
        self.t += 1
        events["nearer_1000"] = (before - dist2d(centre(self.cell), centre(self.room.goal))) / 1000
        outcome = None
        if self.room.seen[self.t, self.cell[1], self.cell[0]]:
            outcome, events["spotted"] = "spotted", 1
        elif self.cell == self.room.goal:
            outcome, events["goal"] = "clear", 1
        elif self.t >= LIMIT:
            outcome, events["timeout"] = "timeout", 1
        self.over = outcome is not None
        return Step(self._observe(), events, outcome, self.frames_per_decision)


def draw(name, t=0):
    """The room as text: S start, G goal, # wall, g guard, . seen by a guard now."""
    r = room(name)
    grid = [["#" if r.walls[y, x] else "." if r.seen[t, y, x] else " " for x in range(COLS)] for y in range(ROWS)]
    for g in r.guards:
        grid[int(g[t][1] // CELL)][int(g[t][0] // CELL)] = "g"
    grid[r.start[1]][r.start[0]], grid[r.goal[1]][r.goal[0]] = "S", "G"
    return "\n".join("|" + "".join(row) + "|" for row in grid)
