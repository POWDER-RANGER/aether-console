"""The touchpad overlay draws a finger and a trace. SYNTHETIC canvas."""

import sys
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from touch_overlay import ACTIVE, TouchpadOverlay, pad_xy  # noqa: E402


def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    return root


def test_pad_xy_maps_the_touch_surface_onto_the_overlay():
    assert pad_xy(None) is None
    left, top = pad_xy((0, 0))
    right, bottom = pad_xy((1919, 1079))
    assert left < right and top < bottom


def test_a_finger_lights_the_overlay():
    root = tk_root()
    try:
        overlay = TouchpadOverlay(root)
        overlay.render((960, 540), pressed=True, driving=True)
        fills = {
            overlay.canvas.itemcget(item, "fill")
            for item in overlay.canvas.find_all()
            if overlay.canvas.type(item) in {"oval", "polygon"}
        }
        assert ACTIVE in fills
        assert overlay.trace == [(960, 540)]
    finally:
        root.destroy()
