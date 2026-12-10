"""Metadata-only readiness output for an exact foreground standalone game window."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import io
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def observe(game_pid: int, seconds: float, profile: str = "AetherWindowed") -> dict:
    sys.path[:0] = [str(_ROOT / "agent-eval"), str(_ROOT / "agent-eval" / "live")]
    from mgs_window import exact, pid, title, u, windows
    from PIL import ImageGrab

    if profile == "GogStock":
        return observe_stock(game_pid, seconds, ImageGrab)
    from probe_mgs_frame import inspect
    from scene_watch import classify

    deadline = time.monotonic() + seconds
    status, detail = "NO_GAME_WINDOW", "No window owned by the pinned game PID appeared before the deadline."
    last = None
    prev_digest = None
    while time.monotonic() < deadline:
        matches = [
            h
            for h, caption, visible, minimized in windows()
            if caption == "Metal Gear Solid PC" and visible and not minimized and pid(h) == game_pid
        ]
        if len(matches) > 1:
            return {
                "status": "AMBIGUOUS_WINDOW",
                "detail": "Multiple exact game windows; no input permitted.",
                "window": None,
            }
        if len(matches) == 1:
            h = matches[0]
            last = {"hwnd": h, "pid": game_pid, "foreground": u.GetForegroundWindow() == h}
            if not last["foreground"]:
                status, detail = (
                    "GAME_NOT_FOREGROUND",
                    "Bring the visible standalone Metal Gear Solid window to the foreground.",
                )
                prev_digest = None
            elif u.GetAncestor(h, 2) != h:
                status, detail = "NOT_STANDALONE", "The verified game is not a standalone top-level window."
                prev_digest = None
            else:
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        rect, origin = inspect(h)
                    frame = ImageGrab.grab(window=h)
                    if not any(hi - lo >= 12 for lo, hi in frame.getextrema()):
                        frame = visible_pixels(u, h, rect, origin, ImageGrab)
                    if (
                        u.GetForegroundWindow() != h
                        or not exact(h)
                        or pid(h) != game_pid
                        or title(h) != "Metal Gear Solid PC"
                    ):
                        status, detail = "WINDOW_CHANGED", "Game lost foreground or identity during capture."
                        prev_digest = None
                    elif frame.size != (800, 600):
                        status, detail = (
                            "UNEXPECTED_FRAME_SIZE",
                            "The exact-window capture is not the tested 800x600 profile.",
                        )
                        last["frame_size"] = list(frame.size)
                        prev_digest = None
                    else:
                        scene = classify(frame)["label"]
                        last["scene"] = scene
                        digest = hashlib.blake2s(frame.resize((160, 120)).tobytes()).digest()
                        status = _visual_status(scene, digest, prev_digest)
                        detail = _VISUAL_DETAILS[status]
                        prev_digest = None if scene == "black" else digest
                        if status == "WINDOW_READY":
                            break
                except (OSError, RuntimeError, ValueError):
                    status, detail = "CAPTURE_FAILED", "The exact-window pixel probe could not capture a valid frame."
                    prev_digest = None
        else:
            status, detail = "NO_GAME_WINDOW", "The pinned game PID no longer owns a visible standalone window."
            last = prev_digest = None
        time.sleep(min(0.16, max(0.0, deadline - time.monotonic())))
    return {"status": status, "detail": detail, "window": last}


def _visual_status(scene: str, digest: bytes, previous: bytes | None) -> str:
    if scene == "black":
        return "BLACK_FRAME"
    if previous is None or digest == previous:
        return "STATIC_OR_UNCONFIRMED_FRAME"
    return "WINDOW_READY"


_VISUAL_DETAILS = {
    "BLACK_FRAME": "The exact game window rendered black during the readiness probe.",
    "STATIC_OR_UNCONFIRMED_FRAME": "The exact game returned no confirmed advancing, nonblack frame.",
    "WINDOW_READY": "Verified exact foreground game and advancing nonblack pixels; no bot input was sent.",
}


def visible_pixels(user, hwnd, rect, origin, image_grab):
    """Desktop capture is allowed only when every sample point hits the exact game."""
    user.WindowFromPoint.argtypes = (wintypes.POINT,)
    user.WindowFromPoint.restype = wintypes.HWND
    if user.GetForegroundWindow() != hwnd or not all(
        user.WindowFromPoint(wintypes.POINT(origin.x + rect.right * i // 4, origin.y + rect.bottom * j // 4)) == hwnd
        for i in (1, 2, 3)
        for j in (1, 2, 3)
    ):
        raise RuntimeError("game client is obscured or lost focus")
    frame = image_grab.grab(bbox=(origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom))
    if user.GetForegroundWindow() != hwnd:
        raise RuntimeError("game lost focus during capture")
    return frame


def observe_stock(game_pid: int, seconds: float, image_grab) -> dict:
    """Check the untouched GOG install, without applying the 800x600 bot profile."""
    import psutil
    from mgs_window import pid, title, u

    exe = Path(os.environ["ProgramFiles"]) / "GOG Galaxy" / "Games" / "Metal Gear Solid" / "mgsi.exe"
    try:
        live_exe = Path(psutil.Process(game_pid).exe())
    except psutil.Error:
        live_exe = None
    if live_exe is None or exe.resolve() != live_exe.resolve():
        return {"status": "BUILD_MISMATCH", "detail": "Stock GOG process identity was not verified.", "window": None}
    stop = time.monotonic() + seconds
    result = {"status": "GAME_NOT_FOREGROUND", "detail": "Stock GOG game is not foreground.", "window": None}
    while time.monotonic() < stop:
        h = u.GetForegroundWindow()
        if h and pid(h) == game_pid and title(h) == "Metal Gear Solid PC":
            rect, origin = wintypes.RECT(), wintypes.POINT()
            try:
                if not u.GetClientRect(h, ctypes.byref(rect)) or not u.ClientToScreen(h, ctypes.byref(origin)):
                    raise RuntimeError("cannot locate game pixels")
                frame = visible_pixels(u, h, rect, origin, image_grab)
                metadata = {"pid": game_pid, "foreground": True, "frame_size": list(frame.size)}
                if any(hi - lo >= 40 for lo, hi in frame.getextrema()):
                    return {
                        "status": "STOCK_VIDEO_READY",
                        "detail": "Visible game pixels confirmed; bot profile not armed.",
                        "window": metadata,
                    }
                result = {"status": "BLACK_FRAME", "detail": "Stock game client is black.", "window": metadata}
            except (OSError, RuntimeError, ValueError):
                result = {"status": "CAPTURE_FAILED", "detail": "Could not read stock game client.", "window": None}
        time.sleep(min(0.16, max(0.0, stop - time.monotonic())))
    return result


def main() -> None:
    try:
        game_pid, seconds = int(sys.argv[1]), float(sys.argv[2])
        if not game_pid > 0 or not 0 < seconds <= 60:
            raise ValueError("invalid probe bounds")
        profile = sys.argv[3] if len(sys.argv) == 4 else "AetherWindowed"
        if profile not in {"AetherWindowed", "GogStock"}:
            raise ValueError("unsupported launch profile")
        print(json.dumps(observe(game_pid, seconds, profile), ensure_ascii=True))
    except ImportError:
        print(
            json.dumps(
                {
                    "status": "PROBE_UNAVAILABLE",
                    "detail": "Readiness dependencies are missing from the Aether environment.",
                    "window": None,
                }
            )
        )


if __name__ == "__main__":
    main()
