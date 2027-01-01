"""Keyboard and mouse readings for the console. SYNTHETIC: injected key and cursor readers, no Windows device."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import raw_kbm  # noqa: E402


def reader(down, point):
    held = set(down)
    return raw_kbm.PhysicalKeyboardMouse(
        key_state=lambda vk: vk in held,
        cursor=lambda: point[0],
        clock=lambda: 10.0,
    )


def test_a_quiet_keyboard_and_mouse_are_not_deliberate():
    kbm = reader((), [(100, 100)])
    state = kbm.read()
    assert not state.deliberate and state.keys == frozenset() and state.mouse == frozenset()
    assert state.frame().buttons == frozenset() and state.frame().lx == 0


def test_pressed_keys_and_mouse_buttons_light_and_map_to_a_pad_frame():
    # W, E, Shift, left mouse: forward, confirm-west, crouch-north, south from the click
    down = {raw_kbm._vk("W"), raw_kbm._vk("E"), raw_kbm._vk("SHIFT"), raw_kbm.MOUSE_BUTTONS["LEFT"]}
    kbm = reader(down, [(40, 50)])
    state = kbm.read()
    assert state.deliberate
    assert state.keys == {"W", "E", "SHIFT"} and state.mouse == {"LEFT"}
    frame = state.frame()
    assert frame.ly == 1.0 and frame.buttons == {"WEST", "NORTH", "SOUTH"}


def test_full_keyboard_keys_are_read():
    down = {raw_kbm._vk("F5"), raw_kbm._vk("GRAVE"), raw_kbm._vk("NUM1")}
    state = reader(down, [(0, 0)]).read()
    assert state.keys == {"F5", "GRAVE", "NUM1"}


def test_mouse_motion_counts_as_deliberate_after_the_first_sample():
    point = [(10, 10)]
    kbm = reader((), point)
    assert not kbm.read().deliberate
    point[0] = (30, 10)
    state = kbm.read()
    assert state.moved and state.dx == 20 and state.deliberate
