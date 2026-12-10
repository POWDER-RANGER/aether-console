"""Capture only the exact approved Metal Gear game HWND for offline model analysis."""

import base64
import ctypes as c
import io
import json
import sys
from ctypes import wintypes as w

from mgs_window import exact, pid, title, u
from PIL import ImageGrab


def inspect(hwnd):
    if not exact(hwnd) or title(hwnd) != "Metal Gear Solid PC":
        raise RuntimeError("Active game identity not verified")
    rect = w.RECT()
    if not u.GetClientRect(hwnd, c.byref(rect)):
        raise RuntimeError("Cannot get client rectangle")
    pt = w.POINT()
    if not u.ClientToScreen(hwnd, c.byref(pt)):
        raise RuntimeError("Cannot resolve game position")
    print(
        json.dumps(
            dict(
                pid=pid(hwnd),
                hwnd=hwnd,
                root=u.GetAncestor(hwnd, 2),
                foreground=u.GetForegroundWindow(),
                visible=bool(u.IsWindowVisible(hwnd)),
                size=[rect.right, rect.bottom],
                origin=[pt.x, pt.y],
            )
        ),
        flush=True,
    )
    return rect, pt


def capture(hwnd):
    r, p = inspect(hwnd)
    if not u.IsWindowVisible(hwnd) or r.right < 100 or r.bottom < 100:
        raise RuntimeError("Game is not visible")
    game_root = u.GetAncestor(hwnd, 2)
    # Window-targeted capture first. Fallback samples the visible client only if foreground and unoccluded at all probe points.
    im = ImageGrab.grab(window=hwnd).convert("RGB")
    if max(hi - lo for lo, hi in im.getextrema()) >= 12:
        return im

    class P(w.POINT):
        pass

    u.WindowFromPoint.argtypes = (w.POINT,)
    u.WindowFromPoint.restype = w.HWND
    if game_root != u.GetAncestor(u.GetForegroundWindow(), 2):
        return im
    for i, j in [(1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2), (1, 3), (2, 3), (3, 3)]:
        if u.WindowFromPoint(w.POINT(p.x + i * r.right // 4, p.y + j * r.bottom // 4)) != hwnd:
            return im
    return ImageGrab.grab(bbox=(p.x, p.y, p.x + r.right, p.y + r.bottom)).convert("RGB")


if __name__ == "__main__":
    hwnd = int(sys.argv[1])
    im = capture(hwnd)
    im.thumbnail((320, 240))
    print("extrema", im.getextrema())
    b = io.BytesIO()
    im.save(b, "JPEG", quality=65)
    print("FRAME " + base64.b64encode(b.getvalue()).decode())
