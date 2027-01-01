"""Touchpad-to-cursor mapping, tap-to-click, and the corner-hold handover. SYNTHETIC reports, no pad."""

import sys
from pathlib import Path
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pad_gestures import dualsense_touch  # noqa: E402
from touch_pointer import cursor_delta, in_handover_corner, tap_is_click  # noqa: E402


def usb_touch(x, y, down=True):
    report = bytearray(64)
    report[0] = 0x01
    report[33] = 0x00 if down else 0x80
    report[34] = x & 0xFF
    report[35] = ((x >> 8) & 0x0F) | ((y & 0x0F) << 4)
    report[36] = (y >> 4) & 0xFF
    return bytes(report)


def bt_full_touch(x, y, down=True):
    report = bytearray(78)
    report[0] = 0x31
    report[34] = 0x00 if down else 0x80
    report[35] = x & 0xFF
    report[36] = ((x >> 8) & 0x0F) | ((y & 0x0F) << 4)
    report[37] = (y >> 4) & 0xFF
    report[-4:] = crc32(b"\xa1" + report[:-4]).to_bytes(4, "little")
    return bytes(report)


def test_full_usb_and_bluetooth_reports_carry_the_finger():
    assert dualsense_touch(usb_touch(100, 200)) == (100, 200)
    assert dualsense_touch(bt_full_touch(400, 50)) == (400, 50)
    assert dualsense_touch(usb_touch(100, 200, down=False)) is None


def test_a_short_bluetooth_report_still_has_no_finger():
    short = bytes([1, 128, 128, 128, 128, 8, 0, 0, 0, 0]).ljust(78, b"\0")
    assert dualsense_touch(short) is None


def test_finger_motion_maps_to_a_cursor_delta_and_a_new_finger_does_not_jump():
    assert cursor_delta((100, 100), (110, 90)) == (12, -12)
    assert cursor_delta((100, 100), (100, 100)) == (0, 0)
    assert cursor_delta((10, 10), (500, 10)) is None  # more than 400: a new finger
    assert cursor_delta(None, (10, 10)) is None


def test_a_short_press_is_a_click_and_a_long_press_is_not():
    assert tap_is_click(1.0, 1.3)
    assert not tap_is_click(1.0, 2.0)
    assert not tap_is_click(None, 1.0)


def test_the_top_right_corner_hold_is_still_the_handover_region():
    assert in_handover_corner(True, (1600, 200))
    assert not in_handover_corner(True, (200, 200))
    assert not in_handover_corner(False, (1600, 200))
    assert not in_handover_corner(True, None)
