"""PS hooks and unhooks the controller. The console source is the contract; no pad is opened."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pad_gestures import PsDebounce  # noqa: E402

SOURCE = (Path(__file__).resolve().parents[1] / "scripts" / "ranger_console.py").read_text(encoding="utf-8")


def test_ps_tap_toggles_hook_and_unhook_instead_of_opening_the_library():
    assert "def set_hooked" in SOURCE
    assert "self.set_hooked(not self.pad_hooked)" in SOURCE
    assert "Keyboard to game is on" in SOURCE
    assert "CONTROLLER · HOOKED" in SOURCE and "CONTROLLER · UNHOOKED" in SOURCE
    assert "self.pad_turn.ai(GamepadFrame.neutral()" in SOURCE


def test_the_control_channel_ask_uses_the_composer_submit_path():
    source = (Path(__file__).resolve().parents[1] / "scripts" / "ranger_console.py").read_text(encoding="utf-8")
    assert "ask=self.control_ask" in source
    assert "def control_ask" in source
    assert "self.submit(None)" in source
    assert "self.pause_for_composer()" in source


def test_a_hooked_touchpad_does_not_drive_the_desktop_pointer():
    assert "if self.pad_hooked:" in SOURCE
    assert "return False  # hooked" in SOURCE


def test_one_ps_press_is_one_tap_even_when_the_button_bounces():
    gate = PsDebounce()
    # Live pairs 20-30 ms apart are bounce. A press 150 ms later is a real second press.
    edges = [
        (0.000, True),
        (0.020, False),
        (0.044, True),
        (0.050, False),
    ]
    assert [gate.sample(at, pressed) for at, pressed in edges] == [False, True, False, False]
    assert gate.sample(0.170, True) is False
    assert gate.sample(0.200, False) is True


def test_ps_must_be_released_before_the_next_tap_and_a_long_hold_is_not_a_tap():
    gate = PsDebounce()
    assert gate.sample(0.0, True) is False
    assert gate.sample(0.1, True) is False
    assert gate.sample(0.2, False) is True
    hold = PsDebounce()
    assert hold.sample(0.0, True) is False
    assert hold.sample(1.0, False) is False


def test_game_library_stays_on_its_own_button():
    assert '("Game Library", self.toggle_library)' in SOURCE
    assert "self.open_library()" not in SOURCE.split("def ps_tap", 1)[1].split("def set_hooked", 1)[0]


def test_the_separate_touchpad_panel_is_not_packed():
    assert "TouchpadOverlay(dock)" not in SOURCE
    assert "self.overlay.render(frame, state, point, pressed)" in SOURCE
