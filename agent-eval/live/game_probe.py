"""In-game input delivery and neutral-release probe (MSI only, needs the running GOG PC game window).

From GAME OVER with CONTINUE selected: press START (Return) through the latched output, confirm the dock spawn
on screen, then send short bounded pulses for each direction and the crouch key. For every pulse it records
key-down -> first on-screen change (cue -> response) and key-up -> last on-screen change (neutral release).
A focus-loss case holds a direction, moves the foreground to a decoy window, comes back, and reports whether the
game still behaved as if the key were held before and after the re-arm release sweep.

Usage: python game_probe.py <hwnd> <evidence_dir> [--record <mp4>]
Writes <evidence_dir>/game-probe.json. Frames stay in memory; nothing is saved but numbers.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]

from mgs_dock_brain import scene_motion  # noqa: E402
from mgs_intel import load_intel  # noqa: E402
from mgs_scene_retry import Stable, continue_selected, dock_spawn  # noqa: E402
from mgs_window import exact  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from probe_mgs_frame import capture  # noqa: E402
from recorder import Recorder  # noqa: E402
from winfocus import bring_to_front, u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

MOVE = 0.005


def quiet_capture(hwnd):
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        return capture(hwnd)


def main():
    hwnd = int(sys.argv[1])
    evidence = Path(sys.argv[2])
    evidence.mkdir(parents=True, exist_ok=True)
    rec_path = sys.argv[sys.argv.index("--record") + 1] if "--record" in sys.argv else None
    if not exact(hwnd):
        raise SystemExit("not the expected game window")
    _, keys, _, intel_hash = load_intel()

    def focused():
        return u.GetForegroundWindow() == hwnd

    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    frame = lambda: quiet_capture(hwnd)  # noqa: E731
    log = {"intel_sha256": intel_hash, "keys": keys, "events": [], "pulses": []}
    t0 = time.perf_counter()

    def ev(kind, **kw):
        log["events"].append(dict(t=round(time.perf_counter() - t0, 3), kind=kind, **kw))

    rec = Recorder("Metal Gear Solid PC", rec_path) if rec_path else None
    if rec:
        ev("record_start", ok=rec.start(), path=rec_path)
    try:
        if not bring_to_front(hwnd, 2.0):
            raise SystemExit("could not focus game")
        out.arm("probe")
        ev("armed")
        im = frame()
        if continue_selected(im):
            ev("continue_screen")
            out.apply(GamepadFrame(buttons=frozenset({"START"})))
            time.sleep(0.12)
            out.neutral()
            t_press = time.perf_counter()
            stable, ok = Stable(3), False
            while time.perf_counter() - t_press < 25:
                if stable.check(dock_spawn(frame())):
                    ok = True
                    break
                time.sleep(0.1)
            ev("dock_spawn", verified=ok, after_s=round(time.perf_counter() - t_press, 2))
            if not ok:
                raise SystemExit("dock spawn not verified")
        elif dock_spawn(im):
            ev("dock_spawn", verified=True, after_s=0)
        else:
            raise SystemExit("neither CONTINUE nor dock spawn on screen")
        time.sleep(1.5)  # spawn settles

        def pulse(button, hold):
            base = frame()
            # idle noise floor: motion between two frames with no input
            time.sleep(0.05)
            idle = scene_motion(base, frame())
            prev = frame()
            t_down = time.perf_counter()
            out.apply(GamepadFrame(buttons=frozenset({button})))
            first = None
            samples = []
            while time.perf_counter() - t_down < hold:
                f = frame()
                m = scene_motion(prev, f)
                samples.append((time.perf_counter() - t_down, m))
                if first is None and m >= MOVE:
                    first = time.perf_counter() - t_down
                prev = f
            out.neutral()
            t_up = time.perf_counter()
            last = None
            still = 0
            while time.perf_counter() - t_up < 1.2:
                f = frame()
                m = scene_motion(prev, f)
                if m >= MOVE:
                    last = time.perf_counter() - t_up
                    still = 0
                else:
                    still += 1
                prev = f
            total = scene_motion(base, prev)
            row = dict(button=button, vk=keys.get(button), hold_s=hold, idle_motion=round(idle, 4),
                       down_to_first_change_ms=round(first * 1000, 1) if first is not None else None,
                       up_to_last_change_ms=round(last * 1000, 1) if last is not None else 0.0,
                       net_motion=round(total, 4), frames=len(samples),
                       moved=first is not None)  # fmt: skip
            log["pulses"].append(row)
            ev("pulse", **row)
            time.sleep(0.4)
            return row

        for button, back in (("DPAD_UP", "DPAD_DOWN"), ("DPAD_RIGHT", "DPAD_LEFT")):
            pulse(button, 0.35)
            pulse(back, 0.35)
        pulse("SOUTH", 0.3)  # crouch
        pulse("SOUTH", 0.3)  # stand

        # Focus loss inside the game: hold a direction, lose focus, come back.
        decoy = subprocess.Popen([sys.executable, str(HERE / "input_fixture.py"), "receive",
                                  "Aether Input Fixture DECOY", str(evidence / "decoy.log")])  # fmt: skip
        time.sleep(1.5)
        dh = u.FindWindowW(None, "Aether Input Fixture DECOY")
        bring_to_front(hwnd, 2.0)
        out.arm("focus-case")
        base = frame()
        out.apply(GamepadFrame(buttons=frozenset({"DPAD_UP"})))
        time.sleep(0.15)
        t_int = time.perf_counter()
        bring_to_front(dh, 1.0)
        detected = not out.ok()
        ev("focus_lost", detected=detected, detect_ms=round((time.perf_counter() - t_int) * 1000, 1))
        time.sleep(0.6)
        bring_to_front(hwnd, 2.0)
        time.sleep(0.25)
        a = frame()
        time.sleep(0.4)
        b = frame()
        held_after_refocus = scene_motion(a, b)
        out.arm("refocus")  # release sweep
        time.sleep(0.25)
        c = frame()
        time.sleep(0.4)
        d = frame()
        after_sweep = scene_motion(c, d)
        out.stop("probe end")
        log["focus_loss"] = dict(detected=detected, motion_after_refocus=round(held_after_refocus, 4),
                                 stuck_after_refocus=held_after_refocus >= MOVE,
                                 motion_after_sweep=round(after_sweep, 4), stuck_after_sweep=after_sweep >= MOVE,
                                 net_motion=round(scene_motion(base, d), 4))  # fmt: skip
        ev("focus_case", **log["focus_loss"])
        decoy.terminate()
    finally:
        out.stop("exit")
        adapter.close()
        if rec:
            log["recording"] = rec.stop()
        log["refused_frames"] = out.refused
        (evidence / "game-probe.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    print(json.dumps({k: log[k] for k in ("pulses", "focus_loss") if k in log}, indent=1))


if __name__ == "__main__":
    main()
