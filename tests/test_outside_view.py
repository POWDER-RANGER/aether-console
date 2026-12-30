"""Docking from outside, on a real window owned by another process. SYNTHETIC window, no launcher or game.

The window opens off screen, so nothing shows on the player's display.
"""

import subprocess
import sys
import time
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("Win32 windows only", allow_module_level=True)

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import outside_view  # noqa: E402
import play_mode  # noqa: E402
from game_catalog import GameCard  # noqa: E402
from native_view import GWL_STYLE, bounds, user  # noqa: E402
from store_dock import pick_window  # noqa: E402

START = (-4000, -3000, 516, 339)
ROOM = (-5000, -3000, 900, 600)  # Windows caps a window at the desktop, 1024 x 768 on the test runner
FRAMED, FIXED, BARE = 0x10CF0000, 0x10CA0000, 0x80000000  # BARE is never shown: it covers the screen
EXSTYLE, IS_TOPMOST = -20, 0x8
PREVIOUS = 3  # GetWindow: the next one up in the stacking order

CHILD = """
import ctypes as ct, sys
from ctypes import wintypes as wt
u, k = ct.WinDLL("user32"), ct.WinDLL("kernel32")
u.CreateWindowExW.restype = wt.HWND
u.CreateWindowExW.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, *[ct.c_int] * 4, wt.HWND, wt.HMENU,
                              wt.HINSTANCE, ct.c_void_p)
style, box = int(sys.argv[2]), [int(v) for v in sys.argv[3:7]]
hwnd = u.CreateWindowExW(0x08000000, "STATIC", "aether stand-in", style, *box, None, None, None, None)
exe = ct.create_unicode_buffer(1024)
k.GetModuleFileNameW(None, exe, 1024)
with open(sys.argv[1] + ".part", "w", encoding="utf-8") as f:
    f.write(f"{hwnd}\\n{exe.value}")
import os
os.replace(sys.argv[1] + ".part", sys.argv[1])
message = wt.MSG()
while u.GetMessageW(ct.byref(message), None, 0, 0) > 0:
    u.DispatchMessageW(ct.byref(message))
"""


@pytest.fixture
def stand_in(tmp_path):
    started = []

    def start(style=FRAMED, box=START, extra=()):
        program = Path(sys.executable).with_name("pythonw.exe")  # not the test's own program
        script, note = tmp_path / "child.py", tmp_path / f"window{len(started)}.txt"
        script.write_text(CHILD, encoding="utf-8")
        started.append(subprocess.Popen([str(program), str(script), str(note), str(style), *map(str, box), *extra]))
        until(note.exists)
        hwnd, exe = note.read_text(encoding="utf-8").splitlines()
        return int(hwnd), Path(exe), started[-1]

    yield start
    for process in started:
        process.terminate()
        process.wait(5)


def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def docked(monkeypatch, hwnd, front=77, **kw):
    """A view whose console is window 77, which is in front unless said otherwise."""

    class User:
        def __getattr__(self, name):
            return getattr(user, name)

        def GetAncestor(self, *_):
            return 77

        def GetForegroundWindow(self):
            return state["front"]

    state = {"front": front}
    monkeypatch.setattr(outside_view, "user", User())
    return outside_view.OutsideView(hwnd, 77, **kw), state


def settle(view, room=ROOM):
    def still():
        before = bounds(view.hwnd)
        assert view.place(*room)
        time.sleep(0.05)
        return before == bounds(view.hwnd)

    until(still)
    return bounds(view.hwnd)


def topmost(hwnd):
    return bool(user.GetWindowLongW(hwnd, EXSTYLE) & IS_TOPMOST)


def is_above(upper, lower):
    while lower := user.GetWindow(lower, PREVIOUS):
        if lower == upper:
            return True
    return False


def test_the_window_is_found_by_its_program(stand_in):
    hwnd, exe, _ = stand_in()
    card = GameCard("x", "Synthetic", "Shop", True, "", window_exe=exe, anti_cheat=True)
    found = pick_window(outside_view.scan(), card)
    assert found.hwnd == hwnd and found.size == START[2:] and not found.minimized
    other = GameCard("y", "Synthetic", "Shop", True, "", window_exe=exe.with_name("other.exe"))
    assert pick_window(outside_view.scan(), other) is None
    assert exe.name.casefold() in outside_view.running({exe.name.casefold(), "no-such-program.exe"})


def test_the_start_switches_are_read_from_windows_and_the_rest_of_the_line_is_not_kept(stand_in, monkeypatch):
    monkeypatch.setattr(play_mode, "anti_cheat_running", lambda: False)
    plain, _, _ = stand_in()
    offline, _, _ = stand_in(extra=["-Rlbot", "-AUTH_PASSWORD=synthetic"])
    wanted = ("-noeac", "-rlbot")
    assert outside_view.read_start(plain, wanted) == play_mode.Start(False, frozenset())
    assert outside_view.read_start(offline, wanted) == play_mode.Start(False, frozenset({"-rlbot"}))
    assert play_mode.command_line(0) is None


def test_the_anti_cheat_check_answers_on_this_windows():
    assert play_mode.anti_cheat_running() in (True, False)


def test_docking_moves_the_window_but_never_restyles_or_adopts_it(stand_in, monkeypatch):
    hwnd, _, _ = stand_in()
    style, parent = user.GetWindowLongW(hwnd, GWL_STYLE), user.GetParent(hwnd)
    view, state = docked(monkeypatch, hwnd)
    x, y, width, height = settle(view)
    assert ROOM[0] <= x and ROOM[1] <= y and x + width <= ROOM[0] + ROOM[2] and y + height <= ROOM[1] + ROOM[3]
    assert width == ROOM[2] or height == ROOM[3]  # as large as its shape allows
    until(lambda: topmost(hwnd))
    assert user.GetWindowLongW(hwnd, GWL_STYLE) == style and user.GetParent(hwnd) == parent
    state["front"], _, _ = stand_in()  # another program comes forward
    assert view.place(*ROOM)
    until(lambda: not topmost(hwnd) and is_above(state["front"], hwnd))
    view.detach()
    until(lambda: bounds(hwnd) == START)
    assert user.GetWindowLongW(hwnd, GWL_STYLE) == style and not topmost(hwnd)


def test_a_program_that_closes_while_the_window_goes_behind_it_is_no_error(stand_in, monkeypatch):
    hwnd, _, _ = stand_in()
    other, _, process = stand_in()
    view, state = docked(monkeypatch, hwnd)
    settle(view)
    until(lambda: topmost(hwnd))
    process.terminate()
    process.wait(5)
    until(lambda: not user.IsWindow(other))
    state["front"] = other
    assert view.place(*ROOM)
    until(lambda: not topmost(hwnd))


def test_the_launcher_fills_the_viewport(stand_in, monkeypatch):
    hwnd, _, _ = stand_in()
    view, _ = docked(monkeypatch, hwnd, fill=True)
    assert settle(view) == ROOM


def test_a_window_that_cannot_be_resized_is_centered_at_its_own_size(stand_in, monkeypatch):
    hwnd, _, _ = stand_in(FIXED)
    view, _ = docked(monkeypatch, hwnd)
    x, y, width, height = settle(view)
    assert (width, height) == START[2:]
    assert (x, y) == (ROOM[0] + (ROOM[2] - width) // 2, ROOM[1] + (ROOM[3] - height) // 2)
    assert not view.place(0, 0, 400, 300)  # smaller than the window


def test_hiding_minimizes_and_the_window_is_still_found_and_comes_back(stand_in, monkeypatch):
    hwnd, exe, _ = stand_in()
    card = GameCard("x", "Synthetic", "Shop", True, "", window_exe=exe)
    view, _ = docked(monkeypatch, hwnd)
    box = settle(view)
    view.hide()
    until(lambda: user.IsIconic(hwnd))
    found = pick_window(outside_view.scan(), card)
    assert found.hwnd == hwnd and found.minimized and user.IsWindowVisible(hwnd)
    assert settle(view) == box and not user.IsIconic(hwnd)
    view.hide()
    until(lambda: user.IsIconic(hwnd))
    view.detach()  # let go while minimized: it must return to where the player had it
    assert outside_view.restored_bounds(hwnd)[2:] == START[2:]


def test_full_screen_is_recognized(stand_in):
    screen = user.GetSystemMetrics(0), user.GetSystemMetrics(1)
    framed, _, _ = stand_in()
    assert not outside_view.fills_monitor(framed)
    bare, _, _ = stand_in(BARE, (0, 0, *screen))
    assert outside_view.fills_monitor(bare)


def test_a_window_that_closed_is_let_go_quietly(stand_in, monkeypatch):
    hwnd, _, process = stand_in()
    view, _ = docked(monkeypatch, hwnd)
    settle(view)
    process.terminate()
    process.wait(5)
    until(lambda: not user.IsWindow(hwnd))
    view.hide()
    view.detach()


def test_it_makes_no_request_beyond_moving_stacking_and_minimizing():
    """The anti-cheat rule in one place: these calls must not appear in the module that touches a guarded window."""
    source = (SCRIPTS / "outside_view.py").read_text(encoding="utf-8")
    for call in (
        "SetWindowLong",
        "SetParent",
        "AttachThreadInput",
        "SetWindowsHookEx",
        "OpenProcess",
        "ReadProcessMemory",
        "WriteProcessMemory",
        "SendInput",
        "PostMessage",
        "SendMessage",
        "cmdline",
    ):
        assert call not in source


def test_the_mode_check_asks_windows_and_opens_nothing_for_reading():
    source = (SCRIPTS / "play_mode.py").read_text(encoding="utf-8")
    assert "ReadProcessMemory" not in source and ".cmdline" not in source and "QUERY_LIMITED = 0x1000" in source
