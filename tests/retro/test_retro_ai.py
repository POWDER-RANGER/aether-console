"""The retro AI player: its Governor path in a SYNTHETIC cartridge, and the magic floor brain on made-up floors."""

import random

import pytest
import retro_ai as ra

from aether.control.intent import GamepadFrame
from aether.control.intent_log import IntentLog


class Floor:
    """SYNTHETIC magic floor with the published rules, laid out in memory the way the brain reads it."""

    def __init__(self, seed):
        rng = random.Random(seed)
        while True:
            self.w, self.h = rng.choice([(2, 8), (4, 4), (6, 4), (6, 6), (8, 6)])
            shades = [i % 4 for i in range(self.w * self.h)]
            rng.shuffle(shades)
            self.cells = [0xFF] * 64
            for i, shade in enumerate(shades):
                self.cells[i // self.w * 8 + i % self.w] = shade
            self.x, self.y = self.w // 2, self.h - 1
            self.mark_dead_ends()
            safe = [x for x in range(self.w) if not self.cells[x] & 4]
            self.most = sum(len(self.tracks(x, y)) for y in range(self.h) for x in range(self.w))
            if len(safe) > 1 and self.most >= self.w * self.h and not self.cells[self.y * 8 + self.x] & 4:
                break
        # as in the game: the middle, or its left neighbour, even when that one is a dead end too
        self.exit = self.w // 2 if not self.cells[self.w // 2] & 4 else self.w // 2 - 1
        self.sealed = self.h != 8 and bool(self.cells[self.exit] & 4)
        self.score, self.moves, self.out = 0, 0, False

    def options(self, x, y):
        for move in range(8):
            dx, dy = ra.LibbetBrain.STEPS[move % 4]
            reach = 2 if move > 3 else 1
            tx, ty = x + dx * reach, y + dy * reach
            if 0 <= tx < self.w and 0 <= ty < self.h:
                rise = (self.cells[ty * 8 + tx] - self.cells[y * 8 + x]) & 3
                if rise < 2:
                    yield move, tx, ty, rise

    def reach(self, forward):
        found, queue = {(self.x, self.y)}, [(self.x, self.y)]
        while queue:
            at = queue.pop()
            for y in range(self.h):
                for x in range(self.w):
                    a, b = (at, (x, y)) if forward else ((x, y), at)
                    if (x, y) not in found and any((tx, ty) == b for _, tx, ty, _ in self.options(*a)):
                        found.add((x, y))
                        queue.append((x, y))
        return found

    def mark_dead_ends(self):
        alive = self.reach(True) & self.reach(False)
        for y in range(self.h):
            for x in range(self.w):
                if (x, y) not in alive:
                    self.cells[y * 8 + x] |= 4

    def tracks(self, x, y):
        if self.cells[y * 8 + x] & 4:
            return set()
        return {move % 4 for move, _, _, rise in self.options(x, y) if rise == 1}

    @property
    def open(self):
        return self.score * 10 // self.most >= 9

    def memory(self):
        return [*self.cells, self.w, self.h, self.x, self.y, self.most, self.score, self.exit, int(self.open)]

    def play(self, move):
        self.moves += 1
        if move == 2 and self.y == 0 and self.open and (self.h == 8 or self.x == self.exit):
            self.out = True
            return
        for option, tx, ty, rise in self.options(self.x, self.y):
            if option == move:
                here = self.y * 8 + self.x
                if rise == 1 and not self.cells[here] & (0x10 << move % 4):
                    self.cells[here] |= 0x10 << move % 4
                    self.score += 1
                self.x, self.y = tx, ty
                if self.cells[ty * 8 + tx] & 4:  # a trap door: back to the entrance, or out when it was the last track
                    self.out = rise == 1 and self.score == self.most
                    self.x, self.y = self.w // 2, self.h - 1
                return
        raise AssertionError(f"move {move} is against the rules")


SEALED = (735, 1099, 1477, 1556, 2212, 2578)  # about one floor in 400 hides the door behind a dead end
NO_WAY_OUT = 1001  # behind a dead end, and no track leads onto any dead end


@pytest.mark.parametrize("seed", [*range(40), *SEALED])
def test_the_brain_finishes_every_floor_by_the_rules(seed):
    floor = Floor(seed)
    assert floor.sealed == (seed in SEALED)
    while not floor.out:
        m = floor.memory()
        move = ra.LibbetBrain.choose(m[:64], m[64], m[65], m[66], m[67], m[70], bool(m[71]))
        assert move is not None, "stuck"
        floor.play(move)
        assert floor.moves < 400
    assert floor.score * 10 // floor.most >= 9


def test_the_brain_waits_for_the_move_to_finish_and_tries_again_if_nothing_happened():
    floor, brain = Floor(1), ra.LibbetBrain()

    class Memory:
        def __getitem__(self, where):
            assert where == slice(brain.MAP, brain.MAP + brain.SIZE)
            return floor.memory()

    assert brain.step(Memory(), 0.0) is None  # it has only just looked
    frames, note = brain.step(Memory(), 1.0)
    assert frames[0].buttons and frames[-1] == GamepadFrame.neutral() and note.startswith("floor 0/")
    assert brain.step(Memory(), 1.1) is None
    assert brain.step(Memory(), 1.5) is not None


def test_a_floor_nobody_can_finish_is_given_back_with_the_reason():
    floor, brain, now = Floor(NO_WAY_OUT), ra.LibbetBrain(), 0.0
    memory = type("Memory", (), {"__getitem__": lambda self, where: floor.memory()})()
    while not brain.stuck:
        now += 1.0
        assert now < 1000 and not floor.out
        answer = brain.step(memory, now)
        if answer:
            m = floor.memory()
            floor.play(ra.LibbetBrain.choose(m[:64], m[64], m[65], m[66], m[67], m[70], bool(m[71])))
    assert floor.score == floor.most and "no way out" in brain.stuck


def test_a_floor_that_is_still_being_built_is_not_called_stuck():
    brain, blank = ra.LibbetBrain(), [0xFF] * 64 + [4, 4, 2, 3, 20, 0, 1, 0]
    memory = type("Memory", (), {"__getitem__": lambda self, where: blank})()
    assert [brain.step(memory, now) for now in (0.0, 1.0, 2.0)] == [None] * 3 and not brain.stuck


class Walker:
    """Holds right, the way the synthetic cartridge wants it."""

    def step(self, memory, now):
        return ra.press("DPAD_RIGHT", frames=30), "walk"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    pytest.importorskip("pyboy")
    import retro_machine as rm
    import tiny_rom

    monkeypatch.setitem(ra.BRAINS, "walker", Walker)
    game = tiny_rom.game() | {"ai": "walker"}
    machine = rm.Machine(tiny_rom.build()[0], game)
    for _ in range(200):
        machine.advance(GamepadFrame())
    machine.focus = True
    log = IntentLog(tmp_path / "events.jsonl")
    pilot = ra.RetroPilot(machine, log, lambda: machine.focus, clock=lambda: machine.frames / rm.FPS, seed=3)
    yield machine, pilot
    pilot.close()
    machine.close()


def play(machine, pilot, frames):
    pressed = 0
    for _ in range(frames):
        frame = pilot.tick()
        pressed += bool(frame.buttons)
        machine.advance(frame, "ai")
    return pressed


def test_nothing_is_pressed_without_a_grant(desk):
    assert play(*desk, 60) == 0


def test_the_ai_passes_a_level_through_the_governor_and_it_counts_as_clean(desk):
    machine, pilot = desk
    pilot.start()
    play(machine, pilot, 300)
    first = machine.results[0]
    assert (first.outcome, first.by, first.clean) == ("passed", "ai", True)
    assert pilot.gov.counters()["emitted"] > 0
    machine.set_cheat("stride", True)
    play(machine, pilot, 120)
    assert not machine.results[-1].clean


def test_stop_drops_what_was_queued_and_a_new_grant_starts_again(desk):
    machine, pilot = desk
    pilot.start()
    assert play(machine, pilot, 60) > 0
    pilot.stop("STOP")
    assert not pilot.playing and play(machine, pilot, 60) == 0
    assert pilot.gov.counters()["interventions"] == {"STOP": 1}
    pilot.start()
    assert play(machine, pilot, 60) > 0


def test_losing_the_window_ends_the_grant_and_coming_back_does_not_restart_it(desk):
    machine, pilot = desk
    pilot.start()
    play(machine, pilot, 60)
    machine.focus = False
    play(machine, pilot, 5)
    assert not pilot.playing
    machine.focus = True
    assert play(machine, pilot, 60) == 0


def test_a_brain_with_nothing_left_to_try_gives_the_game_back(desk):
    machine, pilot = desk
    pilot.start()
    play(machine, pilot, 10)
    pilot.brain.stuck, pilot.brain.step = "No way out.", lambda memory, now: None
    assert play(machine, pilot, 30) == 0
    assert not pilot.playing and pilot.why == "No way out."
    pilot.start()
    assert pilot.playing and not pilot.why


def test_a_game_without_a_brain_says_so(desk):
    machine, pilot = desk
    pilot.kind = None
    assert not pilot.available
    with pytest.raises(ValueError, match="no AI player"):
        pilot.start()
