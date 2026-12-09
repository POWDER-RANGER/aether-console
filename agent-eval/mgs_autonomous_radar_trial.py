"""NitroGen autonomous MGS trial. Game-only input, memory-only frames."""

import ctypes
import hashlib
import io
import json
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mgs_window import u
from nitrogen.shared import BUTTON_ACTION_TOKENS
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
KEYS = {"DPAD_UP": 38, "DPAD_DOWN": 40, "DPAD_LEFT": 37, "DPAD_RIGHT": 220, "SOUTH": 16}
adapter = KeyboardMouseAdapter(KbmMapping(tuple(KEYS.items()), (), ()), focus=focused)
budget = 75.0
deadline = time.monotonic() + budget
counts = {"decision": 0, "model_direction": 0, "crawl": 0, "radar_wait": 0, "neutral": 0, "emitted": 0}
last_crawl = 0.0
crawl_active = False
t0 = time.monotonic()
reason = "time_budget"


def radar_block(im, action):
    # Crop calibrated in game-client coordinates, not desktop coordinates.
    a = np.asarray(im.resize((320, 240))).astype(np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(a, 2, 0)
    if np.count_nonzero((r > 85) & (r > 2 * g + 25) & (r > 2 * b + 25)) > 80:
        return "alert"
    cone = (b > 59) & (g > 47) & (b - r > 24) & (g - r > 21)
    # Avoid the immediate path if a cyan vision cone covers multiple pixels.
    dirs = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
    if action not in dirs:
        return None
    y, x = np.indices(cone.shape)
    x = x - 35
    y = y - 26
    dx, dy = dirs[action]
    along = x * dx + y * dy
    across = x * dy - y * dx
    if np.count_nonzero(cone & (along >= 0) & (along <= 12) & (abs(across) <= 4)) >= 6:
        return "cone"
    return None


def frame():
    with redirect_stdout(io.StringIO()):
        return capture(hwnd)


def game_over(im):
    a = np.asarray(im.resize((160, 120))).astype(np.int16)
    outside = np.concatenate((a[:36].ravel(), a[82:].ravel()))
    q = a[41:72]
    return np.mean(outside) < 1 and np.count_nonzero((q[:, :, 1] > 20) & (q[:, :, 0] < 10)) > 45


u.GetAsyncKeyState(0x1B)
try:
    with torch.inference_mode():
        while time.monotonic() < deadline and not stopped():
            im = frame()
            if game_over(im):
                reason = "game_over"
                break
            if max(hi - lo for lo, hi in im.getextrema()) < 22:
                time.sleep(0.15)
                continue
            if radar_block(im, None) == "alert":
                reason = "alert"
                break
            ts = time.monotonic()
            with redirect_stdout(io.StringIO()):
                a = s.predict(im)
            j = np.asarray(a["j_left"]).reshape(-1, 2)
            b = np.asarray(a["buttons"]).reshape(-1, len(BUTTON_ACTION_TOKENS))
            if not np.isfinite(j).all() or not np.isfinite(b).all():
                reason = "invalid_prediction"
                break
            scores = np.mean(b[:5], axis=0)
            dirs = list(KEYS)[:4]
            action = max(dirs, key=lambda k: scores[BUTTON_ACTION_TOKENS.index(k)])
            origin = "model_dpad"
            if scores[BUTTON_ACTION_TOKENS.index(action)] < 0.55:
                x, y = np.median(j[:5], axis=0)
                origin = "model_stick_to_dpad"
                action = (
                    None
                    if max(abs(x), abs(y)) < 0.25
                    else (
                        ("DPAD_RIGHT" if x > 0 else "DPAD_LEFT")
                        if abs(x) > abs(y)
                        else ("DPAD_DOWN" if y > 0 else "DPAD_UP")
                    )
                )
            want = bool(scores[BUTTON_ACTION_TOKENS.index("SOUTH")] >= 0.60)
            crawl = want and not crawl_active and time.monotonic() - last_crawl > 1.7
            crawl_active = want
            counts["decision"] += 1
            counts["model_direction"] += int(action is not None)
            guard = radar_block(frame(), action) if (action or crawl) and not stopped() else None
            if guard == "alert":
                reason = "alert"
                break
            if guard == "cone":
                counts["radar_wait"] += 1
                crawl = False
                action = None
            keys = {action} if action else set()
            if crawl:
                keys.add("SOUTH")
                last_crawl = time.monotonic()
                counts["crawl"] += 1
            if not stopped() and keys and time.monotonic() < deadline:
                try:
                    adapter.apply(GamepadFrame(buttons=frozenset(keys)))
                    counts["emitted"] += bool(adapter.keys_down)
                    until = min(deadline, time.monotonic() + 0.23)
                    while time.monotonic() < until and not stopped():
                        time.sleep(0.01)
                finally:
                    adapter.neutral()
            else:
                counts["neutral"] += 1
                time.sleep(0.08)
            if counts["decision"] % 8 == 0 or counts["decision"] <= 3:
                print(
                    "BOT",
                    json.dumps(
                        {
                            "step": counts["decision"],
                            "action": action,
                            "origin": origin,
                            "crawl": crawl,
                            "radar": guard,
                            "latency_ms": round((time.monotonic() - ts) * 1000),
                        }
                    ),
                    flush=True,
                )
        if stopped():
            reason = "escape_or_focus_loss"
finally:
    adapter.close()
print("RESULT", json.dumps(dict(counts, stop=reason, seconds=round(time.monotonic() - t0, 1))), flush=True)
