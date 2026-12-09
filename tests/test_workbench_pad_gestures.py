from pathlib import Path
import sys
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from controller_profiles import resolve_layout
from pad_gestures import PadGestures, dualsense_buttons


def repeat(gestures, first, last, *, player, touch=True, ps=False):
    return [event for tick in range(first, last + 1) for event in
            gestures.sample(tick / 10, touch, ps, player)]


def test_physical_dualsense_not_replaced_by_virtual_xbox():
    assert resolve_layout([(0x054C, 0x0CE6), (0x045E, 0x028E)]) == "dualsense"
    assert resolve_layout([(0x045E, 0x028E)]) == "generic"
    assert resolve_layout([(0x0738, 0x1234)]) == "generic"


def test_only_full_usb_and_valid_full_bluetooth_reports_are_decoded():
    usb = bytearray(64)
    usb[0], usb[10] = 1, 3
    assert dualsense_buttons(usb) == (True, True)
    assert dualsense_buttons(usb[:10]) is None
    bt = bytearray(78)
    bt[0], bt[11] = 49, 2
    bt[-4:] = crc32(b"\xa1" + bt[:-4]).to_bytes(4, "little")
    assert dualsense_buttons(bt) == (True, False)
    bt[12] = 9
    assert dualsense_buttons(bt) is None


def test_exact_three_and_five_second_holds_need_separate_presses():
    g = PadGestures()
    g.sample(0, False, False, False)
    assert repeat(g, 1, 30, player=False) == []
    assert repeat(g, 31, 31, player=False) == ["take_control"]
    assert repeat(g, 32, 100, player=True) == []
    g.sample(10.1, False, False, True)
    assert repeat(g, 102, 151, player=True) == []
    assert repeat(g, 152, 152, player=True) == ["hand_back"]


def test_early_release_focus_loss_or_report_gap_never_fires():
    g = PadGestures()
    g.sample(0, False, False, True)
    assert repeat(g, 1, 15, player=True) == []
    g.sample(1.6, False, False, True)
    assert repeat(g, 17, 40, player=True) == []
    assert repeat(g, 55, 120, player=True) == []
    g.sample(12.1, False, False, True, active=False)
    assert repeat(g, 122, 190, player=True) == []


def test_ps_button_asks_without_requesting_a_handoff():
    g = PadGestures()
    g.sample(0, False, False, True)
    assert repeat(g, 1, 45, player=True, touch=False, ps=True) == ["ask"]
    g.sample(4.6, False, False, True)
    assert repeat(g, 47, 120, player=True, touch=True, ps=True) == []
