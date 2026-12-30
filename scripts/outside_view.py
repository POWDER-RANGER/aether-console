"""Dock a window that must not be tampered with: move, stack and minimize it, and nothing else.

These are the requests any window manager makes. The window keeps its own frame, style, parent and input queue, no
handle to its process is opened for reading or writing, and nothing is hooked, injected or hidden.
"""

from ctypes import POINTER, WINFUNCTYPE, Structure, WinError, byref, get_last_error, sizeof
from ctypes.wintypes import BOOL, DWORD, HWND, INT, LPARAM, POINT, RECT, UINT

import live_state
import play_mode
import psutil
from native_view import GWL_STYLE, MonitorInfo, bounds, client_size, process_of, user
from store_dock import MIN_WINDOW, Window, fit_box

NO_SIZE, NO_MOVE, NO_Z_ORDER, NO_ACTIVATE, ASYNC = 0x0001, 0x0002, 0x0004, 0x0010, 0x4000
TOPMOST, NOT_TOPMOST = -1, -2
SHOW_NO_ACTIVATE, MINIMIZE, SHOW_MINIMIZED_NO_ACTIVATE = 4, 6, 7
CAPTION, SIZE_FRAME = 0x00C00000, 0x00040000
GIVE_UP_AFTER = 5  # ticks a window may refuse a new size before it is left at its own


class Placement(Structure):
    _fields_ = [("length", UINT), ("flags", UINT), ("show", UINT), ("min", POINT), ("max", POINT), ("normal", RECT)]


for name, args, result in [
    ("GetWindowPlacement", (HWND, POINTER(Placement)), BOOL),
    ("SetWindowPlacement", (HWND, POINTER(Placement)), BOOL),
    ("ShowWindowAsync", (HWND, INT), BOOL),
    ("IsIconic", (HWND,), BOOL),
    ("MonitorFromWindow", (HWND, DWORD), HWND),
    ("GetMonitorInfoW", (HWND, POINTER(MonitorInfo)), BOOL),
]:
    fn = getattr(user, name)
    fn.argtypes, fn.restype = args, result

_exes: dict[int, str] = {}  # pid -> program path, for the processes that own a window now


def restored_bounds(hwnd):
    """The window's rectangle, or the one it returns to when it is minimized."""
    if not user.IsIconic(hwnd):
        return bounds(hwnd)
    place = Placement(length=sizeof(Placement))
    if not user.GetWindowPlacement(hwnd, byref(place)):
        raise WinError(get_last_error())
    r = place.normal
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def scan():
    """Every visible top-level window big enough to be an application's, with its program's path."""
    found, pids = [], set()

    @WINFUNCTYPE(BOOL, HWND, LPARAM)
    def visit(hwnd, _):
        if user.IsWindowVisible(hwnd):
            try:
                size = restored_bounds(hwnd)[2:]
            except OSError:  # closed meanwhile
                return True
            if size[0] >= MIN_WINDOW[0] and size[1] >= MIN_WINDOW[1]:
                found.append((hwnd, process_of(hwnd), size, bool(user.IsIconic(hwnd))))
        return True

    user.EnumWindows(visit, 0)
    for _, pid, _, _ in found:
        pids.add(pid)
        if pid not in _exes:
            try:
                _exes[pid] = psutil.Process(pid).exe()  # the name Windows lists it under; its memory is not read
            except (psutil.Error, OSError):
                _exes[pid] = ""
    for gone in _exes.keys() - pids:
        del _exes[gone]
    return tuple(Window(hwnd, _exes[pid], size, small) for hwnd, pid, size, small in found)


def running(names):
    """Which of these program names (casefolded) have a process."""
    return {name for p in psutil.process_iter(["name"]) if (name := (p.info["name"] or "").casefold()) in names}


def read_start(hwnd, switches):
    return play_mode.read_start(process_of(hwnd), switches)


def open_live(name):
    return live_state.open_live(name)


def fills_monitor(hwnd):
    """Borderless or exclusive full screen. Moving such a window can break its display mode, so it is left alone."""
    if user.GetWindowLongW(hwnd, GWL_STYLE) & CAPTION == CAPTION:
        return False
    info = MonitorInfo(size=sizeof(MonitorInfo))
    if not user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), byref(info)):
        return False
    m = info.monitor
    x, y, width, height = restored_bounds(hwnd)
    return x <= m.left and y <= m.top and x + width >= m.right and y + height >= m.bottom


class OutsideView:
    """Same interface as DockedView, without the style, input-queue and proxy-window work."""

    proxies: dict = {}

    def __init__(self, hwnd, host_root, fill=False):
        self.hwnd, self.host, self.fill = hwnd, user.GetAncestor(host_root, 2) or host_root, fill
        self.original = restored_bounds(hwnd)
        self.size = None if user.IsIconic(hwnd) else client_size(hwnd)
        self.resizable = bool(user.GetWindowLongW(hwnd, GWL_STYLE) & SIZE_FRAME)
        self.above = self.moved = False
        self.refused = 0

    def _place(self, after, box, flags):
        if not user.SetWindowPos(self.hwnd, after, *box, flags | NO_ACTIVATE | ASYNC):
            raise WinError(get_last_error())

    def place(self, x, y, width, height):
        """Pin the window inside this screen rectangle. False when it cannot fit there."""
        front = user.GetForegroundWindow()
        if not front:  # Ctrl+Alt+Del or the lock screen
            return True
        if user.IsIconic(self.hwnd):
            user.ShowWindowAsync(self.hwnd, SHOW_NO_ACTIVATE)
            return True  # placed on the next tick, once it is back
        now = bounds(self.hwnd)
        self.size = self.size or client_size(self.hwnd)
        outer = self.original[2:] if self.resizable else now[2:]
        box = fit_box((x, y, width, height), outer, self.size, self.resizable, self.fill)
        if box is None:
            return False
        if now != box:
            self.refused = self.refused + 1 if self.moved and now[2:] != box[2:] else 0
            if self.refused > GIVE_UP_AFTER:  # it keeps its own size: only center it from here on
                self.resizable = False
                return self.place(x, y, width, height)
            self._place(None, box, NO_Z_ORDER)
            self.moved = True
        else:
            self.refused = 0
        above = front in (self.host, self.hwnd)  # its own dialogs must be able to cover it
        if above and not self.above:
            self._place(TOPMOST, (0, 0, 0, 0), NO_SIZE | NO_MOVE)
        elif self.above and not above:
            self._place(NOT_TOPMOST, (0, 0, 0, 0), NO_SIZE | NO_MOVE)
            # best effort: the program in front may have closed since, and then there is nothing to go behind
            user.SetWindowPos(self.hwnd, front, 0, 0, 0, 0, NO_SIZE | NO_MOVE | NO_ACTIVATE | ASYNC)
        self.above = above
        return True

    def hide(self):
        """Minimize, as its own button does: a hidden window could look tampered with."""
        if user.IsWindow(self.hwnd) and not user.IsIconic(self.hwnd):
            user.ShowWindowAsync(self.hwnd, MINIMIZE)

    def has_focus(self):
        front = user.GetForegroundWindow()
        return bool(front) and process_of(front) == process_of(self.hwnd)

    def request_focus(self):
        if user.GetForegroundWindow() == self.host:
            user.SetForegroundWindow(self.hwnd)

    def detach(self):
        """Back to an ordinary window at the place and size it had."""
        if not user.IsWindow(self.hwnd):
            return
        if self.above:
            self._place(NOT_TOPMOST, (0, 0, 0, 0), NO_SIZE | NO_MOVE)
            self.above = False
        if self.moved and user.IsIconic(self.hwnd):  # change where it will come back to, and leave it minimized
            place = Placement(length=sizeof(Placement))
            if user.GetWindowPlacement(self.hwnd, byref(place)):
                x, y, width, height = self.original
                place.normal, place.show = RECT(x, y, x + width, y + height), SHOW_MINIMIZED_NO_ACTIVATE
                user.SetWindowPlacement(self.hwnd, byref(place))
        elif self.moved:
            self._place(None, self.original, NO_Z_ORDER)
        self.moved = False
