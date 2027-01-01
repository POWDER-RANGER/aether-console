from ctypes import (
    POINTER,
    WINFUNCTYPE,
    Structure,
    WinDLL,
    WinError,
    byref,
    c_size_t,
    c_ssize_t,
    create_unicode_buffer,
    get_last_error,
    set_last_error,
    sizeof,
)
from ctypes.wintypes import BOOL, DWORD, HHOOK, HINSTANCE, HWND, INT, LONG, LPARAM, LPWSTR, MSG, RECT, UINT, WPARAM
from threading import Event, Thread

user = WinDLL("user32", use_last_error=True)
NO_Z_ORDER, NO_ACTIVATE, FRAME_CHANGED, SHOW_WINDOW = 4, 16, 32, 64
NO_MOVE, NO_SIZE = 2, 1
HWND_TOP, HWND_NOTOPMOST = 0, -2
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_TOPMOST = 0x00000008
GWLP_HWNDPARENT = -8  # for a top-level window this is its owner, not a parent
SW_HIDE, SW_SHOWNA = 0, 8
GW_OWNER, GW_HWNDPREV = 4, 3
WS_CHILD, WS_POPUP = 0x40000000, 0x80000000
DECORATIONS = 0x00C00000 | 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000


class GUIThreadInfo(Structure):
    _fields_ = [
        ("size", DWORD),
        ("flags", DWORD),
        ("active", HWND),
        ("focus", HWND),
        ("capture", HWND),
        ("menu_owner", HWND),
        ("move_size", HWND),
        ("caret", HWND),
        ("caret_rect", RECT),
    ]


user.EnumWindows.argtypes = (WINFUNCTYPE(BOOL, HWND, LPARAM), LPARAM)
user.EnumWindows.restype = BOOL
user.GetClassNameW.argtypes = (HWND, LPWSTR, INT)
user.GetWindowThreadProcessId.argtypes = (HWND, POINTER(DWORD))
user.GetWindowThreadProcessId.restype = DWORD

for name, args, result in [
    ("GetWindowRect", (HWND, POINTER(RECT)), BOOL),
    ("GetClientRect", (HWND, POINTER(RECT)), BOOL),
    ("IsWindow", (HWND,), BOOL),
    ("IsWindowVisible", (HWND,), BOOL),
    ("IsChild", (HWND, HWND), BOOL),
    ("GetParent", (HWND,), HWND),
    ("SetParent", (HWND, HWND), HWND),
    ("GetWindowLongW", (HWND, INT), LONG),
    ("SetWindowLongW", (HWND, INT, LONG), LONG),
    ("GetAncestor", (HWND, UINT), HWND),
    ("GetForegroundWindow", (), HWND),
    ("GetGUIThreadInfo", (DWORD, POINTER(GUIThreadInfo)), BOOL),
    ("SetFocus", (HWND,), HWND),
    ("SetWindowPos", (HWND, HWND, INT, INT, INT, INT, UINT), BOOL),
    ("SetForegroundWindow", (HWND,), BOOL),
    ("ShowWindow", (HWND, INT), BOOL),
    ("GetWindow", (HWND, UINT), HWND),
    ("GetWindowLongPtrW", (HWND, INT), c_ssize_t),
    ("SetWindowLongPtrW", (HWND, INT, c_ssize_t), c_ssize_t),
]:
    fn = getattr(user, name)
    fn.argtypes, fn.restype = args, result


def bounds(hwnd):
    rect = RECT()
    if not user.GetWindowRect(hwnd, byref(rect)):
        raise WinError(get_last_error())
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def client_size(hwnd):
    rect = RECT()
    if not user.GetClientRect(hwnd, byref(rect)):
        raise WinError(get_last_error())
    return rect.right - rect.left, rect.bottom - rect.top


def set_style(hwnd, style):
    set_last_error(0)
    previous = user.SetWindowLongW(hwnd, GWL_STYLE, LONG(style).value)
    if not previous and get_last_error():
        raise WinError(get_last_error())


def reparent(hwnd, parent):
    set_last_error(0)
    previous = user.SetParent(hwnd, parent)
    if not previous and get_last_error():
        raise WinError(get_last_error())
    # While WS_CHILD is still set, a null SetParent may be reported as the
    # desktop itself. Verify the top-level relationship after style restore.
    if parent and user.GetParent(hwnd) != parent:
        raise OSError("Windows did not confirm the requested parent")


class NativeView:
    """Embed the real Win32 render window. No mirror or in-process injection."""

    def __init__(self, hwnd, host):
        self.hwnd, self.host = hwnd, host
        self.original = bounds(hwnd)
        self.style = user.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
        if user.GetParent(hwnd):
            raise OSError("Game window is already hosted")
        self.size = client_size(hwnd)
        self.current_size = self.size
        if min(self.size) <= 0:
            raise OSError("Game has no visible client area")
        try:
            set_style(hwnd, (self.style | WS_CHILD) & ~(WS_POPUP | DECORATIONS))
            reparent(hwnd, host)
            if not user.SetWindowPos(
                hwnd, None, 0, 0, *self.size, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED | SHOW_WINDOW
            ):
                raise WinError(get_last_error())
        except OSError:
            self.detach()
            raise

    def place(self, width, height):
        """Resize the child render surface to the console's fitted viewport size."""
        size = (max(1, int(width)), max(1, int(height)))
        held = user.GetParent(self.hwnd) == self.host
        if held and size == self.current_size and bounds(self.hwnd) == (*bounds(self.host)[:2], *size):
            return
        if not held:  # the game left the console on its own (a mode switch): take it back
            set_style(self.hwnd, (self.style | WS_CHILD) & ~(WS_POPUP | DECORATIONS))
            reparent(self.hwnd, self.host)
        if not user.SetWindowPos(self.hwnd, None, 0, 0, *size, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED | SHOW_WINDOW):
            raise WinError(get_last_error())
        self.current_size = size

    def has_focus(self):
        if user.GetParent(self.hwnd) != self.host:
            return False
        if user.GetForegroundWindow() != user.GetAncestor(self.host, 2):
            return False
        info = GUIThreadInfo()
        info.size = sizeof(info)
        return bool(
            user.GetGUIThreadInfo(0, byref(info))
            and info.focus
            and (info.focus == self.hwnd or user.IsChild(self.hwnd, info.focus))
        )

    def request_focus(self):
        if user.GetForegroundWindow() == user.GetAncestor(self.host, 2):
            user.SetFocus(self.hwnd)

    def detach(self):
        if not user.IsWindow(self.hwnd):
            return
        if user.GetParent(self.hwnd) == self.host:
            reparent(self.hwnd, None)
        set_style(self.hwnd, self.style)
        if user.GetAncestor(self.hwnd, 2) != self.hwnd:
            raise OSError("Windows did not restore the standalone game window")
        if not user.SetWindowPos(self.hwnd, None, *self.original, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED):
            raise WinError(get_last_error())


class MonitorInfo(Structure):
    _fields_ = [("size", DWORD), ("monitor", RECT), ("work", RECT), ("flags", DWORD)]


class FullScreen:
    """Full screen for the console's own window without replacing that window.

    Tk's -fullscreen rebuilds the top-level window. The docked game, the controller listener and the focus checks all
    hold its handle, so after F11 the game was left on its own and could not come back.
    """

    def __init__(self, hwnd):
        self.hwnd, self.saved = hwnd, None

    @property
    def on(self):
        return self.saved is not None

    def set(self, on):
        if on == self.on:
            return
        if on:
            user.MonitorFromWindow.restype, user.MonitorFromWindow.argtypes = HWND, (HWND, DWORD)
            user.GetMonitorInfoW.argtypes = (HWND, POINTER(MonitorInfo))
            info = MonitorInfo(size=sizeof(MonitorInfo))
            if not user.GetMonitorInfoW(user.MonitorFromWindow(self.hwnd, 2), byref(info)):
                raise WinError(get_last_error())
            style = user.GetWindowLongW(self.hwnd, GWL_STYLE) & 0xFFFFFFFF
            self.saved = style, bounds(self.hwnd)
            set_style(self.hwnd, style & ~(0x00C00000 | 0x00040000))
            m = info.monitor
            box = m.left, m.top, m.right - m.left, m.bottom - m.top
        else:
            (style, box), self.saved = self.saved, None
            set_style(self.hwnd, style)
        user.SetWindowPos(self.hwnd, None, *box, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED)

    def toggle(self):
        self.set(not self.on)


def process_of(hwnd):
    pid = DWORD()
    user.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def proxy_windows(game_hwnd, cls="D3DProxyWindow"):
    """Top-level helper windows of the game's own process that draw its picture (a DirectDraw wrapper creates one
    that covers the desktop). They have to follow the game window or they cover the console, including STOP."""
    pid, found = process_of(game_hwnd), []
    game = bounds(game_hwnd)
    game_area = max(1, game[2] * game[3])

    @WINFUNCTYPE(BOOL, HWND, LPARAM)
    def visit(h, _):
        if h != game_hwnd and process_of(h) == pid and user.IsWindowVisible(h):
            name = create_unicode_buffer(64)
            user.GetClassNameW(h, name, 64)
            box = bounds(h)
            area = box[2] * box[3]
            # The named proxy, or any other picture window of this process that is at least as large as the game.
            if name.value == cls or area >= game_area:
                found.append(h)
        return True

    user.EnumWindows(visit, 0)
    return found


def drop_topmost(hwnd):
    """A game that marked itself always-on-top stays over the desktop. Put it back with the ordinary windows."""
    ex = user.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    if ex & WS_EX_TOPMOST:
        user.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, NO_ACTIVATE | NO_MOVE | NO_SIZE)


class DockedView:
    """Pin the real game window over the console's viewport without reparenting or owning it.

    The console must not become the game's parent or owner: DirectSound then treats the game as a background app
    and mutes it, the two input queues join (so the game hides the cursor over the console), and a console crash
    can take the game with it. The game stays an ordinary top-level window, frameless, placed on the viewport and
    kept directly above the console while the console or the game is in front. It is never left always-on-top.
    Same interface as NativeView.
    """

    def __init__(self, hwnd, host_root):
        self.hwnd, self.host = hwnd, user.GetAncestor(host_root, 2) or host_root
        if user.GetParent(hwnd):
            raise OSError("Game window is already hosted")
        self.original = bounds(hwnd)
        self.style = user.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
        self.size = client_size(hwnd)
        self.proxies: dict[int, tuple] = {}  # the game's picture windows: hwnd -> bounds before docking
        if min(self.size) <= 0:
            raise OSError("Game has no visible client area")
        try:
            set_style(hwnd, (self.style | WS_POPUP) & ~DECORATIONS)
            drop_topmost(hwnd)
        except OSError:
            self.detach()
            raise

    def place(self, x, y, width=None, height=None):
        """Pin the game over screen rectangle (x, y, width, height); the default size is its own client size."""
        width, height = width or self.size[0], height or self.size[1]
        front = user.GetForegroundWindow()
        if not front:  # Ctrl+Alt+Del or the lock screen: leave everything as it is until the desktop is back
            return
        if user.IsIconic(self.hwnd):  # the game minimised itself on the way out: bring it back into the viewport
            user.ShowWindow(self.hwnd, 4)
        drop_topmost(self.hwnd)
        above = front == self.host or self.has_focus()
        flags = NO_ACTIVATE | FRAME_CHANGED | SHOW_WINDOW
        if above:
            # Sit on the console. HWND_TOPMOST is what left the game covering the rest of the screen.
            order = user.GetWindow(self.host, GW_HWNDPREV) or HWND_TOP
            if order == self.hwnd:
                order = HWND_TOP
        else:
            order = None
        if not user.SetWindowPos(self.hwnd, order, x, y, width, height, flags | (0 if above else NO_Z_ORDER)):
            raise WinError(get_last_error())
        if not above and getattr(self, "above", False) and front:  # just left: drop behind the app now in front
            user.SetWindowPos(self.hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, NO_ACTIVATE | NO_MOVE | NO_SIZE)
            user.SetWindowPos(self.hwnd, front, 0, 0, 0, 0, NO_ACTIVATE | NO_MOVE | NO_SIZE)
        self.above = above
        for proxy in proxy_windows(self.hwnd):  # a picture window that covers the desktop follows the game window
            self.proxies.setdefault(proxy, bounds(proxy))
            drop_topmost(proxy)
            follow = order if above else None
            user.SetWindowPos(
                proxy, follow, x, y, width, height, NO_ACTIVATE | SHOW_WINDOW | (0 if above else NO_Z_ORDER)
            )

    def hide(self):
        user.ShowWindow(self.hwnd, SW_HIDE)
        for proxy in self.proxies:
            user.ShowWindow(proxy, SW_HIDE)

    def has_focus(self):
        front = user.GetForegroundWindow()
        return bool(front) and process_of(front) == process_of(self.hwnd)

    def request_focus(self):
        front = user.GetForegroundWindow()
        if front == self.host or (front and process_of(front) == process_of(self.hwnd)):
            user.SetForegroundWindow(next(iter(self.proxies), self.hwnd))

    def detach(self):
        if not user.IsWindow(self.hwnd):
            return
        set_style(self.hwnd, self.style)
        user.SetWindowPos(self.hwnd, -2, *self.original, NO_ACTIVATE | FRAME_CHANGED)
        for proxy, box in self.proxies.items():
            if user.IsWindow(proxy):
                user.SetWindowPos(proxy, None, *box, NO_ACTIVATE | NO_Z_ORDER)


class KeyRecord(Structure):
    _fields_ = [("vk", DWORD), ("scan", DWORD), ("flags", DWORD), ("time", DWORD), ("extra", c_size_t)]


class KeyGate:
    """Swallow key presses while should_block() says so. System keys always pass, and so do key releases."""

    # Shift, Ctrl, Alt, Windows, F11 and the volume/media keys
    PASS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0x7A, *range(0xA0, 0xA6), *range(0xAD, 0xB4)}

    def __init__(self, should_block, on_mouse=None):
        hook_proc = WINFUNCTYPE(c_ssize_t, INT, WPARAM, LPARAM)
        self.u = u = WinDLL("user32", use_last_error=True)
        u.SetWindowsHookExW.argtypes, u.SetWindowsHookExW.restype = (INT, hook_proc, HINSTANCE, DWORD), HHOOK
        u.CallNextHookEx.argtypes, u.CallNextHookEx.restype = (HHOOK, INT, WPARAM, LPARAM), c_ssize_t
        u.UnhookWindowsHookEx.argtypes = (HHOOK,)
        kernel = WinDLL("kernel32")
        kernel.GetModuleHandleW.restype = HINSTANCE

        def proc(code, message, data):
            if code == 0 and message in (0x0100, 0x0104):
                key = KeyRecord.from_address(data)
                chord = key.flags & 0x20 or u.GetAsyncKeyState(0x11) & 0x8000
                if key.vk not in self.PASS and not chord and should_block():
                    return 1
            return u.CallNextHookEx(None, code, message, data)

        self.proc = hook_proc(proc)
        ready = Event()
        self.hook = self.thread_id = self.mouse_hook = None

        def mouse(code, message, data):
            if code == 0 and on_mouse and message in (0x0200, 0x0201, 0x0204):  # move, left, right
                x, y = (LONG * 2).from_address(data)
                on_mouse(message != 0x0200, x, y)
            return u.CallNextHookEx(None, code, message, data)

        self.mouse_proc = hook_proc(mouse)

        def pump():  # its own thread: a hook calling back into the Tk thread kills the interpreter
            self.thread_id = kernel.GetCurrentThreadId()
            self.hook = u.SetWindowsHookExW(13, self.proc, kernel.GetModuleHandleW(None), 0)
            self.mouse_hook = u.SetWindowsHookExW(14, self.mouse_proc, kernel.GetModuleHandleW(None), 0)
            ready.set()
            message = MSG()
            while self.hook and u.GetMessageW(byref(message), None, 0, 0) > 0:
                pass
            if self.mouse_hook:
                u.UnhookWindowsHookEx(self.mouse_hook)
            if self.hook:
                u.UnhookWindowsHookEx(self.hook)
                self.hook = None

        self.thread = Thread(target=pump, daemon=True)
        self.thread.start()
        if not ready.wait(2) or not self.hook:
            raise OSError("Keyboard hook did not install")

    def close(self):
        if self.thread.is_alive():
            self.u.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)  # WM_QUIT
            self.thread.join(2)


class CursorInfo(Structure):
    _fields_ = [("size", DWORD), ("flags", DWORD), ("cursor", HWND), ("x", LONG), ("y", LONG)]


def show_cursor(game_hwnd):
    """Undo a game's ShowCursor(FALSE): the hide count belongs to its input queue, so join it and count back up."""
    info = CursorInfo(size=sizeof(CursorInfo))
    u, kernel = WinDLL("user32"), WinDLL("kernel32")
    if not u.GetCursorInfo(byref(info)) or info.flags:
        return
    me, them = kernel.GetCurrentThreadId(), u.GetWindowThreadProcessId(game_hwnd, None)
    attached = u.AttachThreadInput(me, them, True)
    try:
        for _ in range(16):
            if u.ShowCursor(True) >= 0:
                break
    finally:
        if attached:
            u.AttachThreadInput(me, them, False)


def take_foreground(hwnd):
    """Bring a window of this process forward even when another process (the game) is in front."""
    u, kernel = WinDLL("user32"), WinDLL("kernel32")
    me, them = kernel.GetCurrentThreadId(), u.GetWindowThreadProcessId(user.GetForegroundWindow(), None)
    attached = them != me and u.AttachThreadInput(me, them, True)
    try:
        user.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(me, them, False)
