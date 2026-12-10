"""Revised dock brain: fast loop, no model load. scene + radar -> bounded action -> check what changed.

python dock_runner.py <hwnd> --brain revised [--variant N] [--target route|stock]
Stops on: stop file, focus loss (latched), 15 s with no visible change (stall), time cap, Game Over (after
pressing Continue once it re-verifies the spawn and restarts the route from the top).
Every hold runs through hold_control.run_hold: the safety cues (stop file, focus, alert/Game Over, stall,
cap) are checked every 50 ms however long the hold is. The pipe crawl releases on the camera cut.
At exit a run record (models used: none) is written outside the repository by run_record.write_record.
Never claims a clear; trials.py's observer decides from the screen, and a run counts only at a visibly
playable Heliport.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]

from dock_plan import FrameFeed, hold_spec, is_crawl, outcome_of  # noqa: E402
from game_target import get as get_target  # noqa: E402
from game_target import keymap  # noqa: E402
from hold_control import HoldSpec, run_hold  # noqa: E402
from mgs_dock_brain import scene_motion  # noqa: E402
from mgs_intel import load_intel  # noqa: E402
from mgs_scene_retry import Stable, dock_spawn  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from run_record import ModelUse, write_record  # noqa: E402
from scene_watch import classify  # noqa: E402
from winfocus import u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STALL_S = 15.0
CAP_S = 400.0
STOP = HERE / "dock_runner.stop"
DIRV = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
GAME = "mgs1-cargo-dock"
MODELS = (ModelUse("policy", "none", "none", {"brain": "revised scripted route, no model load"}),)


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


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
    variant = int(arg("--variant", 1))
    target = get_target(arg("--target", "route"))
    route, keys, _, intel_hash = load_intel()
    keys = keymap(keys, target)
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    t0 = time.monotonic()
    state = {"why": None, "index": 0, "steps": 0, "holds": [], "game_overs": 0, "cuts": 0}

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)

    def stopped(why):
        if state["why"] is None:
            state["why"] = why
            ev("stop", why=why)
        return True

    feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
    if feed.wait_newer(0, timeout=3.0) is None:
        feed.stop()
        raise SystemExit("no frames from the game window")

    def frame():
        return feed.latest()[0]

    def label():
        return feed.latest()[1]

    def watch():
        """True while the run should continue. Reads the feed only; never grabs."""
        if STOP.exists():
            return not stopped("stop_file")
        if not focused():
            return not stopped("focus_loss")
        if time.monotonic() - t0 > CAP_S:
            return not stopped("cap")
        if feed.stalled(STALL_S):
            return not stopped("stall_15s")
        return True

    def scene_abort():
        return not watch() or label() in ("alert", "continue")

    def hold(spec, release_on_cut=False):
        started = time.monotonic()
        why, held, checks = run_hold(
            spec,
            {"stop": lambda: STOP.exists(), "focus": lambda: not focused(), "scene": scene_abort},
            (lambda: feed.cut_since(started)) if release_on_cut else None,
            time.monotonic,
            time.sleep,
            lambda a: out.apply(GamepadFrame(buttons=frozenset({a}))),
            out.neutral,
        )
        row = dict(action=spec.action, reason=spec.reason, end=why, held_s=round(held, 2), checks=checks)
        state["holds"].append(row)
        ev("hold", **row)
        return why

    def settle(seconds):
        """Wait, then return a frame captured after the wait (not one from before it)."""
        time.sleep(seconds)
        got = feed.wait_newer(feed.latest()[2], timeout=1.0)
        return got[0] if got else frame()

    def wait_clear(action, limit=8.0):
        end = time.monotonic() + limit
        n = 0
        while time.monotonic() < end and watch():
            if not cone_block(frame(), action):
                return n
            n += 1
            time.sleep(0.08)
        return n

    def continue_if_game_over():
        if label() == "continue":
            state["game_overs"] += 1
            ev("game_over")
            out.apply(GamepadFrame(buttons=frozenset({"START"})))
            time.sleep(0.12)
            out.neutral()
            st = Stable(3)
            end = time.monotonic() + 25
            seq = feed.latest()[2]
            while time.monotonic() < end:
                got = feed.wait_newer(seq, timeout=1.0)
                if got and st.check(dock_spawn(got[0])):
                    ev("respawn")
                    return True
                seq = got[2] if got else seq
        return False

    try:
        out.arm("dock_runner")
        if label() == "continue":
            if not continue_if_game_over():
                stopped("no_respawn")
                return
        ev("start", variant=variant, target=target.name, waypoints=len(route))
        i = 0
        while i < len(route) and watch():
            w = route[i]
            act = w.action
            if label() in ("alert", "continue"):
                if continue_if_game_over():
                    i = 0
                    continue
                stopped("alert")
                break
            waited = wait_clear(act) if act in DIRV and getattr(w, "exposed", False) or i >= 9 else 0
            before = frame()
            crawl = is_crawl(w.name)
            end = hold(hold_spec(w.name, act, w.goal_s), release_on_cut=crawl)
            if end.startswith("abort"):
                if label() == "continue" and continue_if_game_over():
                    i = 0
                    continue
                if state["why"] is None:
                    stopped(label() if end == "abort:scene" else end.split(":", 1)[1])
                break
            if crawl:
                state["cuts"] += end == "released"
                ev("cut" if end == "released" else "no_cut")
                settle(0.8)
                ev("step", i=i, id=w.name, action=act, until="cut", end=end)
            else:
                moved = scene_motion(before, settle(0.12))
                ev("step", i=i, id=w.name, action=act, secs=w.goal_s, waited=waited, moved=round(moved, 3))
                if act in DIRV and moved < 0.003:
                    # blocked: one nudge in the same direction, then move on
                    hold(HoldSpec(act, 0.25, reason="nudge after no visible movement"))
            state["steps"] += 1
            i += 1
            state["index"] = i
        ev("route_end", index=i)
    finally:
        out.stop("exit")
        adapter.close()
        feed.stop()
        outcome = outcome_of(state["why"], state["index"], len(route))
        try:
            path = write_record(GAME, "dock_runner-revised", list(MODELS), outcome,
                                extra=dict(target=target.name, variant=variant, intel_sha256=intel_hash,
                                           waypoint_index=state["index"], waypoints=len(route), steps=state["steps"],
                                           game_overs=state["game_overs"], crawl_cuts=state["cuts"],
                                           holds=state["holds"], refused_frames=out.refused,
                                           frames_captured=feed.seq, seconds=round(time.monotonic() - t0, 1),
                                           note="runner outcome only; a clear is decided from the screen"))  # fmt: skip
            ev("run_record", path=str(path), outcome=outcome)
        except Exception as e:  # the record must never hide the run's own result
            ev("run_record_failed", error=str(e)[:300])


if __name__ == "__main__":
    main()
