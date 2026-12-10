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


def get(name):
    if name == "route":
        return RouteCopy()
    if name == "stock":
        return Stock()
    raise ValueError(f"unknown target {name!r}")
