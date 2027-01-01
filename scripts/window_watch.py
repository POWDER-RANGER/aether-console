"""Track a game's window by its process, never by a handle trusted for long.

A game may destroy and recreate its top-level window (splash screen to main window, a video-mode switch, a
launcher handing over), and Windows may hand the old handle to another window afterwards. The console used to
compare the docked handle against a title lookup once a tick and declare the game disconnected when they
differed, even though the game was still running with a new window. Identity here is the process: a watcher
follows the process, and the game's window is whichever qualifying top-level window that process shows now.

Two layers:

- WindowTracker, pure state: fed with the process's current windows (from a sweep) and with window-event
  hints, it decides what changed: found, recreated, lost, minimized. No Win32, so it is tested directly.
- WindowWatcher, the Win32 shell: SetWinEventHook (out of context, filtered to the process) queues hints for
  creates, destroys, shows, hides, foreground changes and minimize start/end, and each poll() also sweeps
  EnumWindows for the process's windows, so a missed hint cannot strand the tracker. poll() runs on the
  caller's thread (the console's refresh tick); the hook thread only queues.

A minimized game is still the game's window: the tracker keeps it and reports minimized, so the caller can
shelter the docked view and go neutral instead of fighting the minimize or dropping the game.
"""

from __future__ import annotations

import threading
import time
from collections import namedtuple

WindowRecord = namedtuple("WindowRecord", ("hwnd", "visible", "cloaked", "iconic", "area"))
WindowRecord.__doc__ = "One top-level window of the tracked process, as a sweep sees it."

FOUND, RECREATED, LOST, MINIMIZED = "found", "recreated", "lost", "minimized"
# WinEventProc argument count, kept here so a test can see the callback and the declaration agree.
WINEVENT_ARGS = 7


def pick_game_window(records):
    """The process's game window: the largest visible, non-cloaked one. A minimized window still counts.

    records: WindowRecord items for one process. Returns the chosen record or None.
    """
    live = [r for r in records if r.visible and not r.cloaked]
    if not live:
        return None
    return max(live, key=lambda r: (r.area, not r.iconic, -r.hwnd))


class WindowTracker:
    """What the tracked process's window did, decided from sweeps and event hints."""

    def __init__(self):
        self.hwnd = None
        self.minimized = False
        self.suspect = False  # the current window was reported destroyed; a sweep has not settled it yet

    def observe_sweep(self, records):
        """Fold one enumeration of the process's windows in. Returns the transitions since the last input."""
        best = pick_game_window(records)
        events = []
        if best is None:
            if self.hwnd is not None:
                if self.minimized:
                    events.append((MINIMIZED, False))
                events.append((LOST, self.hwnd))
            self.hwnd, self.minimized, self.suspect = None, False, False
            return events
        if self.hwnd is None:
            self.hwnd = best.hwnd
            events.append((FOUND, best.hwnd))
        elif best.hwnd != self.hwnd:
            events.append((RECREATED, self.hwnd, best.hwnd))
            self.hwnd = best.hwnd
        self.suspect = False
        if best.iconic != self.minimized:
            self.minimized = best.iconic
            events.append((MINIMIZED, best.iconic))
        return events

    def observe_event(self, kind, hwnd):
        """Fold one window-event hint in. Only destroys and minimize edges change state here; a sweep
        remains the authority on which window the process has, so a stray hint cannot rebind the game."""
        if hwnd != self.hwnd:
            return []
        if kind == "destroy":
            self.suspect = True
        elif kind == "minimize_start" and not self.minimized:
            self.minimized = True
            return [(MINIMIZED, True)]
        elif kind == "minimize_end" and self.minimized:
            self.minimized = False
            return [(MINIMIZED, False)]
        return []


# ---------------------------------------------------------------------------
# Win32 shell. Bindings load on first use, so importing this module (and the
# pure tracker above) touches no DLL.
# ---------------------------------------------------------------------------

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_SYSTEM_MINIMIZESTART = 0x0016
EVENT_SYSTEM_MINIMIZEEND = 0x0017
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
OBJID_WINDOW, CHILDID_SELF = 0, 0
WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS = 0x0000, 0x0002
DWMWA_CLOAKED = 14
STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_EVENT_KINDS = {
    EVENT_OBJECT_CREATE: "create",
    EVENT_OBJECT_DESTROY: "destroy",
    EVENT_OBJECT_SHOW: "show",
    EVENT_OBJECT_HIDE: "hide",
    EVENT_SYSTEM_FOREGROUND: "foreground",
    EVENT_SYSTEM_MINIMIZESTART: "minimize_start",
    EVENT_SYSTEM_MINIMIZEEND: "minimize_end",
}

_bound = None


def _bind():
    global _bound
    if _bound is not None:
        return _bound
    from ctypes import POINTER, WINFUNCTYPE, Structure, WinDLL, c_void_p
    from ctypes.wintypes import BOOL, DWORD, HWND, LONG, LPARAM, RECT, UINT

    user = WinDLL("user32", use_last_error=True)
    dwm = WinDLL("dwmapi", use_last_error=True)
    kernel = WinDLL("kernel32", use_last_error=True)

    from ctypes.wintypes import POINT

    class Placement(Structure):
        _fields_ = [
            ("length", UINT),
            ("flags", UINT),
            ("show", UINT),
            ("min", POINT),
            ("max", POINT),
            ("normal", RECT),
        ]

    user.EnumWindows.argtypes = (WINFUNCTYPE(BOOL, HWND, LPARAM), LPARAM)
    user.EnumWindows.restype = BOOL
    user.GetWindowThreadProcessId.argtypes = (HWND, POINTER(DWORD))
    user.GetWindowThreadProcessId.restype = DWORD
    for name, args, result in [
        ("IsWindow", (HWND,), BOOL),
        ("IsWindowVisible", (HWND,), BOOL),
        ("IsIconic", (HWND,), BOOL),
        ("GetWindowPlacement", (HWND, POINTER(Placement)), BOOL),
    ]:
        fn = getattr(user, name)
        fn.argtypes, fn.restype = args, result
    dwm.DwmGetWindowAttribute.argtypes = (HWND, DWORD, c_void_p, DWORD)
    dwm.DwmGetWindowAttribute.restype = LONG
    kernel.OpenProcess.argtypes = (DWORD, BOOL, DWORD)
    kernel.OpenProcess.restype = c_void_p
    kernel.GetExitCodeProcess.argtypes = (c_void_p, POINTER(DWORD))
    kernel.GetExitCodeProcess.restype = BOOL
    kernel.CloseHandle.argtypes = (c_void_p,)
    _bound = (user, dwm, kernel, Placement)
    return _bound


def _restored_area(user, Placement, hwnd):
    """The window's restored area: a minimized window's own rectangle is its taskbar strip, not its size."""
    from ctypes import byref, sizeof

    place = Placement(length=sizeof(Placement))
    if not user.GetWindowPlacement(hwnd, byref(place)):
        return 0
    r = place.normal
    return max(0, r.right - r.left) * max(0, r.bottom - r.top)


def enumerate_pid_windows(pid):
    """The process's top-level windows right now, as WindowRecords."""
    from ctypes import WINFUNCTYPE, byref, c_int
    from ctypes.wintypes import BOOL, DWORD, HWND, LPARAM

    user, dwm, _kernel, Placement = _bind()
    found = []

    @WINFUNCTYPE(BOOL, HWND, LPARAM)
    def visit(hwnd, _):
        owner = DWORD()
        user.GetWindowThreadProcessId(hwnd, byref(owner))
        if owner.value != pid:
            return True
        cloaked = c_int(0)
        dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, byref(cloaked), 4)
        found.append(
            WindowRecord(
                hwnd,
                bool(user.IsWindowVisible(hwnd)),
                bool(cloaked.value),
                bool(user.IsIconic(hwnd)),
                _restored_area(user, Placement, hwnd),
            )
        )
        return True

    user.EnumWindows(visit, 0)
    return found


def process_alive(pid):
    """Existence only: a limited-information handle, nothing read from the process."""
    from ctypes import byref
    from ctypes.wintypes import DWORD

    _user, _dwm, kernel, _Placement = _bind()
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = DWORD()
        return bool(kernel.GetExitCodeProcess(handle, byref(code))) and code.value == STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


class WindowWatcher:
    """Follow one process's game window. poll() from the owner's tick; start()/stop() own the hook thread."""

    def __init__(self, pid, sweep_s=0.5):
        self.pid = pid
        self.sweep_s = sweep_s
        self.tracker = WindowTracker()
        self.alive = True
        self.hook_error = None
        self._hints = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._hooks = []
        self._last_sweep = 0.0

    @property
    def hwnd(self):
        return self.tracker.hwnd

    @property
    def minimized(self):
        return self.tracker.minimized

    def start(self):
        """Install the event hooks on their own message-pumping thread. A hook failure is recorded, not
        raised: the sweep in poll() still tracks the window, only more slowly to notice."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._pump, name="window-watch", daemon=True)
        self._thread.start()

    def _pump(self):
        from ctypes import WINFUNCTYPE, WinDLL, byref, c_void_p
        from ctypes.wintypes import BOOL, DWORD, HINSTANCE, HWND, LONG, MSG

        user = WinDLL("user32", use_last_error=True)
        kernel = WinDLL("kernel32", use_last_error=True)
        # WinEventProc: hook, event, hwnd, idObject, idChild, idEventThread, dwmsEventTime. Seven arguments.
        proc_type = WINFUNCTYPE(None, c_void_p, DWORD, HWND, LONG, LONG, DWORD, DWORD)
        user.SetWinEventHook.argtypes = (DWORD, DWORD, HINSTANCE, proc_type, DWORD, DWORD, DWORD)
        user.SetWinEventHook.restype = c_void_p
        user.UnhookWinEvent.restype = BOOL

        def callback(_hook, event, hwnd, id_object, id_child, _thread, _time):
            if id_object != OBJID_WINDOW or id_child != CHILDID_SELF or not hwnd:
                return
            kind = _EVENT_KINDS.get(event)
            if kind:
                with self._lock:
                    self._hints.append((kind, hwnd))

        self._proc = proc_type(callback)  # kept referenced: an unreferenced callback is collected
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        for low, high in (
            (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND),
            (EVENT_OBJECT_CREATE, EVENT_OBJECT_HIDE),
        ):
            hook = user.SetWinEventHook(low, high, None, self._proc, self.pid, 0, flags)
            if hook:
                self._hooks.append(hook)
        if not self._hooks:
            from ctypes import WinError, get_last_error

            self.hook_error = WinError(get_last_error())
            return
        self._hook_thread_id = kernel.GetCurrentThreadId()
        message = MSG()
        while not self._stop.is_set() and user.GetMessageW(byref(message), None, 0, 0) > 0:
            pass
        for hook in self._hooks:
            user.UnhookWinEvent(hook)
        self._hooks = []

    def poll(self, now=None):
        """Fold queued hints and (at most every sweep_s) a fresh sweep into the tracker; return transitions."""
        now = time.monotonic() if now is None else now
        events = []
        with self._lock:
            hints, self._hints = self._hints, []
        for kind, hwnd in hints:
            events += self.tracker.observe_event(kind, hwnd)
        if now - self._last_sweep >= self.sweep_s or self.tracker.suspect:
            self._last_sweep = now
            self.alive = process_alive(self.pid)
            events += self.tracker.observe_sweep(enumerate_pid_windows(self.pid))
        return events

    def stop(self):
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            try:
                from ctypes import WinDLL

                user = WinDLL("user32", use_last_error=True)
                user.PostThreadMessageW(getattr(self, "_hook_thread_id", 0), 0x0012, 0, 0)  # WM_QUIT
            except OSError:
                pass
            thread.join(2)
