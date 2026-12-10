import ctypes as c
from ctypes import wintypes as w
from pathlib import Path

import psutil

u = c.windll.user32
u.SetProcessDPIAware()
u.GetForegroundWindow.restype = w.HWND
u.GetAncestor.argtypes = (w.HWND, w.UINT)
u.GetAncestor.restype = w.HWND
u.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
EXPECTED = Path.home() / "Aether" / "mgs-story-windowed" / "mgsi.exe"


def pid(h):
    x = w.DWORD()
    u.GetWindowThreadProcessId(h, c.byref(x))
    return x.value


def exact(h):
    try:
        return bool(h) and Path(psutil.Process(pid(h)).exe()).resolve() == EXPECTED.resolve()
    except psutil.Error:
        return False


def title(h):
    b = c.create_unicode_buffer(200)
    u.GetWindowTextW(h, b, 200)
    return b.value


def windows():
    out = []
    cb = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    @cb
    def f(h, _):
        if exact(h):
            out.append((h, title(h), bool(u.IsWindowVisible(h)), bool(u.IsIconic(h))))
        return True

    u.EnumWindows(f, 0)
    return out


if __name__ == "__main__":
    print(windows(), "foreground game?", exact(u.GetForegroundWindow()))
