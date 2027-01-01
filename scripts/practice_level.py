"""A level the AI player can really pass or fail, with no game installed: a maze in ViZDoom, from random starts.

    python -m pip install "vizdoom>=1.3.3"        (optional; the console never loads it)
    python scripts/practice_level.py [--levels 20] [--think 1.0] [--slips 0.0] [--brain guide|model]

It is the console's own AI player, Governor and motor model. Only the ends differ: the picture comes from ViZDoom and
the pad's sticks drive it (left stick: walk and turn). A pass is ViZDoom saying the armor at the far end was reached.

--brain guide  a stand-in for the vision model that always knows the way at the moment of the picture. It answers after
               --think seconds of game time, and on --slips of its answers it picks at random. What it fails at is
               therefore the fault of everything around the model, not of the model.
--brain model  the console's own llama-server and Gemma, timed on this PC. Nothing tells it the way.

The game runs on its own clock, so a guide run is much faster than real time and the same seeds give the same result.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import tempfile
import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from ai_player import AIPlayer, base
from PIL import Image
from run_report import interval

from aether.control.adapters import OutputAdapter
from aether.control.governor import Governor
from aether.control.motor import MotorModel
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch

TIC = 1 / 35  # ViZDoom's clock
TICKS = 4  # Governor ticks per tic: about the console's 120 Hz
WALK, TURN = 25, 90 * TIC  # map units of push, and degrees, per tic at full stick
CELL, REACH = 16, 20  # grid spacing and how near a wall the player's middle can get, in map units
GOAL = (
    "Find the green armor in this maze. left and right turn you on the spot, left_long and right_long turn you a "
    "quarter turn, forward walks."
)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Later:
    """Runs a job now but hands over its result after the thinking time, in game time."""

    def __init__(self, clock, think):
        self.clock, self.think, self.jobs = clock, think, []

    def __call__(self, work, *args):
        self.jobs.append((self.clock() + self.think, work, args))

    def due(self):
        ready = [job for job in self.jobs if job[0] <= self.clock()]
        self.jobs = [job for job in self.jobs if job[0] > self.clock()]
        for _, work, args in ready:
            work(*args)


class Quiet:
    def append(self, *args, **fields):
        pass


class Pad(OutputAdapter):
    name = "practice"

    def __init__(self):
        self.lx = self.ly = 0.0

    def apply(self, frame):
        self.lx, self.ly = frame.lx, frame.ly


class Way:
    """How far every spot in the maze is from the goal, on foot."""

    def __init__(self, walls, goal):
        walls = np.asarray(walls, float)
        self.low = walls.reshape(-1, 2).min(0)
        size = ((walls.reshape(-1, 2).max(0) - self.low) // CELL).astype(int) + 1
        spots = self.low + np.stack(np.meshgrid(*map(np.arange, size), indexing="ij"), -1) * CELL
        a, along = walls[:, :2], walls[:, 2:] - walls[:, :2]
        part = ((spots[..., None, :] - a) * along).sum(-1) / np.maximum((along**2).sum(-1), 1e-9)
        near = a + np.clip(part, 0, 1)[..., None] * along
        self.open = np.linalg.norm(spots[..., None, :] - near, axis=-1).min(-1) >= REACH
        self.steps = np.full(size, np.inf)
        start = self.cell(goal)
        self.steps[start] = 0
        queue = deque([start])
        while queue:
            x, y = queue.popleft()
            for spot in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if self.inside(spot) and self.open[spot] and self.steps[spot] == np.inf:
                    self.steps[spot] = self.steps[x, y] + 1
                    queue.append(spot)

    def cell(self, at):
        return tuple(int(n) for n in np.round((np.asarray(at) - self.low) / CELL))

    def inside(self, spot):
        return all(0 <= n < size for n, size in zip(spot, self.steps.shape))

    def left(self, at):
        """Steps still to walk from here, taking the best cell close by when this one hugs a wall."""
        return self.steps[self.nearest(at)]

    def nearest(self, at):
        x, y = self.cell(at)
        around = [(x + i, y + j) for i in range(-2, 3) for j in range(-2, 3) if self.inside((x + i, y + j))]
        known = [spot for spot in around if self.steps[spot] < np.inf]
        return min(known, key=lambda spot: (math.dist(spot, (x, y)), self.steps[spot])) if known else (x, y)

    def clear(self, a, b):
        count = 2 * max(abs(a[0] - b[0]), abs(a[1] - b[1])) + 1
        return all(self.open[tuple(np.round(p).astype(int))] for p in np.linspace(a, b, count))

    def ahead(self, at):
        """The furthest spot on the way that can be walked to in a straight line."""
        here = spot = self.nearest(at)
        best = here
        while self.steps[spot] > 0 and self.steps[spot] < np.inf:
            x, y = spot
            spot = min(
                (s for s in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if self.inside(s)),
                key=lambda s: self.steps[s],
            )
            if self.clear(here, spot):
                best = spot
        return self.low + np.asarray(best) * CELL


class Guide:
    """Stands in for the vision model: right about the picture it was shown, however old that is by the time it speaks."""

    def __init__(self, maze, slips, rng):
        self.maze, self.slips, self.rng, self.last = maze, slips, rng, None

    def decide(self, pictures, prompt, moves):
        x, y, facing = pictures[-1].info["at"]
        left = self.maze.way.left((x, y))
        progress = "unknown" if self.last is None else "closer" if left < self.last else "same"
        self.last = left
        to = self.maze.way.ahead((x, y))
        turn = (math.degrees(math.atan2(to[1] - y, to[0] - x)) - facing + 180) % 360 - 180  # left is positive
        side = "left" if turn > 0 else "right"
        if abs(turn) > 60:
            move = side + "_long"
        elif abs(turn) > 20:  # a short turn is about 36 degrees, so less than half of that is near enough
            move = side
        else:
            move = "forward_long" if math.dist(to, (x, y)) > 150 else "forward"
        if self.rng.random() < self.slips:
            move = self.rng.choice(["forward", "left", "right", "forward_long", "back"])
        if move not in moves:  # the player holds back a move that has just failed
            move = next((m for m in moves if base(m) == base(move)), None) or self.rng.choice(["forward", side, "back"])
        return {"move": move, "progress": progress, "see": ""}


class Maze:
    """ViZDoom's "my way home": eighteen rooms, a random start, green armor in the last one."""

    def __init__(self, limit):
        import vizdoom as vzd

        self.vzd, self.game = vzd, vzd.DoomGame()
        self.game.load_config(vzd.scenarios_path + "/my_way_home.cfg")
        self.settings = tempfile.TemporaryDirectory(prefix="aether-practice-")  # its own: games start side by side
        self.game.set_doom_config_path(os.path.join(self.settings.name, "vizdoom.ini"))
        self.game.set_window_visible(False)
        self.game.set_screen_resolution(vzd.ScreenResolution.RES_320X240)
        self.game.set_screen_format(vzd.ScreenFormat.RGB24)
        self.game.set_available_buttons([vzd.Button.MOVE_FORWARD_BACKWARD_DELTA, vzd.Button.TURN_LEFT_RIGHT_DELTA])
        self.game.set_sectors_info_enabled(True)
        self.game.set_objects_info_enabled(True)
        self.game.set_episode_timeout(int(limit / TIC))
        self.game.set_living_reward(0)
        self.game.init()
        self.way = None

    def close(self):
        self.game.close()
        self.settings.cleanup()

    def new(self, seed):
        self.game.set_seed(seed)
        self.game.new_episode()
        state = self.game.get_state()
        if self.way is None:
            armor = next(o for o in state.objects if o.name == "GreenArmor")
            walls = [(w.x1, w.y1, w.x2, w.y2) for s in state.sectors for w in s.lines if w.is_blocking]
            self.way = Way(walls, (armor.position_x, armor.position_y))

    def at(self):
        read, names = self.game.get_game_variable, self.vzd.GameVariable
        return read(names.POSITION_X), read(names.POSITION_Y), read(names.ANGLE)

    def picture(self):
        image = Image.fromarray(self.game.get_state().screen_buffer)
        image.info["at"] = self.at()  # for the guide only; a model is sent the pixels
        return image

    def play(self, pushed, turned):
        self.game.make_action([WALK * pushed, TURN * turned])

    @property
    def over(self):
        return self.game.is_episode_finished()

    @property
    def passed(self):
        return self.over and self.game.get_total_reward() > 0.5  # +1 for the armor, nothing else


def attempt(maze, seed, think=1.0, slips=0.0, limit=180.0, decide=None, memory=None, say=False):
    """One level: {"passed", "seconds", "moves", "why", "left"}. decide: a real model, timed as it answers."""
    maze.new(seed)
    clock, pad = Clock(), Pad()
    clock.now = 1.0
    gov = Governor(GovernorConfig(), MotorModel(seed=seed), pad, Quiet(), KillSwitch(), lambda: True, clock=clock)
    later = Later(clock, think)
    waits, chosen = [], Counter()  # a real model's answer times in seconds, and what it picked
    if decide:

        def timed(pictures, prompt, moves):
            answer = answers.pop()
            if isinstance(answer, Exception):
                raise answer  # where the player expects a model to fail, so the level ends and the next one runs
            return answer

        answers = []

        def later_model(work, turn, picture, pictures, prompt, moves):
            began = time.monotonic()
            try:
                answers.append(decide(pictures, prompt, moves))
                chosen[str(answers[-1].get("move"))] += 1
                if say:
                    left = maze.way.left(maze.at()[:2])
                    told = "  ".join(str(answers[-1].get(part, "")) for part in ("move", "progress", "see"))
                    print(f"  {clock.now - 1:4.0f} s  steps left {left:3.0f}  {told}", flush=True)
            except Exception as error:
                answers.append(error)
            later.think = time.monotonic() - began
            waits.append(later.think)
            later(work, turn, picture, pictures, prompt, moves)

        ai = AIPlayer(gov, maze.picture, timed, GOAL, clock, later_model)
    else:
        ai = AIPlayer(gov, maze.picture, Guide(maze, slips, random.Random(seed)).decide, GOAL, clock, later)
    ai.memory = memory
    started = maze.way.left(maze.at()[:2])
    ai.start(seconds=limit)
    while ai.playing and not maze.over:
        later.due()
        pushed = turned = 0.0
        for _ in range(TICKS):
            ai.poll()
            gov.tick()
            pushed, turned = pushed + pad.ly / TICKS, turned + pad.lx / TICKS
            clock.now += TIC / TICKS
        maze.play(pushed, turned)
    why = "" if maze.passed else ai.error or "ran out of time"
    left = 0 if maze.passed else maze.way.left(maze.at()[:2])
    result = {"passed": maze.passed, "seconds": clock.now - 1.0, "moves": ai.moves_made, "why": why}
    ai.stop(took_back=False)
    return {**result, "left": float(left), "start": float(started), "waits": waits, "chosen": dict(chosen)}


def some(numbers, limit, options, tell=None):
    """tell(place, row) is called as each level ends."""
    maze, rows = Maze(limit), []
    try:
        for place, n in enumerate(numbers, 1):
            rows.append((n, attempt(maze, n, limit=limit, **options)))
            if tell:
                tell(place, rows[-1][1])
        return rows
    finally:
        maze.close()  # left open, it keeps this process from ending


def series(levels, seed=1, limit=180.0, **options):
    """The same starts for the same seed, whatever is being compared. Several games run side by side."""
    numbers = [seed * 1000 + n for n in range(levels)]
    share = max(1, min(levels, (os.cpu_count() or 2) - 1))
    with ProcessPoolExecutor(share) as pool:
        parts = pool.map(some, [numbers[n::share] for n in range(share)], [limit] * share, [options] * share)
        return [row for _, row in sorted((pair for part in parts for pair in part), key=lambda pair: pair[0])]


def summary(rows):
    passed = sum(row["passed"] for row in rows)
    low, high = interval(passed, len(rows))
    reasons = Counter(row["why"].split(":")[0] for row in rows if not row["passed"])
    times = sorted(row["seconds"] for row in rows if row["passed"])
    text = f"passed {passed} of {len(rows)} (95% interval {low:.0%}-{high:.0%})"
    if times:
        text += f", median {times[len(times) // 2]:.0f} s of game time"
    return text + "".join(f"; {why} {count}" for why, count in reasons.most_common())


def line(place, row):
    text = (
        f"level {place:>3}  {'PASSED' if row['passed'] else 'failed'}  {row['seconds']:4.0f} s  "
        f"moves {row['moves']:>3}  steps left {row['left']:.0f} of {row['start']:.0f}  {row['why']}"
    )
    if row["waits"]:
        picks = ", ".join(f"{move} {count}" for move, count in Counter(row["chosen"]).most_common())
        text += f"\n           answers {pace(row['waits'])}; chose {picks or 'nothing'}"
    return text


def pace(waits):
    waits = sorted(waits)
    return f"{len(waits)}, median {waits[len(waits) // 2]:.2f} s, slowest {waits[-1]:.2f} s"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--levels", type=int, default=20)
    parser.add_argument("--think", type=float, default=1.0, help="seconds the guide takes to answer")
    parser.add_argument("--slips", type=float, default=0.0, help="share of the guide's answers that are random")
    parser.add_argument("--limit", type=float, default=180.0, help="seconds of game time per level")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--brain", choices=("guide", "model"), default="guide")
    parser.add_argument("--say", action="store_true", help="model: print each answer, and the steps left as it looked")
    parser.add_argument("--pictures-first", action="store_true", help="model: send the pictures before the text")
    args = parser.parse_args()
    if args.brain == "guide":
        rows = series(args.levels, args.seed, args.limit, think=args.think, slips=args.slips)
        for place, row in enumerate(rows, 1):
            print(line(place, row))
    else:  # one at a time: the model has the graphics card to itself
        from llama_server import LlamaServer

        def tell(place, row):
            print(f"[{place}/{args.levels}] {line(place, row)}", flush=True)

        server = LlamaServer()
        server.pictures_first = args.pictures_first
        try:
            print("loading the model", flush=True)
            began = time.monotonic()
            server.start()  # now, so the first answer isn't timed with the load
            print(f"model ready in {time.monotonic() - began:.0f} s", flush=True)
            numbers = range(args.seed * 1000, args.seed * 1000 + args.levels)
            rows = [row for _, row in some(numbers, args.limit, {"decide": server.decide, "say": args.say}, tell)]
        finally:
            server.stop()
        print(f"all answers: {pace([wait for row in rows for wait in row['waits']] or [0.0])}")
    print(summary(rows))


if __name__ == "__main__":
    main()
