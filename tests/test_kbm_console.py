"""Keyboard and mouse take the game back from the AI, on a stand-in console. SYNTHETIC: no window or device."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402
from raw_kbm import KbmState  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402


def fake_console(**extra):
    fake = SimpleNamespace(
        ai_control=True,
        ai_observing="",
        native=SimpleNamespace(hwnd=1),
        game_focused=lambda: True,
        physical=SimpleNamespace(read=lambda: None),
        kbm=SimpleNamespace(state=KbmState(keys=frozenset({"W"}))),
        keys_to_game=False,
        keys_button=MagicMock(),
        ai=MagicMock(),
        ai_gov=MagicMock(),
        driver=MagicMock(),
        line=MagicMock(),
        log=MagicMock(),
        pad_turn=None,
        arbiter=None,
        **extra,
    )
    fake.ai_gov.adapter.give_back = MagicMock()
    fake.ai_gov.handle = MagicMock()
    fake.ai_gov.tick = MagicMock()
    fake.stop_ai = lambda reason: ranger_console.Console.stop_ai(fake, reason)
    fake.toggle_keys = lambda: ranger_console.Console.toggle_keys(fake)
    return fake


def test_a_key_takes_control_back_and_opens_the_keyboard_to_the_game():
    fake = fake_console()
    ranger_console.Console.barge_in(fake)
    assert fake.ai_control is False
    assert fake.keys_to_game is True
    fake.keys_button.configure.assert_called_with(text="Keyboard to game: ON")
    fake.ai.observe_player.assert_called()


def test_a_quiet_keyboard_leaves_the_ai_in_control():
    fake = fake_console()
    fake.kbm.state = KbmState()
    fake.physical.read = lambda: GamepadFrame.neutral()
    ranger_console.Console.barge_in(fake)
    assert fake.ai_control is True
    assert fake.keys_to_game is False
