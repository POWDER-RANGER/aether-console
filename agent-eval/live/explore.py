"""Operator-driven bounded exploration that builds the radar map (observation import for a Game Pack).

python explore.py <hwnd> <map_dir> <moves...>
  moves: U|D|L|R<seconds> (walk), C (crouch toggle), K (knock/action tap), W<seconds> (wait), X (Continue)
         P<name> (store the current map position as a named point), N (start a new map at this spot)
Every step is focus-checked through the latched output and stops on alert. After the moves it saves the map,
a screenshot (operator review only, outside the repository) and prints position, label and cone count.
"""

import contextlib
import io
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]

from mgs_intel import load_intel  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from probe_mgs_frame import capture  # noqa: E402
from radar_map import RadarMap, RadarSpec  # noqa: E402
from scene_watch import classify  # noqa: E402
from winfocus import bring_to_front, u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

SPEC = RadarSpec((587, 40, 760, 170))
DIR = {"U": "DPAD_UP", "D": "DPAD_DOWN", "L": "DPAD_LEFT", "R": "DPAD_RIGHT"}


def main():
    h = int(sys.argv[1])
    mdir = Path(sys.argv[2])
    moves = sys.argv[3:]
    _, keys, _, _ = load_intel()
    keys = dict(keys)
    keys.setdefault("EAST", 32)
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)

    def grab():
        with contextlib.redirect_stdout(io.StringIO()):
            return capture(h)

    rm = RadarMap.load(mdir, SPEC) if (mdir / "radar-map.json").exists() else RadarMap(SPEC)
    bring_to_front(h, 2.0)
    out.arm("explore")
    im = grab()
    if rm.pos is None and (mdir / "radar-map.json").exists():
        f = rm.relocate(im)
        print("relocated", f)
    else:
        rm.update(im)
    log = []

    def track(dur):
        end = time.monotonic() + dur
        while time.monotonic() < end:
            im = grab()
            rm.update(im)
            m = classify(im)
            if m["label"] == "alert":
                return "alert"
        return None

    try:
        for mv in moves:
            k, arg = mv[0], mv[1:]
            if k in DIR:
                out.apply(GamepadFrame(buttons=frozenset({DIR[k]})))
                why = track(float(arg))
                out.neutral()
                track(0.25)
                log.append((mv, rm.pos, why))
                if why == "alert":
                    print("ALERT, stopping")
                    break
            elif k == "C":
                out.apply(GamepadFrame(buttons=frozenset({"SOUTH"})))
                time.sleep(0.15)
                out.neutral()
                track(0.4)
            elif k == "K":
                out.apply(GamepadFrame(buttons=frozenset({"EAST"})))
                time.sleep(0.12)
                out.neutral()
                track(0.3)
            elif k == "W":
                track(float(arg))
            elif k == "X":
                out.apply(GamepadFrame(buttons=frozenset({"START"})))
                time.sleep(0.12)
                out.neutral()
                time.sleep(1.0)
            elif k == "P":
                rm.points[arg] = list(rm.pos)
            elif k == "N":
                rm = RadarMap(SPEC)
                rm.update(grab())
    finally:
        out.stop("done")
        adapter.close()
    im = grab()
    m = classify(im)
    xs, _ = rm.cones_world(im) if rm.pos else ([], [])
    rm.save(mdir)
    shot = mdir / "last.png"
    im.save(shot)
    print(json.dumps({"pos": rm.pos, "label": m["label"], "cone_px": int(len(xs)), "log": log, "points": rm.points}))


if __name__ == "__main__":
    main()
