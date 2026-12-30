"""The live check on a stand-in game folder, window and DualSense: what it presses, says and leaves behind."""

import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import pad_turn_kit as kit  # noqa: E402

CONFIG = bytes(30) + struct.pack("<14I", 0, 1, 2, 3, 4, 5, 6, 7, 8, 54, 50, 48, 52, 9)


class Menu:
    """A still picture that moves when the game takes a button."""

    def __init__(self, takes, front=True):
        self.takes, self.in_front, self.row, self.presses = takes, front, 0, []

    def press(self, button):
        self.presses.append(button)
        self.row += button in self.takes
        return True

    def front(self):
        return self.in_front

    def picture(self):
        return Image.new("L", (320, 180), 40 * (self.row % 5))

    def run(self, wanted=None):
        return kit.try_menu(self.press, self, lambda _: None, wanted or {}, say=lambda _: None)


def test_the_first_button_that_confirms_ends_it_and_cancel_comes_back():
    menu = Menu({"DPAD_DOWN", "DPAD_UP", "WEST", "NORTH"})
    result = menu.run({"confirm": "WEST", "cancel": "NORTH"})
    assert result == {"heard": True, "moved": True, "confirm": "WEST", "cancel": "NORTH"}
    assert menu.presses == ["DPAD_DOWN", "DPAD_UP", "WEST", "NORTH"]


def test_a_game_that_ignores_every_button_is_told_apart():
    assert Menu(set()).run() == {"heard": True, "moved": False, "confirm": None, "cancel": None}


def test_nothing_is_pressed_while_the_game_is_not_in_front():
    menu = Menu({"WEST"}, front=False)
    assert menu.run()["confirm"] is None and menu.presses == []


def test_the_games_own_files_choose_what_is_tried_first():
    assert kit.candidates({"confirm": "EAST"})[:2] == ("EAST", "WEST")
    assert kit.candidates({}) == kit.CONFIRMS


class Turn:
    """Shared memory and the DLL behind it, seen from the console's side."""

    def __init__(self, menu):
        self.menu, self.held, self.lent = menu, frozenset(), False

    def ai(self, frame, pid):
        self.lent = True
        if frame.buttons and frame.buttons != self.held:
            self.menu.press(*frame.buttons)
        self.held = frame.buttons

    def player(self):
        self.lent, self.held = False, frozenset()

    def heard(self, pid):
        return self.lent


@pytest.fixture
def game(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    for name, data in {"mgsi.exe": b"game", "dinput.dll": b"GOG's own", "dixi.ini": b"[g]", "mgs.cfg": CONFIG}.items():
        (folder / name).write_bytes(data)
    return folder


def everything(tmp_path):
    return {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def run(game, monkeypatch, open_for=0, says=None):
    """The player presses DOWN each time the check asks; the game takes it unless it is the AI's turn."""
    pytest.importorskip("tkinter")
    menu = Menu({"DPAD_DOWN", "DPAD_UP", "WEST", "NORTH"})
    turn, polls, said, closes = Turn(menu), [0], [], [open_for]
    monkeypatch.setattr(kit, "loaded_files", lambda *_: None)
    monkeypatch.setattr(kit, "SETTLE_S", 0.02)

    def joys():
        polls[0] += 1
        pressed = polls[0] % 4 == 0
        if pressed and not turn.lent:
            menu.row += 1
        return {0: (0, 18000 if pressed else 65535)}

    def running():
        closes[0] -= 1
        return [1] if polls[0] and closes[0] >= 0 else []

    win = SimpleNamespace(window=lambda: 1, pid=lambda: 7, front=lambda: True, picture=menu.picture, joys=joys)

    def say(line):
        said.append(line)
        if "Waiting for its window" in line or "for its window" in line:
            assert kit.ours(game / "dinput.dll")

    kit.check(game, win, running, turn, say)
    return menu, turn, "\n".join(said)


def test_one_run_puts_it_in_tries_it_and_leaves_no_trace(game, tmp_path, monkeypatch):
    before = everything(tmp_path)
    menu, turn, said = run(game, monkeypatch)
    assert menu.presses == ["DPAD_DOWN", "DPAD_UP", "WEST", "NORTH"] and not turn.lent
    assert "before the AI's turn: YES" in said and "after the AI's turn: YES" in said
    assert "the game reads the AI: YES" in said and "confirm: WEST   cancel: NORTH" in said
    assert everything(tmp_path) == before and not (tmp_path / "backups").exists()


def test_a_game_that_stays_open_is_not_closed_and_undo_is_named(game, monkeypatch):
    real = kit.wait_for
    monkeypatch.setattr(kit, "wait_for", lambda ready, seconds: real(ready, 0.3 if seconds == 600 else seconds))
    _, _, said = run(game, monkeypatch, open_for=10_000)
    assert "pad_turn_kit.py undo" in said and kit.ours(game / "dinput.dll")


def test_a_failure_in_the_middle_still_takes_it_out(game, tmp_path, monkeypatch):
    before = everything(tmp_path)
    monkeypatch.setattr(kit, "ais_turn", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        run(game, monkeypatch)
    assert everything(tmp_path) == before


def test_a_switch_that_was_in_already_stays_in(game, monkeypatch):
    kit.install(game, is_running=list)
    run(game, monkeypatch)
    assert kit.ours(game / "dinput.dll") and (game / "dinput_next.dll").read_bytes() == b"GOG's own"


def test_a_game_that_hides_its_files_does_not_end_the_check(monkeypatch):
    psutil = pytest.importorskip("psutil")

    def denied(_):
        raise psutil.AccessDenied(7)

    monkeypatch.setattr(psutil, "Process", denied)
    said = []
    kit.loaded_files(7, said.append)
    assert len(said) == 1 and "not readable" in said[0]


def test_a_controller_that_drops_out_is_not_a_press():
    seen = iter([{0: (0, 65535)}, {}, {0: (0, 65535)}])
    win = SimpleNamespace(joys=lambda: next(seen, {}), picture=lambda: Image.new("L", (32, 18)), front=lambda: True)
    clock = iter(range(100))
    assert kit.player_press(win, 5, sleep=lambda _: None, clock=lambda: next(clock)) is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_the_window_and_its_picture_are_measured_in_the_same_units():
    asks = (
        "import ctypes, sys; sys.path[:0] = ['scripts', 'src']; import pad_turn_kit; pad_turn_kit.windows_side();"
        "sys.exit(not ctypes.windll.user32.IsProcessDPIAware())"
    )
    assert subprocess.run([sys.executable, "-c", asks], cwd=kit.ROOT).returncode == 0
