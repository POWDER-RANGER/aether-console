"""The game window: nothing covers the picture, the switches work, and the player always wins over the AI."""

import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import retro_play as rp
import retro_shelf as rs

from aether.control.intent import GamepadFrame

pytest.importorskip("pyboy")

import retro_machine as rm  # noqa: E402
import tiny_rom  # noqa: E402


def pad(*buttons, **axes):
    return GamepadFrame(buttons=frozenset(buttons), **axes)


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (3440, 1440), (800, 600), (500, 900), (640, 480), (1, 1)])
def test_the_panel_never_covers_the_picture(size):
    (x, y, w, h), (px, py, pw, ph) = rp.layout(*size)
    assert w > 0 and h > 0 and abs(w / h - 160 / 144) < 0.03
    assert x + w <= px or px + pw <= x or y + h <= py or py + ph <= y
    assert x >= 0 and y >= 0 and px + pw <= max(size[0], 240) and py + ph <= max(size[1], 160)


class FakePilot:
    available, playing, why = True, False, ""

    def __init__(self):
        self.stops = []

    def start(self):
        self.playing = True

    def stop(self, reason, by_player=True):
        self.playing = False
        self.stops.append(reason)

    def tick(self):
        return pad("DPAD_RIGHT")


@pytest.fixture
def desk(tmp_path):
    machine = rm.Machine(tiny_rom.build()[0], tiny_rom.game())
    for _ in range(200):
        machine.advance(pad())
    pilot = FakePilot()
    menu = rp.Menu(machine, pilot)
    yield rp.Desk(machine, menu, pilot, tmp_path / "saves" / "walk.state")
    machine.close()


def row(menu, kind):
    return next(i for i, r in enumerate(menu.rows()) if r[0] == kind)


def test_one_press_is_one_step_and_triangle_switches_the_chosen_cheat(desk):
    first = next(iter(desk.machine.cheats.values()))
    for _ in range(5):
        desk.frame(pad("RIGHT_SHOULDER"))
    assert desk.menu.index == 1
    desk.frame(pad())
    desk.frame(pad("LEFT_SHOULDER"))
    desk.frame(pad("NORTH"))
    assert desk.menu.index == 0 and first.on and first.label in desk.menu.message
    desk.frame(pad())
    desk.frame(pad("NORTH"))
    assert not first.on


def test_closing_takes_two_presses_and_moving_away_forgets_the_first(desk):
    desk.menu.index = row(desk.menu, "close")
    assert not desk.menu.toggle() and desk.menu.closing
    desk.menu.move(1)
    desk.menu.move(-1)
    assert not desk.menu.toggle() and desk.menu.toggle()


def test_any_playing_button_takes_the_game_back_from_the_ai(desk):
    desk.menu.toggle(row(desk.menu, "ai"))
    assert desk.pilot.playing
    desk.frame(pad("RIGHT_SHOULDER"))  # moving through the switches is not playing
    assert desk.pilot.playing
    desk.frame(pad("DPAD_LEFT"))
    assert not desk.pilot.playing and desk.pilot.stops == ["You took control: your input."]


def test_save_and_load_and_a_save_counts_as_help(desk):
    desk.frame(pad("RIGHT_THUMB"))
    assert "Nothing saved yet" in desk.menu.message
    desk.frame(pad("LEFT_THUMB"))
    assert desk.slot.exists()
    desk.frame(pad("RIGHT_THUMB"))
    assert desk.menu.message == "Loaded your save." and desk.machine.helped
    desk.slot.write_bytes(b"broken")
    desk.frame(pad())
    desk.frame(pad("RIGHT_THUMB"))
    assert "could not be loaded" in desk.menu.message
    desk.frame(pad())  # and the game still runs


def test_two_controllers_and_the_keyboard_make_one_pad():
    both = rp.merge([pad("SOUTH", lx=0.2), pad("START", lx=-0.9, rt=1.0)])
    assert both.buttons == {"SOUTH", "START"} and both.lx == -0.9 and both.rt == 1.0


@pytest.mark.parametrize("size", [(420, 720), (300, 400), (900, 260), (120, 160)])
def test_every_switch_is_drawn_inside_the_panel_without_overlap(desk, size):
    image, boxes = rp.draw_panel(size, "Synthetic walk", desk.menu, "This try: clean", [])
    assert image.size == size and len(boxes) == len(desk.menu.rows())
    assert all(x >= 0 and y >= 0 and x + w <= size[0] and y + h <= size[1] for x, y, w, h in boxes)
    for i, (x, y, w, h) in enumerate(boxes):
        for ox, oy, ow, oh in boxes[i + 1 :]:
            assert x + w <= ox or ox + ow <= x or y + h <= oy or oy + oh <= y


def test_a_second_copy_of_the_same_game_is_refused(tmp_path):
    first = rp.OneCopy(tmp_path / "saves" / "walk.lock")
    second = rp.OneCopy(tmp_path / "saves" / "walk.lock")
    assert first.mine and not second.mine
    first.file.close()
    second.file.close()
    third = rp.OneCopy(tmp_path / "saves" / "walk.lock")
    assert third.mine
    third.file.close()


@pytest.fixture
def quiet(monkeypatch):
    """A window nobody sees and a sound card nobody hears."""
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")


def test_a_controller_drives_the_window_directly(quiet, monkeypatch):
    import sdl2

    window = rp.Window("Æther Retro | test")
    try:
        monkeypatch.setattr(window, "focused", lambda: True)
        device = sdl2.SDL_JoystickAttachVirtual(sdl2.SDL_JOYSTICK_TYPE_GAMECONTROLLER, 6, 15, 0)
        assert device >= 0
        window.pump()
        (controller,) = window.pads.values()
        stick = sdl2.SDL_GameControllerGetJoystick(controller)
        sdl2.SDL_JoystickSetVirtualButton(stick, 0, 1)
        sdl2.SDL_JoystickSetVirtualAxis(stick, 1, -32767)
        window.pump()
        held = window.controls()
        assert held.buttons == {"SOUTH"} and held.ly == pytest.approx(1.0)
        monkeypatch.setattr(window, "focused", lambda: False)
        assert window.controls() == pad()  # another window is in front: the game hears nothing
        sdl2.SDL_JoystickDetachVirtual(device)
        window.pump()
        assert not window.pads
    finally:
        window.close()


def test_the_window_plays_records_passes_and_closes_by_itself(quiet, tmp_path, monkeypatch):
    monkeypatch.setattr(rp.Window, "controls", lambda self: pad("DPAD_RIGHT"))
    game = tiny_rom.game() | {"title": "Synthetic walk"}
    assert rp.play(game, tiny_rom.build()[0], tmp_path, seconds=6) == 0
    rows = [json.loads(line) for line in (tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows and rows[0]["outcome"] == "passed" and rows[0]["by"] == "player" and rows[0]["clean"]


def test_a_game_that_was_not_downloaded_is_not_started(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AETHER_RETRO_HOME", str(tmp_path))
    monkeypatch.setattr(rp, "Window", lambda *a: pytest.fail("a window opened"))
    assert rp.main(["--game", next(iter(rs.load()))]) == 2
    assert rp.main(["--own", "own-nothing"]) == 2
    assert "Get it free" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="the console docks windows on Windows only")
def test_windows_finds_the_real_window_the_way_the_console_looks_for_it(tmp_path):
    import psutil

    folder = tmp_path / "my cartridges"
    folder.mkdir()
    path = folder / "Synthetic walk.gb"
    path.write_bytes(tiny_rom.build()[0])
    env = os.environ | {"AETHER_RETRO_HOME": str(tmp_path), "SDL_AUDIODRIVER": "dummy"}
    script = Path(rp.__file__)
    process = subprocess.Popen([sys.executable, str(script), "--own", rs.own_id(path), "--seconds", "25"], env=env)
    try:
        user = ctypes.windll.user32
        user.FindWindowW.restype = ctypes.c_void_p
        hwnd, end = None, time.monotonic() + 20
        while not hwnd and time.monotonic() < end:
            time.sleep(0.2)
            hwnd = user.FindWindowW(None, rs.window_title("Synthetic walk"))
        assert hwnd, "the window never opened"
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        known = {os.path.normcase(str(p)) for p in rs.python_for_games()} | {os.path.normcase(sys.executable)}
        assert os.path.normcase(psutil.Process(pid.value).exe()) in known
    finally:
        process.terminate()
        process.wait(10)
