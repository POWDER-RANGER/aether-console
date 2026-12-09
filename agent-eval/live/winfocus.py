"""Foreground helpers for unattended Windows runs (no injection, no hooks).

`bring_to_front` attaches to the current foreground thread's input queue for the duration of one
SetForegroundWindow call, the documented way for a background tool to hand focus to a window it owns or
targets. It returns whether Windows actually made the window foreground; callers must check it.
"""

import ctypes as c
import time
from ctypes import wintypes as w

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32", use_last_error=True)
u.GetForegroundWindow.restype = w.HWND
u.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
u.GetWindowThreadProcessId.restype = w.DWORD
u.AttachThreadInput.argtypes = (w.DWORD, w.DWORD, w.BOOL)
u.SetForegroundWindow.argtypes = (w.HWND,)
u.BringWindowToTop.argtypes = (w.HWND,)
u.ShowWindow.argtypes = (w.HWND, c.c_int)
u.IsIconic.argtypes = (w.HWND,)
u.FindWindowW.argtypes = (w.LPCWSTR, w.LPCWSTR)
u.FindWindowW.restype = w.HWND
u.GetAncestor.argtypes = (w.HWND, w.UINT)
u.GetAncestor.restype = w.HWND


def foreground():
    return u.GetForegroundWindow() or 0


SHELL_OVERLAYS = {"searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe"}


def _foreground_process():
    fg = u.GetForegroundWindow()
    if not fg:
        return None
    pid = w.DWORD()
    u.GetWindowThreadProcessId(fg, c.byref(pid))
    try:
        import psutil

        return psutil.Process(pid.value).name().lower()
    except Exception:
        return None


def close_shell_overlay():
    """If the Start/Search panel holds the foreground, one Escape closes it. Nothing else is ever sent."""
    if _foreground_process() not in SHELL_OVERLAYS:
        return False
    for flags in (0, 2):
        u.keybd_event(0x1B, 0x01, flags, 0)
        time.sleep(0.03)
    time.sleep(0.4)
    return True


def bring_to_front(hwnd, timeout_s=1.5):
    hwnd = w.HWND(hwnd)
    close_shell_overlay()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        fg = u.GetForegroundWindow()
        if fg and int(fg) == int(hwnd.value):
            return True
        me = k.GetCurrentThreadId()
        other = u.GetWindowThreadProcessId(fg, None) if fg else 0
        target = u.GetWindowThreadProcessId(hwnd, None)
        attached = []
        for t in {other, target} - {0, me}:
            if u.AttachThreadInput(me, t, True):
                attached.append(t)
        try:
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
        finally:
            for t in attached:
                u.AttachThreadInput(me, t, False)
        time.sleep(0.05)
    fg = u.GetForegroundWindow()
    return bool(fg) and int(fg) == int(hwnd.value)
