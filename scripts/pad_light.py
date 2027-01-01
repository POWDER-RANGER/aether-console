"""DualSense lightbar colour. A failed write leaves the pad as it was.

USB uses output report 0x02. Bluetooth uses 0x31 with a CRC seeded by 0xA2.
Nothing here reads buttons or sends game input.
"""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from zlib import crc32

# Common output block, offsets from the ds5-native protocol notes.
LIGHTBAR = 44
FLAG1_LIGHTBAR = 0x04
FLAG2_SETUP = 0x02
LIGHT_OUT = 0x02

HOOKED = (0, 70, 220)
UNHOOKED = (0, 170, 70)
AI = (200, 36, 36)


def usb_report(rgb, release=False):
    report = bytearray(48)
    report[0] = 0x02
    if release:
        report[2] = 0x08  # release LEDs
        report[39] = FLAG2_SETUP
        report[42] = LIGHT_OUT
    else:
        report[2] = FLAG1_LIGHTBAR
        report[1 + LIGHTBAR : 4 + LIGHTBAR] = bytes(rgb)
    return bytes(report)


def bluetooth_report(rgb, sequence=0, release=False):
    report = bytearray(78)
    report[0] = 0x31
    report[1] = (sequence & 0x0F) << 4
    report[2] = 0x10
    if release:
        report[4] = 0x08
        report[41] = FLAG2_SETUP
        report[44] = LIGHT_OUT
    else:
        report[4] = FLAG1_LIGHTBAR
        report[3 + LIGHTBAR : 6 + LIGHTBAR] = bytes(rgb)
    crc = crc32(b"\xa2" + report[:-4]) & 0xFFFFFFFF
    report[-4:] = crc.to_bytes(4, "little")
    return bytes(report)


def bluetooth_path(path):
    text = (path or "").upper()
    return "BTHENUM" in text or "{00001124-" in text


def set_lightbar(handle, rgb, sequence=0):
    """Write the colour. Returns False and changes nothing the caller depends on when the pad will not take it."""
    from raw_pad import device_path

    path = device_path(handle)
    if not path:
        return False
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    device = kernel.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
    if device in (0, wt.HANDLE(-1).value, 0xFFFFFFFF):
        return False
    try:
        report = bluetooth_report(rgb, sequence) if bluetooth_path(path) else usb_report(rgb)
        written = wt.DWORD()
        kernel.WriteFile.argtypes = (wt.HANDLE, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p)
        kernel.WriteFile.restype = wt.BOOL
        buf = (ct.c_ubyte * len(report)).from_buffer_copy(report)
        return bool(kernel.WriteFile(device, buf, len(report), ct.byref(written), None))
    except OSError:
        return False
    finally:
        kernel.CloseHandle(device)
