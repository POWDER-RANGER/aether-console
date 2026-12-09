"""NitroGen predicts on an approved live MGS window without controlling it."""

import ctypes
import hashlib
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

from mgs_window import u
from probe_mgs_frame import capture, exact
from probe_nitrogen import SHA, InferenceSession, np, torch

from aether.control.intent import GamepadFrame
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

hwnd = int(sys.argv[1])
checkpoint = Path(sys.argv[2])
play = "--bounded-play" in sys.argv[3:]
u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
u.GetAsyncKeyState.restype = ctypes.c_short


def focused():
    return (
        exact(hwnd) and u.IsWindowVisible(hwnd) and u.GetAncestor(hwnd, 2) == hwnd and u.GetForegroundWindow() == hwnd
    )


def stopped():
    return not focused() or bool(u.GetAsyncKeyState(0x1B) & 0x8001)


if not exact(hwnd):
    raise RuntimeError("Game target no longer matches")
with checkpoint.open("rb") as f:
    if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
        raise RuntimeError("Checkpoint digest mismatch")
if torch.serialization.get_unsafe_globals_in_checkpoint(checkpoint):
    raise RuntimeError("Unexpected pickle globals")
original = torch.load


def restricted(path, *args, **kwargs):
    if not isinstance(path, (str, Path)) or Path(path).resolve() != checkpoint.resolve():
        raise RuntimeError("Unexpected checkpoint")
    return original(path, *args, **dict(kwargs, weights_only=True, mmap=True))


with patch("torch.load", side_effect=restricted), patch("builtins.input", return_value=""):
    s = InferenceSession.from_ckpt(str(checkpoint), context_length=1)
accepted = []
directions = {"DPAD_UP": "UP", "DPAD_DOWN": "DOWN", "DPAD_LEFT": "LEFT", "DPAD_RIGHT": "RIGHT"}
adapter = KeyboardMouseAdapter(KbmMapping.from_dict(directions), focus=focused) if play else None
extended = "--extended" in sys.argv[3:]
limit = time.monotonic() + (24 if extended else 12)
with torch.inference_mode():
    try:
        for _ in range(22 if extended else 6):
            if play and (time.monotonic() >= limit or stopped()):
                break
            im = capture(hwnd)
            if max(hi - lo for lo, hi in im.getextrema()) < 15:
                time.sleep(0.4)
                continue
            start = time.perf_counter()
            a = s.predict(im)
            ms = (time.perf_counter() - start) * 1000
            left = np.asarray(a["j_left"]).reshape(-1, 2)
            b = np.asarray(a["buttons"])
            x, y = np.median(left[:5], axis=0)
            action = (
                None
                if max(abs(x), abs(y)) < 0.30
                else (
                    ("DPAD_RIGHT" if x > 0 else "DPAD_LEFT")
                    if abs(x) > abs(y)
                    else ("DPAD_DOWN" if y > 0 else "DPAD_UP")
                )
            )
            emitted = False
            if adapter and action and not stopped() and time.monotonic() < limit:
                try:
                    adapter.apply(GamepadFrame(buttons=frozenset({action})))
                    emitted = bool(adapter.keys_down)
                    end = min(time.monotonic() + 0.22, limit)
                    while time.monotonic() < end and not stopped():
                        time.sleep(0.01)
                finally:
                    adapter.apply(GamepadFrame.neutral())
            accepted.append(
                {
                    "milliseconds": ms,
                    "action_steps": len(left),
                    "reported_direction": action,
                    "pressed": emitted,
                    "first_left_xy": left[0].tolist(),
                    "peak_left_abs": float(np.abs(left).max()),
                    "button_shape": list(b.shape),
                }
            )
            if not play and len(accepted) == 3:
                break
    finally:
        if adapter:
            adapter.close()
print("LIVE_PREDICTIONS " + json.dumps(accepted), flush=True)
if not accepted:
    raise RuntimeError("No nonblank game frame; no decision")
