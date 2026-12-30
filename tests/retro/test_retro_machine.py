"""Cheats, twists, rewind, save states and honest results, in a real emulator running a SYNTHETIC cartridge."""

import numpy as np
import pytest

pytest.importorskip("pyboy")

import retro_machine as rm  # noqa: E402
import tiny_rom  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402

RIGHT, LEFT, IDLE = (GamepadFrame(buttons=frozenset(b)) for b in (["DPAD_RIGHT"], ["DPAD_LEFT"], []))
ROM, LABELS = tiny_rom.build()


@pytest.fixture
def machine():
    m = rm.Machine(ROM, tiny_rom.game(), seed=1)
    run(m, IDLE, 200)  # past the emulator's own start screen
    m.helped.clear()
    yield m
    m.close()


def run(m, pad, frames, **how):
    for _ in range(frames):
        m.advance(pad, **how)


def until_result(m, pad, limit=400, **how):
    count = len(m.results)
    for _ in range(limit):
        m.advance(pad, **how)
        if len(m.results) > count:
            return m.results[-1]
    raise AssertionError("nothing happened")


def test_walking_passes_a_level_and_it_is_clean(machine):
    result = until_result(machine, RIGHT)
    assert (result.outcome, result.by, result.clean, result.helped) == ("passed", "player", True, ())
    assert "clean" in result.line() and result.seconds == pytest.approx(1, abs=5)


def test_a_failed_try_is_recorded_too(machine):
    assert until_result(machine, LEFT).outcome == "failed"


def test_a_held_value_can_be_switched_on_and_off_while_playing(machine):
    machine.set_cheat("lives", True)
    run(machine, LEFT, 60)
    assert not machine.results
    machine.set_cheat("lives", False)
    assert until_result(machine, LEFT).helped == ("Endless lives",)
    assert until_result(machine, LEFT).clean  # the next try starts clean again


def test_a_game_genie_code_changes_the_cartridge_and_switching_it_off_puts_the_byte_back(machine):
    address = LABELS[tiny_rom.STEP_OPERAND]
    machine.set_cheat("stride", True)
    assert machine.memory[0, address] == 10
    before = machine.memory[tiny_rom.STEPS]
    run(machine, RIGHT, 3)
    assert machine.memory[tiny_rom.STEPS] - before == 30
    machine.set_cheat("stride", False)
    assert machine.memory[0, address] == 1
    before = machine.memory[tiny_rom.STEPS]
    run(machine, RIGHT, 3)
    assert machine.memory[tiny_rom.STEPS] - before == 3


def test_a_pass_with_a_cheat_is_never_clean_even_if_it_was_switched_off_before_the_end(machine):
    machine.set_cheat("stride", True)
    run(machine, RIGHT, 2)
    machine.set_cheat("stride", False)
    result = until_result(machine, RIGHT)
    assert result.outcome == "passed" and not result.clean and result.helped == ("Long stride",)


def test_a_cheat_left_on_marks_the_next_level_too(machine):
    machine.set_cheat("stride", True)
    until_result(machine, RIGHT)
    assert not until_result(machine, RIGHT).clean


@pytest.mark.parametrize("twist", ["mirror", "flip", "swap", "slow", "turbo", "chaos"])
def test_twists_that_change_play_are_marked(machine, twist):
    machine.set_twist(twist, True)
    result = until_result(machine, LEFT if twist == "swap" else RIGHT, 1200)
    assert result.outcome == "passed" and rm.TWISTS[twist] in result.helped


def test_a_colour_alone_leaves_the_try_clean(machine):
    machine.set_twist("copper", True)
    assert until_result(machine, RIGHT).clean


def test_speeds_change_how_much_game_runs_in_one_display_frame(machine):
    def frames(**how):
        start = machine.frames
        run(machine, IDLE, 20, **how)
        return machine.frames - start

    assert frames() == 20
    machine.set_twist("turbo", True)
    assert frames() == 40
    machine.set_twist("slow", True)
    assert "turbo" not in machine.twists and frames() == 10
    assert frames(fast=True) == 80


def test_picture_twists_turn_the_picture_and_only_the_picture(machine):
    machine.memory[0xFF47] = 0xE4
    for i in range(16):
        machine.memory[0x8010 + i] = 0xFF
    machine.memory[0x9800] = 1  # one dark tile in the top left corner
    run(machine, IDLE, 2)
    plain = machine.picture()
    assert plain.shape == (144, 160, 3) and plain[0, 0].sum() < plain[143, 159].sum()
    machine.set_twist("mirror", True)
    assert np.array_equal(machine.picture(), plain[:, ::-1])
    machine.set_twist("flip", True)
    assert np.array_equal(machine.picture(), plain[::-1, ::-1])


def test_rewind_goes_back_and_marks_the_try(machine):
    run(machine, RIGHT, 40)
    far = machine.memory[tiny_rom.STEPS]
    run(machine, IDLE, 10, rewind=True)
    assert machine.memory[tiny_rom.STEPS] < far
    result = until_result(machine, RIGHT)
    assert not result.clean and result.helped == ("rewind",)


def test_a_save_state_comes_back_and_remembers_the_help_it_was_made_with(machine):
    machine.set_cheat("stride", True)
    run(machine, RIGHT, 2)
    machine.set_cheat("stride", False)
    saved, steps = machine.save_state(), machine.memory[tiny_rom.STEPS]
    until_result(machine, RIGHT)
    assert machine.helped == set()
    machine.load_state(saved)
    assert machine.memory[tiny_rom.STEPS] == steps
    assert until_result(machine, RIGHT).helped == ("Long stride", "save state")


def test_a_save_state_of_another_game_is_refused(machine):
    other = bytearray(ROM)
    other[0x7000] = 1
    m = rm.Machine(bytes(other))
    try:
        with pytest.raises(ValueError, match="another game"):
            m.load_state(machine.save_state())
    finally:
        m.close()


def test_the_players_own_codes_are_read_line_by_line():
    code = tiny_rom.genie(0x1234, 5, 6)
    cheats, bad = rm.own_codes(
        f"Extra = 010500C1, {code}\n# a note\n\nnonsense = ZZZ\nroms = 010500C1 # fine\n010500FF"
    )
    assert [c.label for c in cheats] == ["Extra", "roms"]
    assert cheats[0].hold == {0xC100: 5} and cheats[0].patches == (rm.RomPatch(0x1234, 5, 6),)
    assert len(bad) == 2 and bad[0].startswith("line 4")


def test_game_genie_decoding_follows_the_published_format():
    # AB new byte, FCDE address xor F000, GI old byte xor BA rotated left twice (Pan Docs)
    assert rm.game_genie("00A-17B-C49") == rm.RomPatch(0x4A17, 0x00, 0xC8)
    assert rm.game_genie("3EA-B5E") == rm.RomPatch(0x1AB5, 0x3E, None)
    for bad in ("", "00A-17", "00A-17B-C4", "00A-170-C49"):  # the last one points above the cartridge
        with pytest.raises(ValueError):
            rm.game_genie(bad)


def test_impossible_directions_cancel_and_the_stick_works_as_a_d_pad():
    both = GamepadFrame(buttons=frozenset({"DPAD_LEFT", "DPAD_RIGHT", "SOUTH"}))
    assert rm.game_keys(both) == {"a"}
    assert rm.game_keys(GamepadFrame(lx=-0.9, ly=0.9)) == {"left", "up"}
    assert rm.game_keys(GamepadFrame(lx=0.2)) == set()


def test_level_numbers_that_rise_count_as_passes_and_a_new_game_does_not():
    watch = rm.LevelWatch({"watch": "0x0", "rises": True, "levels": 3})
    seen = []
    for value in (255, 0, 1, 2, 0, 3, 3, 4):
        seen.append(watch.look([value]))
    assert seen == [None, ("new", 1), ("passed", 1), ("passed", 2), ("new", 1), ("new", 4), None, ("new", 5)]
