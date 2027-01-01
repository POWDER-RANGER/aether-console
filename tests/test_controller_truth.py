"""Live 2026-12-21: over Bluetooth the DualSense sent 78-byte reports with id 0x01, about 500 a second. The console
decoded none of them and still said CONNECTED. The AI's virtual pad also stayed plugged in after a takeback."""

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
from pad_gestures import dualsense_buttons, dualsense_gamepad_frame, dualsense_touch  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402


def short(size, lx=128, ly=128, hat=8, face=0, more=0, system=0, l2=0, r2=0):
    return bytes([1, lx, ly, 128, 128, hat | face, more, system, l2, r2]).ljust(size, b"\0")


@pytest.mark.parametrize("size", [10, 78])
def test_the_short_bluetooth_report_is_read(size):
    frame = dualsense_gamepad_frame(short(size, lx=255, ly=0, hat=2, face=0x20, more=0x21, l2=255))
    assert frame.lx == 1 and frame.ly == 1 and frame.lt == 1 and frame.rt == 0
    assert frame.buttons == {"DPAD_RIGHT", "SOUTH", "LEFT_SHOULDER", "START"}
    assert dualsense_gamepad_frame(short(size)) == GamepadFrame.neutral()
    assert dualsense_buttons(short(size, system=0xFC | 1)) == (False, True)  # the high bits are a counter
    assert dualsense_buttons(short(size, system=2)) == (True, False)
    assert dualsense_touch(short(size)) is None  # it carries no finger position


def test_status_says_connected_only_while_reports_arrive():
    def status(handle, heard, now=100.0):
        fake = SimpleNamespace(physical=SimpleNamespace(handle=handle, heard=heard), controller_status=MagicMock())
        ranger_console.Console.update_controller_status(fake, now)
        return fake.controller_status.set.call_args[0][0]

    assert status(7, 99.5) == "CONTROLLER · DUALSENSE CONNECTED"
    assert "NO INPUT" in status(7, 90.0)
    assert "NO INPUT" in status(7, None)
    assert status(None, 99.9).startswith("NO CONTROLLER")


def test_a_takeback_leaves_the_pad_plugged_and_neutral_until_the_session_ends():
    # The design changed with the handover arbiter: one virtual pad serves the whole session, so a
    # takeback no longer unplugs it. What a takeback must still guarantee is the old test's point --
    # the pad is left neutral, nothing the AI held stays down. Removal moved to _unplug_ai_pad,
    # which runs when the game goes away or the console closes.
    order = []

    class Pad:
        name = "fake"

        def apply(self, frame):
            order.append(frame)

        def close(self):
            order.append("close")

        def __del__(self):
            order.append("unplugged")

    out = ObservedOutput(Pad())
    fake = SimpleNamespace(ai_control=True, ai=MagicMock(), native=None, driver=MagicMock(), line=MagicMock(),
                           log=MagicMock(), ai_gov=SimpleNamespace(adapter=out, handle=lambda *a: None,
                                                                 tick=lambda: out.apply(GamepadFrame())))  # fmt: skip
    ranger_console.Console.stop_ai(fake, "STOP")
    assert order == [GamepadFrame()]  # one last frame: neutral; the pad stays plugged
    out.apply(GamepadFrame())  # the pad is the session's: a later frame still reaches it
    assert len(order) == 2
    ranger_console.Console._unplug_ai_pad(fake)
    assert order == [GamepadFrame(), GamepadFrame(), "close", "unplugged"]


def test_the_next_grant_plugs_a_fresh_pad_in(monkeypatch):
    monkeypatch.setattr(ranger_console, "VGamepadAdapter", lambda kind: SimpleNamespace(name="new"))
    out = ObservedOutput(SimpleNamespace(name="old", close=lambda: None))
    out.unplug()
    assert not out.plugged
    ranger_console.Console.plug_ai_pad(SimpleNamespace(ai_gov=SimpleNamespace(adapter=out)))
    assert out.plugged and out.name == "new"
