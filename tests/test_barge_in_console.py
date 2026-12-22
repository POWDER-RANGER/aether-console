"""The console's side of barge-in, run on a stand-in console: no window, pad or game."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import ranger_console  # noqa: E402
from controller_overlay import ObservedOutput  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402
from aether.control.governor import Governor  # noqa: E402
from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402
from aether.control.motor import MotorModel  # noqa: E402
from aether.control.policy import GovernorConfig  # noqa: E402
from aether.control.safety import KillSwitch  # noqa: E402


def console(tmp_path):
    gov = Governor(
        GovernorConfig(),
        MotorModel(seed=1),
        ObservedOutput(DryRunAdapter()),
        IntentLog(tmp_path / "s.jsonl"),
        KillSwitch(),
        lambda: True,
    )
    fake = SimpleNamespace(
        ai_control=True,
        ai_gov=gov,
        ai=ai_player.AIPlayer(gov, lambda: None, lambda *_: {}),
        pad_for=None,
        native=SimpleNamespace(hwnd=1),
        driver=MagicMock(),
        line=MagicMock(),
        log=MagicMock(),
    )
    fake.ai.start()
    return fake


def test_a_takeover_is_counted_once_and_watched(tmp_path):
    fake = console(tmp_path)
    ranger_console.Console.stop_ai(fake, "You took control: your input.")
    assert fake.ai_gov.counters()["interventions"] == {"player takeback": 1}
    assert fake.ai_observing


def test_a_timeout_is_not_a_takeover(tmp_path):
    fake = console(tmp_path)
    ranger_console.Console.stop_ai(fake, "AI stopped: its time ran out. You have control.")
    assert fake.ai_gov.counters()["interventions"] == {}
    assert not fake.ai_observing


def test_watching_ends_when_the_game_changes(tmp_path):
    fake = console(tmp_path)
    ranger_console.Console.stop_ai(fake, "STOP")
    journal = fake.ai.journal = MagicMock()
    fake.ai.observe_player(GamepadFrame(lx=0.25), "STOP")
    assert not fake.ai.human  # drift is not an input
    fake.native = SimpleNamespace(hwnd=2)
    fake.game_focused = lambda: False
    fake.stop_observing = lambda: ranger_console.Console.stop_observing(fake)
    ranger_console.Console.barge_in(fake)
    assert not fake.ai_observing and fake.ai.journal is None and fake.ai.frame_id == 0
    journal.close.assert_called_once()
