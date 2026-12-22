"""Read button gestures via Windows Raw Input without suppressing real input."""

import ctypes as ct
import struct
import time
from collections import deque
from ctypes import wintypes as wt

from controller_profiles import SONY_DUALSENSE, attached_gamepad_handles
from pad_gestures import dualsense_buttons, dualsense_gamepad_frame, dualsense_touch

from aether.control.intent import GamepadFrame

WM_INPUT, WM_INPUT_DEVICE_CHANGE = 0x00FF, 0x00FE


class Registration(ct.Structure):
    _fields_ = [("page", wt.USHORT), ("usage", wt.USHORT), ("flags", wt.DWORD), ("target", wt.HWND)]


class Header(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("size", wt.DWORD), ("device", wt.HANDLE), ("param", wt.WPARAM)]


WndProc = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class PhysicalPad:
    def __init__(self, hwnd):
        self.u = u = ct.WinDLL("user32", use_last_error=True)
        self.hwnd = hwnd
        self.samples = deque(maxlen=384)
        self.ready = False
        self.enumeration_dirty = True
        self.handle = None
        self.handles = frozenset()
        self.point = None
        self.heard = None  # when a report was last decoded: being listed by Windows is not the same as sending
        self.frame = GamepadFrame.neutral()
        u.RegisterRawInputDevices.argtypes = (ct.POINTER(Registration), wt.UINT, wt.UINT)
        u.RegisterRawInputDevices.restype = wt.BOOL
        u.GetRawInputData.argtypes = (wt.HANDLE, wt.UINT, ct.c_void_p, ct.POINTER(wt.UINT), wt.UINT)
        u.GetRawInputData.restype = wt.UINT
        u.SetWindowLongPtrW.argtypes = (wt.HWND, ct.c_int, ct.c_void_p)
        u.SetWindowLongPtrW.restype = ct.c_void_p
        u.CallWindowProcW.argtypes = (ct.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        u.CallWindowProcW.restype = ct.c_ssize_t
        self.wndproc = WndProc(self._message)
        self.old = u.SetWindowLongPtrW(hwnd, -4, ct.cast(self.wndproc, ct.c_void_p))
        if not self.old:
            raise ct.WinError(ct.get_last_error())
        try:
            self._register(0x2100, hwnd)
            self.ready = True
            self.refresh()
        except Exception:
            self.close()
            raise

    def _register(self, flags, hwnd):
        items = (Registration * 2)(Registration(1, 4, flags, hwnd), Registration(1, 5, flags, hwnd))
        if not self.u.RegisterRawInputDevices(items, len(items), ct.sizeof(Registration)):
            raise ct.WinError(ct.get_last_error())

    def refresh(self):
        if not self.enumeration_dirty:
            return False
        ids = {h for h, v, p in attached_gamepad_handles() if v == 0x054C and p in SONY_DUALSENSE}
        # USB and Bluetooth can both be listed at once; follow whichever one is sending reports.
        self.handles = frozenset(ids)
        self.handle = next(iter(ids), None)
        self.samples.clear()
        self.frame = GamepadFrame.neutral()
        self.enumeration_dirty = False
        return True

    def read(self):
        """Latest physical state for PlayerInputLoop; None means the pad is disconnected/ambiguous."""
        return self.frame if self.handle else None

    def _message(self, hwnd, message, wp, lp):
        if message == WM_INPUT_DEVICE_CHANGE:
            self.handle = None
            self.enumeration_dirty = True
            self.samples.clear()
            self.frame = GamepadFrame.neutral()
        elif message == WM_INPUT and self.handle:
            try:
                self._input(lp)
            except (ValueError, OverflowError, OSError, struct.error):
                self.samples.clear()
                self.enumeration_dirty = True
        return self.u.CallWindowProcW(self.old, hwnd, message, wp, lp)

    def _input(self, raw):
        header = Header()
        header_size = ct.sizeof(header)
        length = wt.UINT(header_size)
        if self.u.GetRawInputData(raw, 0x10000005, ct.byref(header), ct.byref(length), header_size) != header_size:
            return
        if header.kind != 2 or header.device not in self.handles or not header_size + 8 <= header.size <= 4096:
            return
        length = wt.UINT(header.size)
        data = ct.create_string_buffer(header.size)
        if self.u.GetRawInputData(raw, 0x10000003, data, ct.byref(length), header_size) != header.size:
            return
        size, count = struct.unpack_from("<II", data.raw, header_size)
        start = header_size + 8
        if size not in (10, 64, 78) or not 0 < count <= 32 or start + size * count > length.value:
            return
        self.handle = header.device
        now = time.monotonic()
        for i in range(count):
            report = data.raw[start + i * size : start + (i + 1) * size]
            buttons = dualsense_buttons(report)
            frame = dualsense_gamepad_frame(report)
            if buttons is not None and frame is not None:
                self.frame = frame
                self.heard = now
                self.point = dualsense_touch(report)
                self.samples.append((now, *buttons))

    def close(self):
        try:
            if self.ready:
                self._register(1, None)  # unregister both usages
        finally:
            self.ready = False
            if self.old:
                self.u.SetWindowLongPtrW(self.hwnd, -4, self.old)
                self.old = None
