"""STOP stays on the console and trips the Governor kill switch. SYNTHETIC stand-in, no game."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SOURCE = (SCRIPTS / "ranger_console.py").read_text(encoding="utf-8")


def test_the_stop_control_is_drawn_in_the_header_and_the_button_row():
    assert "self.header_stop" in SOURCE and "self.stop_button" in SOURCE
    assert 'text="STOP"' in SOURCE
    assert "command=self.emergency_stop" in SOURCE
    assert 'self.stop("STOP")' in SOURCE
    assert 'self.ai_gov.handle("halt"' in SOURCE


@pytest.mark.skipif(sys.platform != "win32", reason="ranger_console loads Win32 at import")
def test_pressing_stop_trips_the_ai_governor_kill_switch():
    sys.path.insert(0, str(SCRIPTS))
    import ranger_console

    halted = []
    fake = SimpleNamespace(
        game=None,
        runner=None,
        last_owner_error=None,
        line=MagicMock(),
        log=MagicMock(),
        ai_control=True,
        ai=MagicMock(),
        ai_gov=MagicMock(),
        gov=None,
        native=SimpleNamespace(hwnd=1),
        arbiter=None,
        pad_turn=None,
        player_bridge_active=False,
        pending_step=None,
        step_until=0,
        gestures=MagicMock(),
        hold_hint=MagicMock(),
        companion_requested=False,
        link=MagicMock(),
        driver=MagicMock(),
        output=MagicMock(),
        overlay=None,
    )
    fake.ai_gov.handle = lambda kind, body: halted.append((kind, body))
    fake.ai_gov.tick = MagicMock()
    fake.ai_gov.adapter.give_back = MagicMock()
    fake.stop_ai = lambda reason: ranger_console.Console.stop_ai(fake, reason)
    fake.stop = lambda reason, preserve_owner=False: ranger_console.Console.stop(fake, reason, preserve_owner)
    fake.runner_alive = lambda: False
    fake.draw_controller = lambda: None

    ranger_console.Console.emergency_stop(fake)

    assert halted and halted[0][0] == "halt" and halted[0][1]["reason"] == "STOP"
    assert fake.ai_control is False
    fake.ai.stop.assert_called()
