"""F11 must keep the console's window: the docked game and the controller listener are tied to its handle.

The window here is a plain hidden one, so nothing shows on the player's screen. No Tk: a Tk root collected on another
test's thread aborts the whole interpreter.
"""

import ctypes as ct
import sys
from ctypes import wintypes as wt
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("Win32 windows only", allow_module_level=True)

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import native_view  # noqa: E402

CAPTION_AND_FRAME = 0x00C00000 | 0x00040000


@pytest.fixture
def hidden_window():
    u = ct.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.restype = wt.HWND
    u.CreateWindowExW.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, *[ct.c_int] * 4, wt.HWND, wt.HMENU,
                                  wt.HINSTANCE, ct.c_void_p)  # fmt: skip
    u.DestroyWindow.argtypes = (wt.HWND,)
    hwnd = u.CreateWindowExW(0, "STATIC", "aether test", 0x00CF0000, 40, 40, 640, 480, None, None, None, None)
    assert hwnd, ct.WinError(ct.get_last_error())
    yield hwnd
    u.DestroyWindow(hwnd)


def test_full_screen_restyles_the_same_window_and_puts_it_back(hidden_window):
    user = native_view.user
    before, style = native_view.bounds(hidden_window), user.GetWindowLongW(hidden_window, native_view.GWL_STYLE)
    full = native_view.FullScreen(hidden_window)
    full.toggle()
    assert full.on
    assert not user.GetWindowLongW(hidden_window, native_view.GWL_STYLE) & CAPTION_AND_FRAME
    assert native_view.bounds(hidden_window)[2] > before[2]
    assert not user.IsWindowVisible(hidden_window)
    full.toggle()
    assert not full.on
    assert native_view.bounds(hidden_window) == before
    assert user.GetWindowLongW(hidden_window, native_view.GWL_STYLE) == style


def test_the_console_never_uses_tks_own_full_screen():
    """Tk's version replaces the window, which is what left the game detached."""
    assert '"-fullscreen"' not in (SCRIPTS / "ranger_console.py").read_text(encoding="utf-8")


def test_a_docked_window_waits_while_no_window_is_in_front(monkeypatch):
    """Ctrl+Alt+Del: Windows reports no foreground window, and nothing may be moved."""
    moved = []

    class User:
        def GetForegroundWindow(self):
            return 0

        def SetWindowPos(self, *args):
            moved.append(args)
            return True

    monkeypatch.setattr(native_view, "user", User())
    view = native_view.DockedView.__new__(native_view.DockedView)
    view.hwnd, view.host, view.size, view.proxies = 1, 2, (640, 480), {}
    view.place(0, 0)
    assert not moved


def test_a_docked_window_is_placed_on_the_console_and_not_left_on_top(monkeypatch):
    """HWND_TOPMOST (-1) is what left the game covering the screen. The dock sits it on the console instead."""
    moved = []

    class User:
        def GetForegroundWindow(self):
            return 2

        def IsIconic(self, hwnd):
            return False

        def GetWindowLongW(self, hwnd, index):
            return 0

        def GetWindowThreadProcessId(self, hwnd, pid):
            return 1

        def GetWindow(self, hwnd, cmd):
            return 9

        def SetWindowPos(self, *args):
            moved.append(args)
            return True

    monkeypatch.setattr(native_view, "user", User())
    monkeypatch.setattr(native_view, "proxy_windows", lambda hwnd: [])
    view = native_view.DockedView.__new__(native_view.DockedView)
    view.hwnd, view.host, view.size, view.proxies = 1, 2, (640, 480), {}
    view.has_focus = lambda: False
    view.place(10, 20, 640, 480)
    assert moved
    assert moved[0][1] == 9
    assert -1 not in {call[1] for call in moved}
    assert moved[0][2:6] == (10, 20, 640, 480)
