"""Replay a bounded directional/Cross chunk against an already verified MGS PC scene.
No state import, no disk recording, no game executable changes.
"""

import ctypes
import json
import sys
import time
from pathlib import Path

from mgs_window import exact, u
from probe_mgs_frame import capture

from aether.control.intent import GamepadFrame
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
u.GetAsyncKeyState.restype = ctypes.c_short
h = int(sys.argv[1])
start, end = map(int, sys.argv[3:5])
if end <= start or end - start > 240:
    raise SystemExit("Refusing more than 240 source frames")


def focus():
    return exact(h) and u.IsWindowVisible(h) and u.GetForegroundWindow() == h and u.GetAncestor(h, 2) == h


def stop():
    return not focus() or bool(u.GetAsyncKeyState(27) & 0x8001)


mapping = dict(DPAD_UP="UP", DPAD_DOWN="DOWN", DPAD_LEFT="LEFT", DPAD_RIGHT="RIGHT", SOUTH="SHIFT")


def translate(a, b):
    x, y = a[0] - 128, a[1] - 128
    threshold = max(36, 0.48 * max(abs(x), abs(y)))
    buttons = set()
    if abs(x) > threshold:
        buttons.add("DPAD_RIGHT" if x > 0 else "DPAD_LEFT")
    if abs(y) > threshold:
        buttons.add("DPAD_DOWN" if y > 0 else "DPAD_UP")
    for source in b:
        if source == "CROSS":
            buttons.add("SOUTH")
        elif source in ("UP", "DOWN", "LEFT", "RIGHT"):
            buttons.add("DPAD_" + source)
        else:
            raise ValueError("Not a movement-only segment: " + source)
    return GamepadFrame(buttons=frozenset(buttons))


j = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
runs = [
    (max(start, r["start_frame"]), min(end, r["end_frame_exclusive"]), translate(r["axes"], r["buttons"]))
    for r in j["runs"]
    if r["end_frame_exclusive"] > start and r["start_frame"] < end
]
if not runs or runs[0][0] != start or runs[-1][1] != end:
    raise RuntimeError("Bad source frame range")
u.GetAsyncKeyState(27)
if stop():
    raise RuntimeError("Target not ready")
im = capture(h)
if max(y - x for x, y in im.getextrema()) < 15 or stop():
    raise RuntimeError("Game image unavailable")
adapter = KeyboardMouseAdapter(KbmMapping.from_dict(mapping), focus=focus)
log = []
try:
    for a, b, f in runs:
        if stop():
            break
        adapter.apply(f)
        log.append([a, b, sorted(f.buttons), sorted(adapter.keys_down)])
        deadline = time.monotonic() + max(0.035, (b - a) / 60.0)
        while not stop() and time.monotonic() < deadline:
            time.sleep(0.007)
finally:
    adapter.close()
print("MAPPED_DOCK_PULSES " + json.dumps(log))
