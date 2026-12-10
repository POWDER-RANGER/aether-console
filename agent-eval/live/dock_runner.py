"""Revised dock brain: fast loop, no model load. scene + radar -> bounded action -> check what changed.

python dock_runner.py <hwnd> --brain revised [--variant N]
Stops on: stop file, focus loss (latched), 15 s with no visible change (stall), time cap, Game Over (after
pressing Continue once it re-verifies the spawn and restarts the route from the top).
Never claims a clear; trials.py's observer decides from the screen.
"""

import contextlib
import io
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]

from mgs_dock_brain import scene_motion  # noqa: E402
from mgs_intel import load_intel  # noqa: E402
from mgs_scene_retry import Stable, dock_spawn  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from probe_mgs_frame import capture  # noqa: E402
from scene_watch import classify  # noqa: E402
from winfocus import u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STALL_S = 15.0
CAP_S = 400.0
VARIANT = int(sys.argv[sys.argv.index("--variant") + 1]) if "--variant" in sys.argv else 1
STOP = HERE / "dock_runner.stop"
DIRV = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}


def cone_block(im, action, reach=20):
    a = np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(a, 2, 0)
    cone = (b > 59) & (g > 47) & (b - r > 24) & (g - r > 21)
    if action not in DIRV:
        return False
    y, x = np.indices(cone.shape)
    x, y = x - 35, y - 26
    dx, dy = DIRV[action]
    along, across = x * dx + y * dy, x * dy - y * dx
    return int(np.count_nonzero(cone & (along >= 0) & (along <= reach) & (abs(across) <= 8))) >= 12


def main():
    h = int(sys.argv[1])
    route, keys, _, _ = load_intel()
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    t0 = time.monotonic()
    last_change = [t0]

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)

    def grab():
        with contextlib.redirect_stdout(io.StringIO()):
            return capture(h)

    prev = [grab()]

    def watch():
        """True while the run should continue. Updates the stall clock from visible change."""
        if STOP.exists() or not focused():
            return False
        if time.monotonic() - t0 > CAP_S:
            ev("stop", why="cap")
            return False
        im = grab()
        if scene_motion(prev[0], im) >= 0.004:
            last_change[0] = time.monotonic()
        prev[0] = im
        if time.monotonic() - last_change[0] > STALL_S:
            ev("stop", why="stall_15s")
            return False
        return True

    def hold(action, secs):
        out.apply(GamepadFrame(buttons=frozenset({action})))
        end = time.monotonic() + secs
        ok = True
        while time.monotonic() < end:
            if not watch() or classify(prev[0])["label"] == "alert":
                ok = False
                break
        out.neutral()
        return ok

    def hold_until_cut(action, limit):
        out.apply(GamepadFrame(buttons=frozenset({action})))
        end = time.monotonic() + limit
        ok, cut = True, False
        while time.monotonic() < end:
            a = prev[0]
            if not watch():
                ok = False
                break
            if scene_motion(a, prev[0]) >= 0.25:
                cut = True
                break
        out.neutral()
        time.sleep(0.8)
        prev[0] = grab()
        ev("cut" if cut else "no_cut")
        return ok

    def wait_clear(action, limit=8.0):
        end = time.monotonic() + limit
        n = 0
        while time.monotonic() < end and watch():
            if not cone_block(prev[0], action):
                return n
            n += 1
            time.sleep(0.08)
        return n

    def continue_if_game_over():
        if classify(prev[0])["label"] == "continue":
            ev("game_over")
            out.apply(GamepadFrame(buttons=frozenset({"START"})))
            time.sleep(0.12)
            out.neutral()
            st = Stable(3)
            end = time.monotonic() + 25
            while time.monotonic() < end:
                prev[0] = grab()
                if st.check(dock_spawn(prev[0])):
                    last_change[0] = time.monotonic()
                    ev("respawn")
                    return True
                time.sleep(0.1)
        return False

    try:
        out.arm("dock_runner")
        prev[0] = grab()
        if classify(prev[0])["label"] == "continue":
            if not continue_if_game_over():
                ev("stop", why="no_respawn")
                return
        ev("start", variant=VARIANT, waypoints=len(route))
        i = 0
        while i < len(route) and watch():
            w = route[i]
            act = w.action
            if classify(prev[0])["label"] in ("alert", "continue"):
                if continue_if_game_over():
                    i = 0
                    continue
                ev("stop", why="alert")
                break
            waited = wait_clear(act) if act in DIRV and getattr(w, "exposed", False) or i >= 9 else 0
            before = prev[0]
            secs = w.goal_s
            if w.name.startswith("Crawl"):
                # verified end condition instead of a fixed time: hold until the camera cuts or 14 s pass
                if not hold_until_cut(act, 14.0):
                    break
                i += 1
                ev("step", i=i - 1, id=w.name, action=act, until="cut")
                continue
            if not hold(act, secs):
                break
            time.sleep(0.12)
            prev[0] = grab()
            moved = scene_motion(before, prev[0])
            ev("step", i=i, id=w.name, action=act, secs=secs, waited=waited, moved=round(moved, 3))
            if act in DIRV and moved < 0.003:
                # blocked: one nudge in the same direction, then move on
                hold(act, 0.25)
            i += 1
        ev("route_end", index=i)
    finally:
        out.stop("exit")
        adapter.close()


if __name__ == "__main__":
    main()
