"""Practice levels, and how long a move is really held. SYNTHETIC unless ViZDoom is installed, then a real maze too."""

import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import practice_level as practice  # noqa: E402

from aether.control.governor import Governor  # noqa: E402
from aether.control.motor import MotorModel  # noqa: E402
from aether.control.policy import GovernorConfig  # noqa: E402
from aether.control.safety import KillSwitch  # noqa: E402

# Two rooms side by side, 400 x 200, with a doorway at the top of the wall between them.
WALLS = [(0, 0, 400, 0), (400, 0, 400, 200), (400, 200, 0, 200), (0, 200, 0, 0), (200, 0, 200, 110)]


class Rooms:
    """The practice maze's interface, with a few lines of physics in place of the game."""

    def __init__(self, start=(60.0, 60.0, 0.0), goal=(340, 60), limit=120.0):
        self.start, self.goal, self.limit = start, goal, limit
        self.way = practice.Way(WALLS, goal)

    def new(self, seed):
        self.x, self.y, self.facing = self.start
        self.time = 0.0

    def at(self):
        return self.x, self.y, self.facing % 360

    def picture(self):
        image = Image.new("RGB", (64, 48))
        ImageDraw.Draw(image).rectangle((self.x / 8, self.y / 8, self.x / 8 + 9, self.y / 8 + 9), fill="white")
        ImageDraw.Draw(image).line((0, 47, self.facing % 360 / 6, 40), fill="white", width=3)
        image.info["at"] = self.at()
        return image

    def play(self, pushed, turned):
        self.time += practice.TIC
        self.facing -= practice.TURN * turned
        x = self.x + 8 * pushed * math.cos(math.radians(self.facing))
        y = self.y + 8 * pushed * math.sin(math.radians(self.facing))
        cell = self.way.cell((x, y))
        if self.way.inside(cell) and self.way.open[cell]:
            self.x, self.y = x, y

    @property
    def passed(self):
        return math.dist((self.x, self.y), self.goal) < 30

    @property
    def over(self):
        return self.passed or self.time >= self.limit


def held(move, seed):
    """(seconds the pad really held the move, whether the next picture was taken before it let go)"""
    clock, box = practice.Clock(), {}
    clock.now = 1.0
    pad = SimpleNamespace(name="test", apply=lambda frame: box.update(frame=frame))
    gov = Governor(
        GovernorConfig(), MotorModel(seed=seed), pad, practice.Quiet(), KillSwitch(), lambda: True, clock=clock
    )
    looks, on = [], []
    player = ai_player.AIPlayer(
        gov,
        lambda: looks.append(clock.now) or Image.new("RGB", (64, 48)),
        lambda *_: {"move": move if len(looks) == 1 else "wait"},
        clock=clock,
        spawn=lambda work, *args: work(*args),
    )
    player.start()
    while clock.now < 5:
        player.poll()
        gov.tick()
        frame = box["frame"]
        if frame.buttons or max(abs(frame.lx), abs(frame.ly)) > 0.3:
            on.append(clock.now)
        clock.now += 1 / 120
    return on[-1] - on[0], looks[1] < on[-1]


@pytest.mark.parametrize("move", [name for name, (_, seconds) in ai_player.MOVES.items() if seconds])
def test_a_move_is_let_go_on_time_and_before_the_next_picture(move):
    for seed in range(5):
        seconds, early = held(move, seed)
        assert abs(seconds - ai_player.MOVES[move][1]) < 0.1  # it was 0.5 s over, until the Governor's watchdog
        assert not early


def test_the_way_goes_round_the_wall():
    way = practice.Way(WALLS, (340, 60))
    assert way.left((340, 60)) == 0
    assert way.left((60, 60)) > way.left((200, 160)) > way.left((340, 160)) > 0
    x, y = way.ahead((60, 60))
    assert y > 110 and x < 340  # toward the doorway, not through the wall


def test_the_ai_player_passes_two_rooms_even_with_a_slow_brain():
    row = practice.attempt(Rooms(), 1, think=1.0)
    assert row["passed"] and row["left"] == 0 and row["moves"] > 3 and row["why"] == ""


def test_a_brain_that_only_waits_never_passes():
    row = practice.attempt(Rooms(limit=20.0), 1, limit=20.0, decide=lambda *_: {"move": "wait"})
    assert not row["passed"] and row["left"] == row["start"] and row["why"] == "ran out of time"


def test_a_failed_answer_ends_the_level_and_not_the_run():
    def broken(*_):
        raise OSError("no server")

    row = practice.attempt(Rooms(limit=20.0), 1, limit=20.0, decide=broken)
    assert not row["passed"] and "no server" in row["why"] and len(row["waits"]) >= 1


def test_a_model_level_reports_its_answer_times_and_moves():
    row = practice.attempt(Rooms(limit=20.0), 1, limit=20.0, decide=lambda *_: {"move": "wait"})
    assert row["chosen"] == {"wait": len(row["waits"])}
    assert "median" in practice.line(1, row) and f"wait {len(row['waits'])}" in practice.line(1, row)


def test_a_brain_that_only_walks_is_made_to_turn_at_a_wall():
    """What Gemma did in a real maze: forward, forward_long, forward, forward_long, into the same wall until stuck."""

    def walker(pictures, prompt, moves):
        return {"move": next(move for move in ("forward", "forward_long", "right", "right_long") if move in moves)}

    row = practice.attempt(Rooms(start=(30.0, 100.0, 180.0), limit=60.0), 1, limit=60.0, decide=walker)
    assert row["chosen"].get("right") and not row["why"].startswith("stuck")


def test_say_prints_what_the_model_answered(capsys):
    answer = {"see": "a brick wall", "progress": "same", "move": "wait"}
    practice.attempt(Rooms(limit=20.0), 1, limit=20.0, decide=lambda *_: answer, say=True)
    assert "wait  same  a brick wall" in capsys.readouterr().out.splitlines()[0]


def test_summary_counts_passes_and_reasons():
    rows = [
        {"passed": True, "seconds": 30.0, "why": ""},
        {"passed": False, "seconds": 90.0, "why": "stuck: 8 moves in a row changed nothing"},
    ]
    assert practice.summary(rows).startswith("passed 1 of 2") and practice.summary(rows).endswith("stuck 1")


def test_a_real_maze():
    pytest.importorskip("vizdoom")
    rows = practice.series(6, think=0.5, limit=90.0)
    assert sum(row["passed"] for row in rows) >= 4
