"""The console's handover with a game that reads the shared turn, on a stand-in console: no window, pad or game."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402
from controller_overlay import ObservedOutput  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402
from aether.control.intent import GamepadFrame  # noqa: E402


class Turn:
    def __init__(self):
        self.said = []

    def ai(self, frame, process):
        self.said.append((process, frame))

    def player(self):
        self.said.append("player")

    def heard(self, process):
        return True


@pytest.fixture
def playing(monkeypatch):
    monkeypatch.setattr(ranger_console, "process_of", lambda hwnd: 4000 + hwnd)
    out = ObservedOutput(DryRunAdapter())
    held = GamepadFrame(buttons=frozenset({"EAST"}))
    gov = SimpleNamespace(adapter=out, handle=MagicMock(), motor=MagicMock(), frame=held)
    gov.tick = lambda: out.apply(gov.frame)
    fake = SimpleNamespace(ai_control=True, closing=False, ai_gov=gov, pad_turn=Turn(), native=SimpleNamespace(hwnd=7),
                           ai=MagicMock(playing=True, moves_made=1), ai_moves_logged=0, cradle=None, output=MagicMock(),
                           game_focused=lambda: True, log=MagicMock(), root=MagicMock(), driver=MagicMock(),
                           line=MagicMock(), ai_tick=None, pad_for=None)  # fmt: skip
    return fake, held


def test_every_tick_of_the_ais_turn_reaches_the_game_in_front(playing):
    fake, held = playing
    ranger_console.Console.ai_tick(fake)
    assert fake.pad_turn.said == [(4007, held)]
    assert fake.log.append.call_args.kwargs["heard"] is True


def test_a_takeback_gives_the_game_back_before_anything_else(playing):
    fake, _ = playing
    ranger_console.Console.ai_tick(fake)
    fake.ai_gov.handle.side_effect = lambda *_: fake.pad_turn.said.append("halt")
    fake.ai_gov.frame = GamepadFrame()
    ranger_console.Console.stop_ai(fake, "STOP")
    assert fake.pad_turn.said[1:] == ["player", "halt"]
