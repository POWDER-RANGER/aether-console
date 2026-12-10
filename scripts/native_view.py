from ctypes import POINTER, Structure, WinDLL, WinError, byref, get_last_error, set_last_error, sizeof
from ctypes.wintypes import BOOL, DWORD, HWND, INT, LONG, RECT, UINT

user = WinDLL("user32", use_last_error=True)
NO_Z_ORDER, NO_ACTIVATE, FRAME_CHANGED, SHOW_WINDOW = 4, 16, 32, 64
GWL_STYLE = -16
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
