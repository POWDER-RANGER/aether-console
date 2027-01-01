"""The console's Cradle switch, on a stand-in console: off by default, and the same Governor path when it is on."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402

Console = ranger_console.Console


def console(**extra):
    parts = {name: MagicMock() for name in ("line", "log", "brain_button", "driver", "output", "native", "ai_gov")}
    fake = SimpleNamespace(**parts, cradle=None, prrex=None, ai_control=False, cradle_facts=lambda: {}, **extra)
    fake.store = MagicMock(live=None)
    fake.store.ai_block.return_value = ""  # not a guarded game
    return fake


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(ranger_console.cradle_brain, "places", lambda: (Path("Cradle"), Path("python")))


def test_the_player_turns_cradle_on_and_off(installed):
    fake = console()
    Console.toggle_brain(fake)  # the cycle passes PR-REX on the way: built-in -> PR-REX -> Cradle
    assert isinstance(fake.prrex, ranger_console.prrex_brain.PrrexBrain)
    fake.brain_button.configure.assert_called_with(text="AI brain: PR-REX")
    Console.toggle_brain(fake)
    brain = fake.cradle
    assert isinstance(brain, ranger_console.cradle_brain.CradleBrain) and brain.process is None  # nothing started
    assert fake.prrex is None
    fake.brain_button.configure.assert_called_with(text="AI brain: CRADLE")
    Console.toggle_brain(fake)
    assert fake.cradle is None and brain.stopped
    fake.brain_button.configure.assert_called_with(text="AI brain: BUILT-IN")


def test_it_cannot_change_while_the_ai_plays(installed):
    fake = console()
    fake.ai_control = True
    Console.toggle_brain(fake)
    assert fake.cradle is None


def test_a_missing_cradle_is_said_and_stays_off(monkeypatch, tmp_path):
    monkeypatch.setenv("AETHER_CRADLE", str(tmp_path))
    fake = console()
    Console.toggle_brain(fake)  # built-in -> PR-REX
    Console.toggle_brain(fake)  # PR-REX -> Cradle, which is not there
    assert fake.cradle is None and fake.prrex is None
    assert "Cradle not found" in fake.line.set.call_args[0][0]


@pytest.mark.parametrize("cradle_on", [False, True])
def test_a_handoff_asks_the_brain_the_player_chose(installed, monkeypatch, cradle_on):
    for name in ("run_log", "bot_memory"):
        monkeypatch.setattr(ranger_console, name, MagicMock())
    monkeypatch.setenv("AETHER_SKILLS", "1")
    ai = SimpleNamespace(journal=None, goal="", start=MagicMock())
    fake = console(ai=ai, ai_server=MagicMock(), game=None, game_up=lambda: True, game_focused=lambda: True)
    for name in ("plug_ai_pad", "stop_demo", "ai_tick"):
        setattr(fake, name, MagicMock())
    fake.current_goal, fake.current_route = lambda: "reach the door", lambda: ""
    if cradle_on:
        Console.toggle_brain(fake)  # built-in -> PR-REX
        Console.toggle_brain(fake)  # PR-REX -> Cradle
    Console.start_ai(fake)
    assert fake.ai_control and ai.start.called
    if cradle_on:
        assert ai.decide == fake.cradle.decide and ai.cancel == fake.cradle.cancel and ai.skills is None
        assert fake.cradle.built_in is fake.ai_server
    else:
        assert ai.decide is fake.ai_server.decide and ai.skills is not None


def test_cradle_never_starts_in_a_game_that_may_be_online(installed):
    fake = console(ai=None, game_up=lambda: True, game_focused=lambda: True)
    Console.toggle_brain(fake)  # built-in -> PR-REX
    Console.toggle_brain(fake)  # PR-REX -> Cradle
    fake.store.ai_block.return_value = "not started offline"
    Console.start_ai(fake)
    assert not fake.ai_control and fake.cradle.process is None and fake.ai is None


def test_cradle_gets_the_games_own_live_data_with_the_notes():
    ai = SimpleNamespace(goal="score", route="", notes="turn early", live="The ball is 22 m away.", human=[])
    ai.history, ai.saw_radar = [], False
    assert Console.cradle_facts(SimpleNamespace(ai=ai))["notes"] == "turn early\nThe ball is 22 m away."
