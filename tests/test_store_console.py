"""How the console treats a card opened through a launcher. Stand-in console: no window, pad, launcher or game."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402
from game_catalog import GameCard  # noqa: E402
from store_dock import Window  # noqa: E402

Console = ranger_console.Console
EXE = Path("C:/store/game/run.exe")
GAME = GameCard("game", "Synthetic game", "Shop", True, "", "shop://game", window_exe=EXE, anti_cheat=True)
SHOP = GameCard("shop", "Synthetic shop", "Shop", True, "", "shop://", window_exe=Path("C:/shop.exe"), launcher=True)


@pytest.fixture
def desktop(monkeypatch):
    windows = []
    monkeypatch.setattr(ranger_console.outside_view, "scan", lambda: tuple(windows))
    monkeypatch.setattr(ranger_console.psutil, "process_iter", lambda *_: [])
    return windows


def console(**kw):
    fields = {"game": None, "native": None, "gov": None, "hands_off": False, "game_process": None, "web": None}
    fake = MagicMock(**{**fields, **kw})
    fake.root.winfo_id.return_value = 0
    fake.store.ai_block.return_value = ""
    return fake


def said(fake):
    return fake.line.set.call_args[0][0]


def test_the_window_is_matched_by_program_not_by_title(desktop):
    assert ranger_console.target(GAME) == 0
    desktop.append(Window(5, "C:\\STORE\\game\\Run.exe", (1280, 720)))
    assert ranger_console.target(GAME) == 5


def test_picking_the_game_selects_it_and_asks_the_launcher(desktop):
    fake = console(game=SHOP)
    Console.launch_game(fake, GAME)
    assert fake.game is GAME
    fake.store.leave.assert_called_once()  # the launcher's window steps aside first
    fake.store.open.assert_called_once_with(GAME)


def test_a_running_game_is_docked_instead_of_asked_for_again(desktop):
    desktop.append(Window(5, str(EXE), (1280, 720)))
    fake = console()
    Console.launch_game(fake, GAME)
    assert fake.game is GAME and not fake.store.open.called


def test_nothing_opens_while_the_console_has_its_own_virtual_controller(desktop):
    fake = console(gov=MagicMock())
    Console.launch_game(fake, GAME)
    assert fake.game is None and not fake.store.open.called and "virtual controller" in said(fake)


def test_ai_and_recorder_refuse_without_a_proven_offline_start(monkeypatch):
    monkeypatch.setattr(ranger_console, "VGamepadAdapter", MagicMock(side_effect=AssertionError("no pad")))
    monkeypatch.setattr(ranger_console.run_log, "open_world", MagicMock(side_effect=AssertionError("no memory")))
    fake = console(hands_off=True, native=MagicMock(), ai=None, demo=None, ai_control=False)
    fake.store.ai_block.return_value = "not started offline"
    Console.start_ai(fake)
    assert said(fake) == "not started offline" and fake.ai is None
    Console.start_demo(fake)
    assert fake.demo is None


def test_ai_starts_and_the_recorder_reads_no_memory_in_a_proven_offline_game(monkeypatch):
    for name in ("VGamepadAdapter", "AIPlayer", "Governor"):
        monkeypatch.setattr(ranger_console, name, MagicMock())
    monkeypatch.setattr(ranger_console.bot_memory, "Memory", MagicMock())
    monkeypatch.setattr(ranger_console.run_log, "RunLog", MagicMock())
    monkeypatch.setattr(ranger_console.run_log, "open_world", MagicMock(side_effect=AssertionError("no memory")))
    fake = console(game=GAME, hands_off=True, native=MagicMock(), ai=None, demo=None, ai_control=False)
    Console.start_ai(fake)
    assert fake.ai_control and fake.ai.start.called and fake.ai.facts is fake.store.facts
    fake.ai_control = False
    Console.start_demo(fake)
    assert fake.demo is not None


def test_the_browser_is_not_handed_to_the_ai_without_the_hook(monkeypatch):
    fake = console(hands_off=True, web=MagicMock(owner="player"))
    Console.toggle_web_driver(fake)
    fake.web.hand_to_ai.assert_not_called()
    fake.web.owner = "ai"
    Console.toggle_web_driver(fake)
    fake.web.take_over.assert_called_once()


def test_pictures_of_a_guarded_game_are_not_offered_to_the_control_channel(desktop):
    desktop.append(Window(5, str(EXE), (1280, 720)))
    fake = SimpleNamespace(game=GAME, native=SimpleNamespace(hwnd=5), hands_off=True, root=MagicMock())
    fake.root.winfo_id.return_value = 0
    assert Console.control_windows(fake)["game"] is None


def test_the_cursor_and_input_queue_of_a_guarded_game_are_left_alone(monkeypatch):
    joined = MagicMock()
    monkeypatch.setattr(ranger_console, "show_cursor", joined)
    for off in (True, False):
        fake = console(native=MagicMock(), hands_off=off, closing=False, keyboard_wants_console=False)
        fake.physical.refresh.return_value = False
        fake.physical.samples = []
        fake.gestures.progress.return_value = None
        fake.corner.start = None
        Console.poll_physical(fake)
    assert joined.call_count == 1
