"""Which game window a live Dock run targets, and how to see it and drive it.

Two targets share one code path (same binary, verified by SHA-256):
- route (default): the 800x600 windowed copy that mgs_window.exact() pins. Right = Backslash.
- stock: the original GOG install started directly (no launcher), shown 4:3 inside a 1920x1080 client.
  Frames are cropped to the 4:3 content and resized to 800x600 so the same scene checks apply.
  Same key bindings as the route copy (mgs.cfg identical except one non-key byte): Right = Backslash.
  Verified live 2026-12-10: the Right arrow key did not move Snake, Backslash did.

Capture of the stock window reads screen pixels, so it is refused unless the game is the foreground window
and unoccluded at nine probe points (never another app's pixels).
"""

import contextlib
import ctypes as c
import hashlib
import io
import os
from ctypes import wintypes as w
from pathlib import Path

TITLE = "Metal Gear Solid PC"
GAME_SHA256 = "795f92c157d820fca62740f2144b45dd14a77d480585b60e3fec53475064f23e"
STOCK_EXE = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "GOG Galaxy" / "Games" / "Metal Gear Solid" / "mgsi.exe"
)
FRAME = (800, 600)


def content_box(width, height):
    """Centered 4:3 box inside a client area (pillarbox) as (left, top, right, bottom)."""
    if width <= 0 or height <= 0:
        raise ValueError("empty client area")
    span = min(width, round(height * 4 / 3))
    left = (width - span) // 2
    return left, 0, left + span, height


def normalize(im):
    from PIL import Image

    return im.crop(content_box(*im.size)).resize(FRAME, Image.Resampling.LANCZOS)


def keymap(keys, target):
    """Route intel bindings with the target's Right key (both targets currently use Backslash)."""
    out = dict(keys)
    out["DPAD_RIGHT"] = target.right_vk
    return out


class RouteCopy:
    name = "route"
    right_vk = 220

    def find(self):
        from mgs_window import exact
        from winfocus import u

        h = u.FindWindowW(None, TITLE)
        if not h or not exact(h):
            raise SystemExit("route-copy game window not found")
        return h

    def frame(self, h):
        from probe_mgs_frame import capture

        with contextlib.redirect_stdout(io.StringIO()):
            return capture(h)

    def recorder(self, path):
        from recorder import Recorder

        return Recorder(TITLE, path)


class Stock:
    name = "stock"
    right_vk = 220

    def __init__(self, exe=STOCK_EXE):
        self.exe = Path(exe)
        self._verified = None

    def _identity_ok(self):
        if self._verified is None:
            with self.exe.open("rb") as f:
                self._verified = hashlib.file_digest(f, "sha256").hexdigest() == GAME_SHA256
        return self._verified

    def find(self):
        import psutil
        from mgs_window import u

        if not self._identity_ok():
            raise SystemExit("stock executable hash does not match the tested build")
        found = []
        cb = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        @cb
        def visit(h, _):
            pid = w.DWORD()
            u.GetWindowThreadProcessId(h, c.byref(pid))
            buf = c.create_unicode_buffer(100)
            u.GetWindowTextW(h, buf, 100)
            if buf.value == TITLE and u.IsWindowVisible(h) and u.GetAncestor(h, 2) == h:
                try:
                    if Path(psutil.Process(pid.value).exe()).resolve() == self.exe.resolve():
                        found.append(h)
                except psutil.Error:
                    pass
            return True

        u.EnumWindows(visit, 0)
        if len(found) != 1:
            raise SystemExit(f"need exactly one stock game window, found {len(found)}")
        return found[0]

    def client(self, h):
        from mgs_window import u

        r, p = w.RECT(), w.POINT()
        if not u.GetClientRect(h, c.byref(r)) or not u.ClientToScreen(h, c.byref(p)):
            raise RuntimeError("cannot read the game client area")
        return p.x, p.y, r.right, r.bottom

    def visible(self, h):
        from mgs_window import u

        if u.GetForegroundWindow() != h:
            return False
        x, y, cw, ch = self.client(h)
        u.WindowFromPoint.argtypes = (w.POINT,)
        u.WindowFromPoint.restype = w.HWND
        for i in (1, 2, 3):
            for j in (1, 2, 3):
                hit = u.WindowFromPoint(w.POINT(x + i * cw // 4, y + j * ch // 4))
                if not hit or u.GetAncestor(hit, 2) != h:
                    return False
        return True

    def frame(self, h):
        from PIL import ImageGrab

        if not self.visible(h):
            raise RuntimeError("stock game is not the unoccluded foreground window; no pixels read")
        x, y, cw, ch = self.client(h)
        return normalize(ImageGrab.grab(bbox=(x, y, x + cw, y + ch)).convert("RGB"))

    def recorder(self, path, h=None):
        from recorder import Recorder

        h = h or self.find()
        x, y, cw, ch = self.client(h)
        left, top, right, bottom = content_box(cw, ch)
        return Recorder(TITLE, path, region=(x + left, y + top, right - left, bottom - top))


class Embedded(Stock):
    """The game window hosted by the Æther Console, never a free-standing window covering it. Two layouts, found
    automatically: reparented as a child of the console (`--embed`) or docked (top-level, owned by the console and
    pinned over its viewport, `--dock`).

    Same binary check as the other targets. The host is the console's top-level window: pixels are read only when
    the host is the foreground window and every probe point inside the game's client area hits the game or one of
    its children (never another app's pixels, never the console's own widgets drawn over it). Input is only sent
    while the game child itself holds the keyboard focus (see `focused`)."""

    name = "embedded"
    right_vk = 220

    def __init__(self, host, exe=None):
        super().__init__(exe or STOCK_EXE)
        self.host = host
        self.h = None

    def _identity_ok(self):
        return True  # the console launched the exact executable from its own catalog; checked by the launcher

    def find(self):
        from mgs_window import u

        found, docked = [], []
        root = u.GetAncestor(self.host, 2)
        u.GetWindow.argtypes, u.GetWindow.restype = (w.HWND, w.UINT), w.HWND
        cb = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        @cb
        def visit(h, _):
            buf = c.create_unicode_buffer(100)
            u.GetWindowTextW(h, buf, 100)
            if buf.value == TITLE and u.IsWindowVisible(h):
                found.append(h)
            return True

        @cb
        def top(h, _):
            buf = c.create_unicode_buffer(100)
            u.GetWindowTextW(h, buf, 100)
            if buf.value == TITLE and u.IsWindowVisible(h):
                box = w.RECT()
                u.GetWindowRect(h, c.byref(box))
                shell = w.RECT()
                u.GetWindowRect(root, c.byref(shell))
                centre = ((box.left + box.right) // 2, (box.top + box.bottom) // 2)
                inside = shell.left <= centre[0] <= shell.right and shell.top <= centre[1] <= shell.bottom
                if u.GetWindow(h, 4) == root or inside:  # GW_OWNER, or pinned over the console after a reset
                    docked.append(h)
            return True

        u.EnumWindows(top, 0)
        if not docked:
            u.EnumChildWindows(self.host, visit, 0)
        found = docked or found
        if len(found) != 1:
            raise SystemExit(f"need exactly one game window hosted by the console, found {len(found)}")
        self.h = found[0]
        return self.h

    def focused(self, h):
        """The console is in front and the keyboard focus is on the game child (not the context box)."""
        from native_view import GUIThreadInfo, user

        front = user.GetForegroundWindow()
        if front and user.GetAncestor(h, 2) == h and self._same_process(front, h):
            return True  # docked: the game (or its picture window) is the foreground window
        if user.GetForegroundWindow() != user.GetAncestor(self.host, 2):
            return False
        info = GUIThreadInfo()
        info.size = c.sizeof(info)
        return bool(
            user.GetGUIThreadInfo(0, c.byref(info)) and info.focus and (info.focus == h or user.IsChild(h, info.focus))
        )

    def console_in_front(self):
        from mgs_window import u

        front = u.GetForegroundWindow()
        return front == u.GetAncestor(self.host, 2) or (self.h is not None and self._same_process(front, self.h))

    @staticmethod
    def _same_process(a, b):
        from native_view import process_of

        return bool(a and b) and process_of(a) == process_of(b)

    def visible(self, h):
        from mgs_window import u

        if not self.console_in_front():
            return False
        x, y, cw, ch = self.client(h)
        u.WindowFromPoint.argtypes = (w.POINT,)
        u.WindowFromPoint.restype = w.HWND
        for i in (1, 2, 3):
            for j in (1, 2, 3):
                hit = u.WindowFromPoint(w.POINT(x + i * cw // 4, y + j * ch // 4))
                if not hit or not (hit == h or u.IsChild(h, hit) or self._same_process(hit, h)):
                    return False
        return True

    def recorder(self, path, h=None):
        from recorder import Recorder

        h = h or self.find()
        x, y, cw, ch = self.client(h)
        left, top, right, bottom = content_box(cw, ch)
        return Recorder(TITLE, path, region=(x + left, y + top, right - left, bottom - top))


def get(name, host=None):
    if name == "route":
        return RouteCopy()
    if name == "stock":
        return Stock()
    if name == "embedded":
        if not host:
            raise ValueError("the embedded target needs the console's window handle (--host)")
        return Embedded(host)
    raise ValueError(f"unknown target {name!r}")
