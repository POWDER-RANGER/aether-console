"""Input delivery and neutral-release fixture (Windows, SYNTHETIC receiver windows, no game).

Drives the same KeyboardMouseAdapter and the same MGS PC key mapping the dock brains use, into a small
receiver window that timestamps every KeyPress/KeyRelease/FocusIn/FocusOut with QueryPerformanceCounter
(time.perf_counter on Windows, comparable across processes). A second "decoy" window stands in for the
window that takes focus away from the game.

Cases
  delivery    20 bounded pulses: send -> receipt latency, neutral -> release latency, no stray events
  focus_loss  10 holds; the decoy takes the foreground mid-hold. Measures detection, what the target
              received (key-up or not) and whether any key-down reached the decoy
  stop        10 holds; a STOP latch is set mid-hold. Measures STOP -> release at the target
  no_replay   after STOP, stale frames are offered to the output; none may reach the target until re-armed

Usage:
  python input_fixture.py drive <evidence_dir>
  (the driver starts its own receivers with `python input_fixture.py receive <title> <log>`)
"""

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]


def receive(title, log):
    import tkinter as tk

    out = open(log, "a", encoding="utf-8")

    def rec(kind, e=None):
        out.write(json.dumps({"t": time.perf_counter(), "kind": kind, "key": getattr(e, "keysym", None)}) + "\n")
        out.flush()

    root = tk.Tk()
    root.title(title)
    root.geometry("360x160+40+40" if "target" in title.lower() else "360x160+420+40")
    tk.Label(root, text=title + "\nSYNTHETIC receiver", font=("Segoe UI", 14)).pack(expand=True)
    root.bind("<KeyPress>", lambda e: rec("down", e))
    root.bind("<KeyRelease>", lambda e: rec("up", e))
    root.bind("<FocusIn>", lambda e: rec("focus_in"))
    root.bind("<FocusOut>", lambda e: rec("focus_out"))
    rec("ready")
    root.mainloop()


def read(log):
    p = Path(log)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def drive(evidence):
    from output_guard import LatchedOutput
    from winfocus import bring_to_front, foreground, u

    from aether.control.intent import GamepadFrame
    from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

    evidence = Path(evidence)
    evidence.mkdir(parents=True, exist_ok=True)
    logs = {name: evidence / f"{name}.jsonl" for name in ("target", "decoy")}
    procs = []
    for name in logs:
        logs[name].unlink(missing_ok=True)
        procs.append(
            subprocess.Popen([sys.executable, __file__, "receive", f"Aether Input Fixture {name}", str(logs[name])])
        )
    hw = {}
    end = time.monotonic() + 15
    while time.monotonic() < end and len(hw) < 2:
        for name in logs:
            h = u.FindWindowW(None, f"Aether Input Fixture {name}")
            if h:
                hw[name] = int(h)
        time.sleep(0.1)
    if len(hw) < 2:
        raise SystemExit("receiver windows did not appear")
    time.sleep(0.5)

    def focused():
        return foreground() == hw["target"]

    # Same bindings as game-packs/mgs1/cargo-dock.intel.json (observed MSI PC controller options).
    keys = (("DPAD_UP", 38), ("DPAD_DOWN", 40), ("DPAD_LEFT", 37), ("DPAD_RIGHT", 220), ("SOUTH", 16), ("EAST", 32))
    adapter = KeyboardMouseAdapter(KbmMapping(keys, (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    sent = []
    result = {"label": "SYNTHETIC receiver windows; not game evidence", "cases": {}}

    def front(name):
        ok = bring_to_front(hw[name])
        time.sleep(0.15)
        return ok

    def hold(button, seconds, interrupt=None, at=0.15):
        """Runner-style hold: press, poll every 10 ms, release on stop/focus loss/time."""
        t_press = time.perf_counter()
        out.apply(GamepadFrame(buttons=frozenset({button})))
        t_int = None
        t_detect = None
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if interrupt and t_int is None and time.monotonic() >= until - seconds + at:
                t_int = time.perf_counter()
                interrupt()
            if not out.ok():
                t_detect = time.perf_counter()
                break
            time.sleep(0.01)
        t_neutral = time.perf_counter()
        out.neutral()
        return {
            "button": button,
            "t_press": t_press,
            "t_interrupt": t_int,
            "t_detect": t_detect,
            "t_neutral": t_neutral,
        }

    # ---- delivery
    assert front("target"), "could not focus target"
    out.arm("delivery")
    order = ["DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT", "SOUTH", "EAST"]
    for i in range(20):
        sent.append(("delivery", hold(order[i % len(order)], 0.25)))
        time.sleep(0.2)
    # ---- focus loss
    for _ in range(10):
        assert front("target")
        out.arm("focus_loss")
        s = hold("DPAD_RIGHT", 0.8, interrupt=lambda: bring_to_front(hw["decoy"], 0.5))
        time.sleep(0.3)
        front("target")
        s["t_rearm"] = time.perf_counter()
        out.arm("recover")  # release sweep must clear the key the target still thinks is held
        out.stop("end of case")
        sent.append(("focus_loss", s))
        time.sleep(0.3)
    # ---- stop
    for _ in range(10):
        assert front("target")
        out.arm("stop")
        sent.append(("stop", hold("DPAD_RIGHT", 0.8, interrupt=lambda: out.stop("STOP"))))
        time.sleep(0.3)
    # ---- no replay after STOP: stale frames offered after stop, then a fresh arm
    assert front("target")
    out.arm("no_replay")
    out.stop("STOP")
    t0 = time.perf_counter()
    for b in ("DPAD_RIGHT", "DPAD_UP", "SOUTH"):
        out.apply(GamepadFrame(buttons=frozenset({b})))
        time.sleep(0.05)
    out.neutral()
    t1 = time.perf_counter()
    time.sleep(0.4)
    for p in procs:
        p.terminate()
    time.sleep(0.3)

    ev = {n: read(logs[n]) for n in logs}

    def window(name, a, b, kind=None):
        return [e for e in ev[name] if a <= e["t"] <= b and (kind is None or e["kind"] == kind)]

    vk_names = {"DPAD_UP": "Up", "DPAD_DOWN": "Down", "DPAD_LEFT": "Left", "DPAD_RIGHT": "backslash",
                "SOUTH": "Shift_L", "EAST": "space"}  # fmt: skip
    rows = {"delivery": [], "focus_loss": [], "stop": []}
    for case, s in sent:
        nxt = s["t_neutral"] + 0.6
        downs = [e for e in window("target", s["t_press"] - 0.01, nxt, "down") if e["key"] == vk_names[s["button"]]]
        ups = [e for e in window("target", s["t_neutral"] - 0.01, nxt, "up") if e["key"] == vk_names[s["button"]]]
        row = {
            "press_ms": round((downs[0]["t"] - s["t_press"]) * 1000, 2) if downs else None,
            "release_ms": round((ups[0]["t"] - s["t_neutral"]) * 1000, 2) if ups else None,
            "target_down_events": len(downs),
        }
        if s["t_interrupt"] is not None:
            row["detect_ms"] = round(((s["t_detect"] or s["t_neutral"]) - s["t_interrupt"]) * 1000, 2)
            row["interrupt_to_target_release_ms"] = round((ups[0]["t"] - s["t_interrupt"]) * 1000, 2) if ups else None
            fo = window("target", s["t_interrupt"], nxt, "focus_out")
            row["target_focus_out_ms"] = round((fo[0]["t"] - s["t_interrupt"]) * 1000, 2) if fo else None
            row["decoy_key_downs"] = len(window("decoy", s["t_interrupt"], nxt, "down"))
            row["decoy_key_ups"] = len(window("decoy", s["t_interrupt"], nxt, "up"))
        if "t_rearm" in s:
            ups_after = [e for e in window("target", s["t_rearm"], s["t_rearm"] + 0.5, "up")
                         if e["key"] == vk_names[s["button"]]]  # fmt: skip
            row["rearm_release_ms"] = round((ups_after[0]["t"] - s["t_rearm"]) * 1000, 2) if ups_after else None
        rows[case].append(row)

    def summary(vals):
        v = [x for x in vals if x is not None]
        return {"n": len(v), "missing": len(vals) - len(v), "median": round(statistics.median(v), 2) if v else None,
                "max": round(max(v), 2) if v else None}  # fmt: skip

    for case, rs in rows.items():
        result["cases"][case] = {
            "rows": rs,
            "press_ms": summary([r["press_ms"] for r in rs]),
            "release_ms": summary([r["release_ms"] for r in rs]),
        }
        if case != "delivery":
            c = result["cases"][case]
            c["detect_ms"] = summary([r["detect_ms"] for r in rs])
            c["interrupt_to_target_release_ms"] = summary([r["interrupt_to_target_release_ms"] for r in rs])
            c["decoy_key_downs"] = sum(r["decoy_key_downs"] for r in rs)
            if case == "focus_loss":
                c["rearm_release_ms"] = summary([r.get("rearm_release_ms") for r in rs])
    result["cases"]["no_replay"] = {
        "target_key_downs_after_stop": len(window("target", t0, t1 + 0.3, "down")),
        "refused_frames": out.refused,
    }
    result["adapter_stats"] = adapter.stats
    (evidence / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    brief = {k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in result["cases"].items()}
    print(json.dumps(brief, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "receive":
        receive(sys.argv[2], sys.argv[3])
    else:
        drive(
            sys.argv[2]
            if len(sys.argv) > 2
            else os.path.join("evidence", "input-fixture", time.strftime("%Y%m%dT%H%M%S"))
        )
