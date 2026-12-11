from ctypes import (
    POINTER,
    WINFUNCTYPE,
    Structure,
    WinDLL,
    WinError,
    byref,
    c_ssize_t,
    create_unicode_buffer,
    get_last_error,
    set_last_error,
    sizeof,
)
from ctypes.wintypes import BOOL, DWORD, HWND, INT, LONG, LPARAM, LPWSTR, RECT, UINT

user = WinDLL("user32", use_last_error=True)
NO_Z_ORDER, NO_ACTIVATE, FRAME_CHANGED, SHOW_WINDOW = 4, 16, 32, 64
GWL_STYLE = -16
GWLP_HWNDPARENT = -8  # for a top-level window this is its owner, not a parent
SW_HIDE, SW_SHOWNA = 0, 8
GW_OWNER = 4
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


def process_of(hwnd):
    pid = DWORD()
    user.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def proxy_windows(game_hwnd, cls="D3DProxyWindow"):
    """Top-level helper windows of the game's own process that draw its picture (a DirectDraw wrapper creates one
    that covers the desktop). They have to follow the game window or they cover the console."""
    pid, found = process_of(game_hwnd), []

    @WINFUNCTYPE(BOOL, HWND, LPARAM)
    def visit(h, _):
        if h != game_hwnd and process_of(h) == pid:
            name = create_unicode_buffer(64)
            user.GetClassNameW(h, name, 64)
            if name.value == cls and user.IsWindowVisible(h):
                found.append(h)
        return True

    user.EnumWindows(visit, 0)
    return found


class DockedView:
    """Dock the real game window over the console's viewport without reparenting it.

    Some games (this one: a DirectDraw wrapper) draw nothing when they are made a child window. Docking keeps the
    game a normal top-level window, but strips its frame, makes the console its owner (so it always stays above the
    console and minimizes, hides and closes with it) and pins it exactly over the viewport rectangle. Nothing else
    of the console is covered: the control bar, status line and context box stay visible. Same interface as
    NativeView, so the console treats the two alike.
    """

    def __init__(self, hwnd, host_root):
        self.hwnd, self.host = hwnd, user.GetAncestor(host_root, 2) or host_root
        if user.GetParent(hwnd):
            raise OSError("Game window is already hosted")
        self.original = bounds(hwnd)
        self.style = user.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
        self.owner = user.GetWindowLongPtrW(hwnd, GWLP_HWNDPARENT)
        self.size = client_size(hwnd)
        self.proxies: dict[int, tuple] = {}  # the game's picture windows: hwnd -> bounds before docking
        if min(self.size) <= 0:
            raise OSError("Game has no visible client area")
        try:
            set_style(hwnd, (self.style | WS_POPUP) & ~DECORATIONS)
            set_last_error(0)
            user.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, self.host)
            if user.GetWindow(hwnd, GW_OWNER) != self.host:
                raise OSError("Windows did not confirm the console as the game's owner")
        except OSError:
            self.detach()
            raise

    def place(self, x, y, width=None, height=None):
        """Pin the game over screen rectangle (x, y, width, height); the default size is its own client size."""
        width, height = width or self.size[0], height or self.size[1]
        if user.GetWindow(self.hwnd, GW_OWNER) != self.host:  # the game reset its owner (a mode switch): take it back
            user.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, self.host)
        if not user.SetWindowPos(
            self.hwnd, None, x, y, width, height, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED | SHOW_WINDOW
        ):
            raise WinError(get_last_error())
        for proxy in proxy_windows(self.hwnd):  # a picture window that covers the desktop follows the game window
            self.proxies.setdefault(proxy, bounds(proxy))
            user.SetWindowPos(proxy, None, x, y, width, height, NO_ACTIVATE | NO_Z_ORDER | SHOW_WINDOW)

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
        user.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, self.owner)
        set_style(self.hwnd, self.style)
        user.SetWindowPos(self.hwnd, None, *self.original, NO_ACTIVATE | NO_Z_ORDER | FRAME_CHANGED)
        for proxy, box in self.proxies.items():
            if user.IsWindow(proxy):
                user.SetWindowPos(proxy, None, *box, NO_ACTIVATE | NO_Z_ORDER)
