"""Player-facing layouts are independent of the game-facing adapter."""

import ctypes as ct
from ctypes import wintypes as wt

LAYOUTS = {"dualsense", "xbox", "generic"}
SONY_DUALSENSE = {0x0CE6, 0x0DF2}
XBOX_MODELS = {0x02D1, 0x02DD, 0x02E0, 0x02EA, 0x02FD, 0x0B00, 0x0B12, 0x0B13, 0x0B20, 0x0B22}


def resolve_layout(devices, override=None):
    if override in LAYOUTS:
        return override
    families = set()
    for vendor, model in devices:
        if vendor == 0x054C and model in SONY_DUALSENSE:
            families.add("dualsense")
        elif vendor == 0x045E and model in XBOX_MODELS:
            families.add("xbox")
        elif (vendor, model) != (0x045E, 0x028E):
            # Unknown pads (including Mad Catz) are not exact layout matches.
            # 045e:028e is ambiguous with the virtual X360 output; ignore it.
            families.add("generic")
    return next(iter(families)) if len(families) == 1 else "generic"


class RawDevice(ct.Structure):
    _fields_ = [("handle", wt.HANDLE), ("kind", wt.DWORD)]


class HidInfo(ct.Structure):
    _fields_ = [
        ("vendor", wt.DWORD),
        ("product", wt.DWORD),
        ("version", wt.DWORD),
        ("usage_page", wt.USHORT),
        ("usage", wt.USHORT),
    ]


class InfoUnion(ct.Union):
    _fields_ = [("hid", HidInfo), ("other", wt.DWORD * 6)]


class DeviceInfo(ct.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("size", wt.DWORD), ("kind", wt.DWORD), ("data", InfoUnion)]


def attached_gamepad_handles():
    """Read only vendor/product for local gamepad/joystick interfaces. No input capture."""
    u = ct.WinDLL("user32", use_last_error=True)
    u.GetRawInputDeviceList.argtypes = (ct.POINTER(RawDevice), ct.POINTER(wt.UINT), wt.UINT)
    u.GetRawInputDeviceList.restype = wt.UINT
    u.GetRawInputDeviceInfoW.argtypes = (wt.HANDLE, wt.UINT, ct.c_void_p, ct.POINTER(wt.UINT))
    u.GetRawInputDeviceInfoW.restype = wt.UINT
    for _ in range(2):
        count = wt.UINT()
        if u.GetRawInputDeviceList(None, ct.byref(count), ct.sizeof(RawDevice)) or not 0 < count.value <= 4096:
            return ()
        entries = (RawDevice * count.value)()
        found = u.GetRawInputDeviceList(entries, ct.byref(count), ct.sizeof(RawDevice))
        if found == 0xFFFFFFFF or found > len(entries):
            continue
        result = set()
        for entry in entries[:found]:
            if entry.kind != 2 or not entry.handle:
                continue
            data = DeviceInfo()
            data.size = ct.sizeof(data)
            size = wt.UINT(data.size)
            if u.GetRawInputDeviceInfoW(entry.handle, 0x2000000B, ct.byref(data), ct.byref(size)) == 0xFFFFFFFF:
                continue
            if data.kind == 2 and data.hid.usage_page == 1 and data.hid.usage in (4, 5, 8):
                result.add((entry.handle, data.hid.vendor, data.hid.product))
        return tuple(sorted(result))
    return ()


def attached_gamepads():
    return tuple(sorted({(v, p) for _, v, p in attached_gamepad_handles()}))
