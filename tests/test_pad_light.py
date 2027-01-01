"""DualSense lightbar reports. SYNTHETIC bytes, no controller."""

import sys
from pathlib import Path
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pad_light  # noqa: E402


def test_usb_report_sets_only_the_lightbar_colour():
    report = pad_light.usb_report((0, 70, 220))
    assert len(report) == 48 and report[0] == 0x02
    assert report[2] == pad_light.FLAG1_LIGHTBAR
    assert report[45:48] == bytes((0, 70, 220))


def test_bluetooth_report_carries_the_output_crc():
    report = pad_light.bluetooth_report((200, 36, 36), sequence=3)
    assert len(report) == 78 and report[0] == 0x31 and report[2] == 0x10
    assert report[1] == 3 << 4
    assert report[47:50] == bytes((200, 36, 36))
    assert int.from_bytes(report[-4:], "little") == crc32(b"\xa2" + report[:-4]) & 0xFFFFFFFF


def test_a_bluetooth_path_is_told_from_usb():
    assert pad_light.bluetooth_path(r"\\?\hid#bthenum#dev")
    assert not pad_light.bluetooth_path(r"\\?\hid#vid_054c&pid_0ce6")
