"""The keyboard and mouse overlay lights the keys and buttons the player is holding. SYNTHETIC canvas."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

tk = pytest.importorskip("tkinter")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kbm_overlay import ACTIVE, KeyboardMouseOverlay  # noqa: E402
from raw_kbm import KbmState  # noqa: E402


def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    return root


def test_held_keys_and_mouse_buttons_use_the_active_colour():
    root = tk_root()
    try:
        overlay = KeyboardMouseOverlay(root)
        overlay.render(KbmState(keys=frozenset({"W", "SPACE"}), mouse=frozenset({"LEFT"}), dx=12, dy=0))
        fills = {
            overlay.canvas.itemcget(item, "fill")
            for item in overlay.canvas.find_all()
            if overlay.canvas.type(item) == "rectangle"
        }
        assert ACTIVE in fills
        idle = KeyboardMouseOverlay(root)
        idle.render(KbmState())
        idle_fills = {
            idle.canvas.itemcget(item, "fill")
            for item in idle.canvas.find_all()
            if idle.canvas.type(item) == "rectangle"
        }
        assert ACTIVE not in idle_fills
    finally:
        root.destroy()


def test_the_overlay_draws_a_full_keyboard_and_lights_a_held_key():
    from kbm_overlay import NUMPAD, ROWS

    names = {name for row in (*ROWS, *NUMPAD) for name, _units in row if name}
    assert {"ESC", "F12", "Q", "A", "Z", "SPACE", "ENTER", "UP", "NUM0", "NUM9"} <= names
    root = tk_root()
    try:
        overlay = KeyboardMouseOverlay(root)
        assert overlay.WIDTH <= 400 and overlay.HEIGHT <= 168
        overlay.render(KbmState(keys=frozenset({"F5", "NUM1"})))
        lit = [
            overlay.canvas.itemcget(item, "fill")
            for item in overlay.canvas.find_all()
            if overlay.canvas.type(item) == "rectangle" and overlay.canvas.itemcget(item, "fill") == ACTIVE
        ]
        assert len(lit) >= 2
    finally:
        root.destroy()


def test_the_overlay_reads_a_plain_state_object():
    root = tk_root()
    try:
        overlay = KeyboardMouseOverlay(root)
        overlay.render(SimpleNamespace(keys=frozenset({"A"}), mouse=frozenset(), dx=0, dy=0))
        assert overlay.last[0] == frozenset({"A"})
    finally:
        root.destroy()
