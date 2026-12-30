"""Tag team: fair turns, the player can always grab the pad, and nothing but the player's switch gives the AI a turn."""

import random

import pytest

pytest.importorskip("pyboy")

import retro_ai as ra  # noqa: E402
import retro_machine as rm  # noqa: E402
import retro_play as rp  # noqa: E402
import retro_tag as rt  # noqa: E402
import tiny_rom  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402

IDLE, RIGHT = GamepadFrame(), GamepadFrame(buttons=frozenset({"DPAD_RIGHT"}))


class Walker:
    playing = True

    @classmethod
    def look(cls, memory):
        return cls.playing

    def step(self, memory, now):
        return ra.press("DPAD_RIGHT", frames=30), "walk"


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setitem(ra.BRAINS, "walker", Walker)
    monkeypatch.setattr(Walker, "playing", True)
    machine = rm.Machine(tiny_rom.build()[0], tiny_rom.game() | {"ai": "walker"})
    machine.keep_past = False
    for _ in range(200):
        machine.advance(IDLE)
    machine.front, log = True, IntentLog(tmp_path / "events.jsonl")
    pilot = ra.RetroPilot(machine, log, lambda: machine.front, clock=lambda: machine.frames / rm.FPS, seed=3)
    tag = rt.TagTeam(machine, pilot, seed=5)
    desk = rp.Desk(machine, rp.Menu(machine, pilot, tag), pilot, tmp_path / "walk.state")
    yield desk
    pilot.close()
    machine.close()


def switch_on(desk):
    desk.menu.toggle(next(i for i, r in enumerate(desk.menu.rows()) if r[0] == "tag"))
    assert desk.tag.on and desk.tag.turn == "player" and not desk.pilot.playing


def run(desk, seconds, pad=IDLE):
    for _ in range(int(seconds * rm.FPS)):
        desk.frame(pad)


def until(desk, turn, pad=IDLE):
    frames = 0
    while desk.tag.turn != turn:
        desk.frame(pad)
        frames += 1
        assert desk.tag.on and frames < 40 * rm.FPS
    return frames / rm.FPS


def test_turns_take_20_to_30_seconds_and_alternate(table):
    switch_on(table)
    lengths = [until(table, who) for who in ("ai", "player", "ai", "player")]
    assert all(19.9 <= length <= 30.1 for length in lengths) and len(set(lengths)) > 1
    assert table.tag.swaps == 4 and not table.pilot.playing


def test_a_countdown_and_a_signal_come_before_and_at_the_swap(table):
    switch_on(table)
    table.tag.cues.clear()
    until(table, "ai")
    assert table.tag.cues == ["count", "count", "count", "ai"]


def test_the_ai_waits_until_the_player_lets_go(table):
    switch_on(table)
    until(table, "ai", RIGHT)
    run(table, 3, RIGHT)
    assert not table.pilot.playing and table.tag.banner().startswith("Let go")
    table.frame(IDLE)
    assert table.pilot.playing


def test_any_playing_button_grabs_the_pad_and_starts_a_full_turn(table):
    switch_on(table)
    until(table, "ai")
    run(table, 2)
    assert table.pilot.playing
    table.frame(RIGHT)
    assert not table.pilot.playing and table.tag.on and table.tag.turn == "player"
    assert table.tag.left > rt.SHORTEST - 1
    assert table.pilot.gov.counters()["interventions"] == {"You took control: your input.": 1}


@pytest.mark.parametrize("end", ["stop", "ai", "hide", "focus", "switch"])
def test_these_end_the_tag_team_and_it_never_comes_back_by_itself(table, end):
    switch_on(table)
    until(table, "ai")
    run(table, 1)
    if end == "hide":
        table.hide()
    elif end == "focus":
        table.machine.front = False
        table.frame(IDLE)
        table.machine.front = True
    elif end == "switch":
        table.menu.toggle(next(i for i, r in enumerate(table.menu.rows()) if r[0] == "tag"))
    else:
        table.ask(end)
    assert not table.tag.on and not table.pilot.playing and table.tag.banner() is None
    run(table, 35)
    assert not table.pilot.playing


def test_losing_focus_in_the_players_turn_also_ends_it(table):
    switch_on(table)
    table.machine.front = False
    table.frame(IDLE)
    assert not table.tag.on


def test_the_clock_stands_still_in_menus_and_the_ai_gets_its_turn_back_after(table, monkeypatch):
    switch_on(table)
    until(table, "ai")
    run(table, 5)
    left = table.tag.left
    monkeypatch.setattr(Walker, "playing", False)
    run(table, 40)
    assert table.tag.left == left and not table.pilot.playing and table.tag.turn == "ai"
    monkeypatch.setattr(Walker, "playing", True)
    run(table, 1)
    assert table.pilot.playing


def test_an_ai_that_gives_up_ends_the_tag_team_with_its_reason(table):
    switch_on(table)
    until(table, "ai")
    run(table, 1)
    table.pilot.brain.stuck, table.pilot.brain.step = "No way out.", lambda memory, now: None
    run(table, 1)
    assert not table.tag.on and table.menu.message.startswith("No way out.")


def test_a_level_passed_together_is_clean_and_belongs_to_both(table):
    switch_on(table)
    run(table, 0.3, RIGHT)
    table.tag.left = 0.01
    until(table, "ai")
    while not table.machine.results:
        table.frame(IDLE)
    result = table.machine.results[0]
    assert (result.outcome, result.by, result.clean) == ("passed", "both", True)


def test_points_go_to_whoever_held_the_pad_and_not_twice(table):
    tag, score = table.tag, [0]
    tag.points_at, tag.machine = 1, type("M", (), {"memory": type("R", (), {"__getitem__": lambda s, i: score[0]})()})
    tag.on = tag.playable = True
    for driver, now in (("player", 3), ("ai", 5), ("ai", 2), ("player", 4), ("player", 6)):
        score[0] = now
        tag.count(driver)
    assert tag.points == {"player": 4, "ai": 2}


def test_a_beep_is_added_to_the_sound_without_making_it_longer():
    rng = random.Random(1)
    sound = bytes(rng.randrange(256) for _ in range(1600))
    mixed = rp.mix(sound, rp.tone(48000, 660, 0.07))
    assert len(mixed) == len(sound) and mixed != sound
    assert rp.mix(sound, b"") == sound


def test_a_game_without_an_ai_player_has_no_tag_team(table, monkeypatch):
    table.pilot.kind = None
    assert not [r for r in table.menu.rows() if r[0] in ("ai", "tag")]
    with pytest.raises(ValueError, match="no AI player"):
        table.tag.start()
