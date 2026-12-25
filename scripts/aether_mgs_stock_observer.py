"""Observe the standalone GOG window. No inputs, embedding, or game memory."""
import ctypes as c
import time
from ctypes import wintypes as w
from pathlib import Path

import psutil
from PIL import Image, ImageGrab
from aether_mgs_scene_watch import classify

u = c.windll.user32
for name, restype, args in (
    ("GetForegroundWindow", w.HWND, ()),
    ("GetAncestor", w.HWND, (w.HWND, w.UINT)),
    ("WindowFromPoint", w.HWND, (w.POINT,)),
    ("GetWindowThreadProcessId", w.DWORD, (w.HWND, c.POINTER(w.DWORD))),
    ("GetClientRect", w.BOOL, (w.HWND, c.POINTER(w.RECT))),
    ("ClientToScreen", w.BOOL, (w.HWND, c.POINTER(w.POINT))),
    ("GetWindowTextW", c.c_int, (w.HWND, w.LPWSTR, c.c_int)),
):
    fn = getattr(u, name)
    fn.restype, fn.argtypes = restype, args

TIPS = {
    "dock_spawn": "Dock spawn candidate. Look for the low pipe and dry path to cover. Avoid puddle noise.",
    "alert": "Possible Alert. Break line of sight in-game; don't assume the radar is safe to follow.",
    "continue": "Possible Continue screen. Use your own controls if you want to retry.",
    "no_radar": "No reliable radar cue. This may be a menu, cutscene, or transition. Don't assume a stage clear.",
    "black": "Game frame is black. No scene or input recommendation.",
    "play": "Radar-like pixels detected. Current visit is unconfirmed.",
}


def normalize(frame):
    width, height = frame.size
    cw, ch = min(width, round(height * 4 / 3)), min(height, round(width * 3 / 4))
    x, y = (width - cw) // 2, (height - ch) // 2
    return frame.crop((x, y, x + cw, y + ch)).resize((800, 600), Image.Resampling.LANCZOS)


def observe(executable):
    hwnd = u.GetForegroundWindow()
    if not hwnd or u.GetAncestor(hwnd, 2) != hwnd:
        return None
    caption, owner = c.create_unicode_buffer(128), w.DWORD()
    u.GetWindowTextW(hwnd, caption, len(caption))
    if caption.value != "Metal Gear Solid PC":
        return None
    u.GetWindowThreadProcessId(hwnd, c.byref(owner))
    try:
        if Path(psutil.Process(owner.value).exe()).resolve() != executable.resolve():
            return None
        rect, origin = w.RECT(), w.POINT()
        if not u.GetClientRect(hwnd, c.byref(rect)) or not u.ClientToScreen(hwnd, c.byref(origin)):
            return None
        if rect.right < 320 or rect.bottom < 240:
            return None
        if any(u.WindowFromPoint(w.POINT(origin.x + rect.right*x//4,
                                         origin.y + rect.bottom*y//4)) != hwnd
               for x in (1, 2, 3) for y in (1, 2, 3)):
            return None
        frame = ImageGrab.grab(bbox=(origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom))
        if u.GetForegroundWindow() != hwnd:
            return None
        if Path(psutil.Process(owner.value).exe()).resolve() != executable.resolve():
            return None
        frame = normalize(frame)
    except (OSError, RuntimeError, ValueError, psutil.Error):
        return None
    label = classify(frame)["label"]
    return time.monotonic(), owner.value, label
