"""The AI's pad in before the game: neutral, kept through a takeback, gone when the game closes. SYNTHETIC console."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_pad  # noqa: E402
import ranger_console  # noqa: E402
from controller_overlay import ObservedOutput  # noqa: E402
from game_catalog import GameCard  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402

Console = ranger_console.Console
GAME = GameCard("game", "Synthetic game", "Local", True, "", executable=Path("C:/g/run.exe"), window_title="g",
                ai_pad=ai_pad.AiPad("ds4", (("confirm", "WEST"),), True))  # fmt: skip
OTHER = GameCard("other", "Other game", "Local", True, "", executable=Path("C:/o/other.exe"), window_title="o")


class Pad(DryRunAdapter):
    name = "stand-in"

    def __init__(self, kind):
        super().__init__()
        self.kind = kind


class Out(ObservedOutput):  # the stand-in is a DryRunAdapter too, so tell plugged from unplugged by its own type
    @property
    def plugged(self):
        return isinstance(self.adapter, Pad)


class Fake:
    refresh = None  # only its name is passed on to the timer

    """The console's own methods for the pad and the start, on stand-in parts."""

    for name in ("make_ai_governor", "plug_ai_pad", "hold_ai_pad", "release_ai_pad", "watch_ai_pad", "launch_game",
                 "toggle_pad_first", "stop_ai", "start_ai"):  # fmt: skip
        locals()[name] = getattr(Console, name)

    def __init__(self, tmp_path):
        self.game = self.native = self.gov = self.ai_gov = self.ai = self.ai_server = self.cradle = self.demo = None
        self.pad_for, self.pad_first, self.pad_seen, self.pad_opened = None, False, 0.0, False
        self.ai_control = self.hands_off = self.launch_seen = False
        self.game_process, self.run = None, tmp_path
        self.game_focused = self.game_up = lambda: True
        self.game_picture, self.ai_goal, self.cradle_stage = MagicMock(), "", ""
        self.current_goal, self.current_route = lambda: "goal", lambda: ""
        for part in ("line", "log", "driver", "output", "store", "root", "pad_button", "close_library", "stop_demo",
                     "ai_tick"):  # fmt: skip
            setattr(self, part, MagicMock())
        self.store.ai_block.return_value = ""

    @property
    def pad(self):
        return self.ai_gov.adapter.adapter if self.ai_gov and self.ai_gov.adapter.plugged else None

    def said(self):
        return self.line.set.call_args[0][0]


@pytest.fixture
def world(monkeypatch, tmp_path):
    state = SimpleNamespace(window=0, now=100.0, started=[], pads=[])

    def plug(kind):
        state.pads.append(Pad(kind))
        return state.pads[-1]

    def popen(command):
        state.started.append(command)
        state.pad_at_start = fake.pad

    monkeypatch.setattr(ranger_console, "VGamepadAdapter", plug)
    monkeypatch.setattr(ranger_console, "ObservedOutput", Out)
    monkeypatch.setattr(ranger_console, "target", lambda card: state.window)
    monkeypatch.setattr(ranger_console.psutil, "process_iter", lambda *_: [])
    monkeypatch.setattr(ranger_console.subprocess, "Popen", popen)
    monkeypatch.setattr(ranger_console, "time", SimpleNamespace(monotonic=lambda: state.now, time=lambda: 0.0))
    for name in ("AIPlayer", "run_log", "bot_memory", "demo_memory", "llama_server"):
        monkeypatch.setattr(ranger_console, name, MagicMock())
    fake = state.console = Fake(tmp_path)
    return state


def test_by_default_a_start_plugs_nothing_in(world):
    world.console.launch_game(GAME)
    assert world.started and world.pads == [] and world.console.pad_for is None


def test_the_pad_is_in_and_neutral_before_the_game_starts(world):
    world.console.toggle_pad_first()
    world.console.launch_game(GAME)
    assert world.pad_at_start is world.pads[0] and world.pads[0].kind == "ds4" and len(world.started) == 1
    assert world.pads[0].frames and not any(frame.buttons for frame in world.pads[0].frames)


def test_the_same_pad_plays_and_stays_neutral_after_a_takeback(world):
    fake = world.console
    fake.toggle_pad_first()
    fake.launch_game(GAME)
    world.window, fake.native = 5, MagicMock(hwnd=5)
    fake.start_ai()
    assert fake.ai_control and fake.pad is world.pads[0] and fake.ai.buttons == {"confirm": "WEST"}
    fake.stop_ai("STOP")
    assert fake.pad is world.pads[0] and len(world.pads) == 1 and world.pads[0].frames[-1].buttons == frozenset()
    fake.start_ai()
    assert len(world.pads) == 1  # never unplugged: this game would not find it again


def test_without_the_early_pad_a_takeback_still_takes_it_out(world):
    fake = world.console
    fake.game, world.window, fake.native = GAME, 5, MagicMock(hwnd=5)
    fake.start_ai()
    assert fake.pad and "AI pad first" in fake.said()  # says why nothing may move
    fake.stop_ai("STOP")
    assert fake.pad is None
    fake.start_ai()
    assert fake.pad.kind == "ds4"  # and the next handoff plugs in this game's kind again


def test_a_waiting_pad_is_swapped_when_another_game_is_handed_over(world):
    fake = world.console
    fake.toggle_pad_first()
    fake.launch_game(GAME)
    fake.game, world.window, fake.native = OTHER, 5, MagicMock(hwnd=5)
    fake.start_ai()
    assert fake.pad is world.pads[1] and fake.pad.kind == "x360"


def test_the_pad_leaves_when_the_game_closes_but_not_between_two_windows(world):
    fake = world.console
    fake.toggle_pad_first()
    fake.launch_game(GAME)
    world.window = 5
    fake.watch_ai_pad()
    world.window, world.now = 0, world.now + 2
    fake.watch_ai_pad()
    assert fake.pad
    world.now += ranger_console.PAD_AFTER_CLOSE_S
    fake.place_web, fake.library = MagicMock(), object()
    Console.refresh(fake)  # the console looks five times a second, also while the library is open
    assert fake.pad is None and fake.pad_for is None


def test_the_pad_does_not_wait_for_ever_for_a_game_that_never_opens(world):
    fake = world.console
    fake.toggle_pad_first()
    fake.launch_game(GAME)
    world.now += ranger_console.PAD_BEFORE_WINDOW_S - 1
    fake.watch_ai_pad()
    assert fake.pad
    world.now += 2
    fake.watch_ai_pad()
    assert fake.pad is None


@pytest.mark.parametrize("how", ["switched off", "epic", "another game", "failed start"])
def test_other_ways_the_pad_leaves(world, monkeypatch, how):
    fake = world.console
    fake.toggle_pad_first()
    if how == "failed start":
        monkeypatch.setattr(ranger_console.subprocess, "Popen", MagicMock(side_effect=OSError("no")))
    fake.launch_game(GAME)
    if how == "switched off":
        fake.toggle_pad_first()
    elif how == "epic":
        fake.hands_off = True
        fake.watch_ai_pad()
    elif how == "another game":
        fake.launch_game(OTHER)
        assert fake.pad_for == "other" and fake.pad.kind == "x360"  # each game gets its own kind
        return
    assert fake.pad is None and fake.pad_for is None


def test_the_game_is_not_started_without_the_pad_it_was_to_find(world, monkeypatch):
    monkeypatch.setattr(ranger_console, "VGamepadAdapter", MagicMock(side_effect=RuntimeError("driver missing")))
    world.console.toggle_pad_first()
    world.console.launch_game(GAME)
    assert world.started == [] and "driver missing" in world.console.said()
