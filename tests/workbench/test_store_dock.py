"""SYNTHETIC launcher docking: stand-in windows, clock and console; no Win32, launcher or game."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import store_dock  # noqa: E402
from game_catalog import GameCard  # noqa: E402
from store_dock import StoreDock, Window, fit_box, owns, pick_window  # noqa: E402

SHOP_EXE = Path("/apps/Shop/Launcher/Portal/Win64/Shop.exe")
GAME_EXE = Path("/store/game/bin/run.exe")
SHOP = GameCard("shop", "Synthetic shop", "Shop", True, "", "shop://library", window_exe=SHOP_EXE, launcher=True)
GAME = GameCard("game", "Synthetic game", "Shop", True, "", "shop://game", window_exe=GAME_EXE, anti_cheat=True)
LOCAL = GameCard("alpha", "Synthetic alpha", "Local", True, "", executable=Path("/games/a.exe"), window_title="a")


def shop_window(hwnd=10, **kw):
    return Window(hwnd, str(SHOP_EXE), (1200, 800), **kw)


def game_window(hwnd=20):
    return Window(hwnd, str(GAME_EXE), (1296, 759))


class View:
    made: list = []

    def __init__(self, hwnd, host_root, fill=False):
        self.hwnd, self.fill, self.fits, self.calls = hwnd, fill, True, []
        View.made.append(self)

    def place(self, *box):
        self.calls.append("place")
        return self.fits

    def hide(self):
        self.calls.append("hide")

    def detach(self):
        self.calls.append("detach")


class Desk:
    """The console and Windows around a StoreDock."""

    def __init__(self, monkeypatch, game=None, cards=(SHOP, GAME, LOCAL)):
        View.made = []
        self.now, self.windows, self.processes, self.opened, self.full = 100.0, [], set(), [], set()
        win = SimpleNamespace(
            OutsideView=View,
            scan=lambda: tuple(self.windows),
            running=lambda names: names & self.processes,
            fills_monitor=lambda hwnd: hwnd in self.full,
        )
        self.c = c = MagicMock()
        c.game, c.native, c.hands_off, c.web, c.ai_observing = game, None, False, None, ""
        c.console_covered.return_value = False
        c.viewport_box.return_value = (0, 40, 1900, 900)
        c.install_keygate.side_effect = lambda: setattr(c, "keygate", MagicMock())
        self.dock = StoreDock(c, win, clock=lambda: self.now)
        self.dock.cards = cards
        monkeypatch.setattr(store_dock.os, "startfile", self.opened.append, raising=False)

    def pick(self, card):
        self.c.game = card
        self.dock.open(card)

    def tick(self, seconds=0.2):
        self.now += seconds
        self.dock.guard()
        if self.c.game and self.c.game.window_exe:
            self.dock.tick()

    @property
    def signal(self):
        return self.c.signal.set.call_args[0][0]


@pytest.fixture
def desk(monkeypatch):
    return Desk(monkeypatch)


# ---- finding the window


def test_a_window_counts_only_when_its_program_is_the_cards_own():
    fake = Window(1, "/downloads/run.exe", (3000, 2000))
    splash = Window(2, str(GAME_EXE), (280, 120))
    assert pick_window([fake, splash], GAME) is None
    assert pick_window([fake, splash, game_window()], GAME).hwnd == 20
    assert pick_window([game_window()], LOCAL) is None


def test_the_launcher_may_run_another_build_from_its_own_folder():
    assert owns(SHOP, "/apps/Shop/Launcher/Portal/Win32/shop.EXE")
    assert not owns(SHOP, "/apps/Shop/Launcher/Portal/Win64/helper.exe")
    assert not owns(SHOP, "/downloads/Shop.exe")
    assert not owns(SHOP, "/apps/Shop/LauncherFake/Shop.exe")
    assert not owns(GAME, "/store/game/bin32/run.exe")


def test_fitting_keeps_the_picture_shape_and_the_frame():
    x, y, w, h = fit_box((0, 40, 1900, 900), (1296, 759), (1280, 720), True, False)
    assert h == 900 and y == 40 and abs((w - 16) / (h - 39) - 1280 / 720) < 0.01
    assert fit_box((0, 40, 1900, 900), (1200, 800), (1200, 800), True, True) == (0, 40, 1900, 900)
    assert fit_box((0, 40, 1900, 900), (1000, 600), (1000, 600), False, False) == (450, 190, 1000, 600)
    assert fit_box((0, 40, 1900, 900), (1920, 1080), (1920, 1080), False, False) is None


# ---- asking for a game and docking it


def test_hooks_are_off_before_epic_is_asked_for_a_game(desk):
    gate = desk.c.keygate
    order = []
    gate.close.side_effect = lambda: order.append("hooks off")
    store_dock.os.startfile = lambda uri: order.append(uri)
    desk.pick(GAME)
    assert order == ["hooks off", "shop://game"]
    assert desk.c.hands_off and desk.c.keygate is None
    desk.c.stop_demo.assert_called_once()
    assert "ALWAYS" in desk.c.keys_button.configure.call_args.kwargs["text"]


def test_the_game_docks_when_its_window_appears(desk):
    desk.pick(GAME)
    desk.tick()
    assert "Waiting for Epic to open" in desk.signal
    desk.processes = {"shop.exe"}
    desk.tick(3)
    assert desk.signal == "Epic is starting Synthetic game."
    desk.tick(70)
    assert "Pick the Epic Games Launcher card" in desk.signal
    desk.processes = {"shop.exe", "run.exe"}
    desk.tick(3)
    assert "Waiting for its window" in desk.signal
    desk.windows = [game_window()]
    desk.tick()
    assert desk.c.native.hwnd == 20 and not desk.c.native.fill and desk.signal == ""
    desk.tick()
    assert len(View.made) == 1 and desk.opened == ["shop://game"]


def test_epics_own_window_is_shown_while_it_updates_or_asks_for_a_sign_in(desk):
    desk.pick(GAME)
    desk.windows = [shop_window()]
    desk.tick()
    epic = desk.c.native
    assert desk.c.game is SHOP and epic.hwnd == 10 and epic.fill
    desk.windows = [shop_window(), game_window()]
    desk.tick()
    assert desk.c.game is GAME and desk.c.native.hwnd == 20
    assert epic.calls[-2:] == ["detach", "hide"]  # not left over the console


def test_epic_going_back_to_the_tray_keeps_waiting_for_the_game(desk):
    desk.pick(GAME)
    desk.windows = [shop_window()]
    desk.tick()
    desk.windows = []
    desk.tick()
    assert desk.c.game is GAME and desk.c.native is None


def test_a_minimized_launcher_does_not_take_the_viewport_from_the_awaited_game(desk):
    desk.pick(GAME)
    desk.windows = [shop_window(minimized=True)]
    desk.tick()
    assert desk.c.game is GAME and desk.c.native is None


def test_a_game_started_from_the_docked_launcher_takes_over(desk):
    """The offline start is only in Epic's own menu, so the console must follow what is started there."""
    desk.pick(SHOP)
    desk.windows = [shop_window()]
    desk.tick()
    desk.windows = []  # Epic can close to the tray once a game starts
    desk.processes = {"shop.exe"}
    desk.tick(40)
    assert desk.c.game is SHOP and "in the tray" in desk.signal
    desk.windows = [game_window()]
    desk.tick()
    assert desk.c.game is GAME and desk.c.native.hwnd == 20
    assert desk.opened == ["shop://library"]


def test_epic_restarting_for_its_own_update_is_docked_again(desk):
    desk.pick(SHOP)
    desk.windows = [shop_window(10)]
    desk.tick()
    desk.windows = []
    desk.tick(5)
    desk.windows = [shop_window(11)]
    desk.tick(5)
    assert desk.c.native.hwnd == 11


def test_a_link_windows_cannot_open_ends_the_wait(desk):
    def refuse(_):
        raise OSError("no program is registered")

    store_dock.os.startfile = refuse
    desk.pick(GAME)
    assert desk.c.game is None and "Could not open" in desk.c.line.set.call_args[0][0]


# ---- closing and stepping aside


def test_a_closed_game_is_let_go_and_the_hooks_come_back(desk):
    desk.pick(GAME)
    desk.windows, desk.processes = [game_window()], {"run.exe"}
    desk.tick()
    desk.windows = []
    desk.tick(3)
    desk.tick(20)  # no window, but the program is still there
    assert desk.c.game is GAME and desk.c.hands_off
    desk.processes = set()
    desk.tick(3)
    desk.tick(5)
    assert desk.c.game is GAME  # it may be restarting itself
    desk.tick(15)
    desk.tick()
    assert desk.c.game is None and not desk.c.hands_off and desk.c.keygate


def test_leaving_puts_the_window_back_and_ignores_other_kinds_of_view(desk):
    desk.c.native = other = MagicMock()
    desk.dock.leave()
    assert desk.c.native is other
    desk.c.native = view = View(10, 0)
    desk.dock.leave()
    assert desk.c.native is None and view.calls == ["detach", "hide"]


def test_a_full_screen_game_is_left_alone(desk):
    desk.pick(GAME)
    desk.windows, desk.full = [game_window()], {20}
    desk.tick()
    assert desk.c.native is None and View.made == [] and "Windowed" in desk.signal


def test_a_window_larger_than_the_viewport_is_left_alone(desk, monkeypatch):
    monkeypatch.setattr(View, "place", lambda self, *box: False)
    desk.pick(GAME)
    desk.windows = [game_window()]
    desk.tick()
    assert desk.c.native is None and "smaller resolution" in desk.signal


def test_the_docked_window_makes_room_for_the_consoles_own_panels(desk):
    desk.pick(GAME)
    desk.windows = [game_window()]
    desk.tick()
    desk.c.console_covered.return_value = True
    desk.tick()
    assert desk.c.native.calls[-1] == "hide"


def test_a_window_windows_will_not_move_is_reported(desk, monkeypatch):
    def refuse(self, *box):
        raise OSError("access is denied")

    monkeypatch.setattr(View, "place", refuse)
    desk.pick(GAME)
    desk.windows = [game_window()]
    desk.tick()
    assert "did not let Æther move" in desk.signal


# ---- the guard


def test_a_guarded_game_opened_outside_the_console_also_stops_ai_and_hooks(monkeypatch):
    desk = Desk(monkeypatch, game=LOCAL)
    desk.c.ai_observing = "STOP"
    desk.c.web = MagicMock(owner="ai")
    desk.tick()
    assert not desk.c.hands_off
    desk.windows = [game_window()]
    desk.tick()
    assert desk.c.hands_off and desk.c.keygate is None and desk.c.game is LOCAL
    desk.c.stop_ai.assert_called_once()
    desk.c.stop_observing.assert_called_once()
    desk.c.web.take_over.assert_called_once()
    desk.windows = []
    desk.tick()
    assert not desk.c.hands_off and desk.c.keygate


def test_the_launcher_alone_in_the_background_changes_nothing(monkeypatch):
    desk = Desk(monkeypatch, game=LOCAL)
    desk.windows = [shop_window()]
    desk.tick()
    assert not desk.c.hands_off and desk.c.native is None
