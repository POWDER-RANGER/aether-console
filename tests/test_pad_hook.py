"""PS hooks and unhooks the controller. The console source is the contract; no pad is opened."""

from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "scripts" / "ranger_console.py").read_text(encoding="utf-8")


def test_ps_tap_toggles_hook_and_unhook_instead_of_opening_the_library():
    assert "def set_hooked" in SOURCE
    assert "self.set_hooked(not self.pad_hooked)" in SOURCE
    assert "Keyboard to game is on" in SOURCE
    assert "CONTROLLER · HOOKED" in SOURCE and "CONTROLLER · UNHOOKED" in SOURCE
    assert "self.pad_turn.ai(GamepadFrame.neutral()" in SOURCE


def test_a_hooked_touchpad_does_not_drive_the_desktop_pointer():
    assert "if self.pad_hooked:" in SOURCE
    assert "return False  # hooked" in SOURCE


def test_the_separate_touchpad_panel_is_not_packed():
    assert "TouchpadOverlay(dock)" not in SOURCE
    assert "self.overlay.render(frame, state, point, pressed)" in SOURCE
