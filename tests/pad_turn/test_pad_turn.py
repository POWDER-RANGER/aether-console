"""The console's side of the controller switch, and putting its DLL beside a game. No Windows needed."""

import importlib.util
import re
import struct
import sys
from pathlib import Path

import pytest

from aether.control.intent import BUTTONS, GamepadFrame
from aether.control.pad_turn import AI, MAGIC, READER, SIZE, PadTurn

ROOT = Path(__file__).parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load("pad_turn_kit")


class Writes(bytearray):
    """Shared memory that remembers the order it was written in."""

    def __init__(self):
        super().__init__(SIZE)
        self.log = []

    def __setitem__(self, at, data):
        self.log.append((at.start, bytes(data)))
        super().__setitem__(at, data)


@pytest.fixture
def turn():
    view = Writes()
    return PadTurn(view, lambda: 5000)


def fields(turn):
    magic, seq, ai, pid, beat, buttons, *sticks, lt, rt = struct.unpack("<IIiIII4hBB", turn.view[0:34])
    return magic, seq, ai, pid, beat, buttons, sticks, lt, rt


def test_it_starts_as_the_players_turn(turn):
    assert fields(turn) == (MAGIC, turn.seq, 0, 0, 5000, 0, [0, 0, 0, 0], 0, 0)


def test_the_ais_frame_is_written_whole_between_an_odd_and_an_even_number(turn):
    turn.view.log.clear()
    turn.ai(GamepadFrame(lx=1.0, ly=-1.0, rt=1.0, buttons=frozenset({"SOUTH", "GUIDE"})), 77)
    assert fields(turn)[2:] == (1, 77, 5000, 1 | 1 << BUTTONS.index("GUIDE"), [32767, -32767, 0, 0], 0, 255)
    (a, odd), (b, _), (c, even) = turn.view.log
    assert (a, b, c) == (4, 8, 4)
    assert odd[0] & 1 and not even[0] & 1


def test_a_block_left_half_written_by_a_crash_is_made_whole():
    view = Writes()
    view[4:8] = struct.pack("<I", 7)
    assert PadTurn(view, lambda: 0).seq % 2 == 0


def test_heard_means_this_game_read_the_ai_just_now(turn):
    def report(pid, when, given):
        turn.view[36:52] = READER.pack(pid, when, given, 1)
        return turn.heard(77)

    assert report(77, 4900, AI)
    assert not report(77, 4900, 0)
    assert not report(78, 4900, AI)
    assert not report(77, 4000, AI)


def test_without_shared_memory_nothing_breaks(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    turn = PadTurn()
    turn.ai(GamepadFrame(), 1)
    turn.player()
    assert not turn.heard(1)


def test_the_profile_table_and_the_dll_number_the_buttons_alike():
    """ai_pad.py chooses the AI's buttons by this order, so the two must not drift apart."""
    source = (ROOT / "game-packs/mgs1/pad-turn/src/pad_turn.c").read_text(encoding="utf-8")
    entries = re.search(r"NUMBERED\[\] = \{([^}]*)\}", source)[1].split(",")
    shifts = [re.fullmatch(r"1 << (\d+)", entry.strip()) for entry in entries]
    assert tuple(BUTTONS[int(bit[1])] if bit else None for bit in shifts) == load("ai_pad").AS_GAME_BUTTON


# -- the Governor's output, as the console uses it --------------------------------------------------------------------


@pytest.fixture
def output(turn):
    pytest.importorskip("tkinter")
    from aether.control.adapters import DryRunAdapter

    return load("controller_overlay").ObservedOutput(DryRunAdapter())


def test_the_game_gets_only_what_the_governor_sent_and_a_takeback_ends_it(turn, output):
    held = GamepadFrame(buttons=frozenset({"EAST"}))
    output.apply(held)
    assert fields(turn)[2] == 0  # not lent yet
    output.lend(turn, 77)
    output.apply(held)
    assert fields(turn)[2:4] == (1, 77) and fields(turn)[5] == 2
    output.unplug()
    assert fields(turn)[2:4] == (0, 0) and fields(turn)[5] == 0
    output.apply(held)  # a late tick reaches nothing
    assert fields(turn)[2] == 0


def test_a_pad_that_stays_plugged_in_after_a_takeback_is_not_the_games_any_more(turn, output):
    output.lend(turn, 77)
    output.apply(GamepadFrame(lx=1.0))
    output.give_back()
    output.apply(GamepadFrame())
    assert fields(turn)[2:4] == (0, 0)


def test_a_pad_that_fails_does_not_reach_the_game(turn, output):
    output.lend(turn, 77)
    output.adapter.apply = lambda frame: 1 / 0
    with pytest.raises(ZeroDivisionError):
        output.apply(GamepadFrame(buttons=frozenset({"EAST"})))
    assert fields(turn)[2] == 0


def test_a_takeback_ends_the_turn_even_when_the_pad_will_not_close(turn, output):
    output.lend(turn, 77)
    output.apply(GamepadFrame(lx=1.0))
    output.adapter.close = lambda: 1 / 0
    with pytest.raises(ZeroDivisionError):
        output.unplug()
    assert fields(turn)[2] == 0


# -- putting the DLL beside the game ----------------------------------------------------------------------------------


@pytest.fixture
def game(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    for name, data in {"mgsi.exe": b"game", "dinput.dll": b"the wrapper GOG ships", "dixi.ini": b"[general]"}.items():
        (folder / name).write_bytes(data)
    return folder


def files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_install_keeps_the_games_own_dll_and_undo_restores_every_file(game, capsys):
    before = files(game)
    kit.install(game, is_running=list)
    assert kit.ours(game / "dinput.dll")
    assert (game / "dinput_next.dll").read_bytes() == before["dinput.dll"]
    assert kit.status(game) == "INSTALLED"
    (backup,) = (game.parent / "backups").iterdir()
    assert files(backup) == {name: before[name] for name in ("dinput.dll", "dixi.ini")}
    kit.undo(game, is_running=list)
    assert files(game) == before
    assert "3/3" in capsys.readouterr().out


def test_installing_twice_does_not_lose_the_games_own_dll(game, monkeypatch, capsys):
    before = files(game)
    kit.install(game, is_running=list)
    monkeypatch.setattr(kit.time, "strftime", lambda _: "later")
    kit.install(game, is_running=list)
    assert (game / "dinput_next.dll").read_bytes() == before["dinput.dll"]
    assert "no other dinput.dll" not in capsys.readouterr().out


@pytest.mark.parametrize("act", [kit.install, kit.undo])
def test_an_open_game_is_left_alone(game, act):
    before = files(game)
    with pytest.raises(kit.Refused, match="Close it yourself"):
        act(game, is_running=lambda: [4242])
    assert files(game) == before


def test_a_failed_copy_puts_the_games_own_dll_back(game, monkeypatch):
    before = files(game)

    copy = kit.shutil.copyfile

    def broken(source, to, **options):
        if Path(to).parent != game:  # the backup still works
            return copy(source, to, **options)
        Path(to).write_bytes(b"half")
        raise OSError("disk full")

    monkeypatch.setattr(kit.shutil, "copyfile", broken)
    with pytest.raises(OSError, match="disk full"):
        kit.install(game, is_running=list)
    assert files(game) == before


def test_two_unknown_dlls_are_not_touched(game):
    (game / "dinput_next.dll").write_bytes(b"somebody else's")
    before = files(game)
    with pytest.raises(kit.Refused):
        kit.install(game, is_running=list)
    assert files(game) == before


def test_undo_never_deletes_a_dll_that_is_not_ours(game):
    before = files(game)
    with pytest.raises(kit.Refused):
        kit.undo(game, is_running=list)
    assert files(game) == before
