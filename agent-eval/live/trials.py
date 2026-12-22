"""Dock trial harness: same start for every brain, independent observer, recording, JSONL event log.

Precondition for every attempt: the game shows GAME OVER with CONTINUE selected (the documented respawn into the
Cargo Dock on the difficulty the save was played on). The brain under test presses Continue itself; the observer
independently confirms the dock spawn and watches for alerts, Game Over, scene breaks and a new playable scene.

Usage
  python trials.py --replay observations.jsonl  (offline proposals only; see tests/workbench/test_dock_replay.py)
  python trials.py <brain> <attempts> <evidence_dir> [--cap-s 360]
  brain: existing | revised | simple | agent   (agent = frame-based loop, agent_runner.py)

Every attempt writes <evidence_dir>/<stamp>_<brain>_attemptNN.jsonl and the recording
%USERPROFILE%/Videos/Aether-runs/<YYYY-MM-DD_HHMM>_<brain>_attemptNN.mp4 (never inside the repository).
A summary goes to <evidence_dir>/summary_<brain>.json.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
REPO = EVAL.parent
sys.path[:0] = [str(HERE), str(EVAL), str(REPO / "src")]

# Replay exits before loading native capture, recorder, or process controls.
if __name__ == "__main__" and sys.argv[1:2] == ["--replay"]:
    from dock_replay import replay

    replay(sys.argv[2])
    raise SystemExit(0)

from game_target import get as get_target  # noqa: E402
from mgs_window import exact  # noqa: E402
from probe_mgs_frame import capture  # noqa: E402
from recorder import Recorder, name  # noqa: E402
from scene_watch import Progress, classify  # noqa: E402
from winfocus import bring_to_front, u  # noqa: E402

TITLE = "Metal Gear Solid PC"
NITROGEN_PY = Path.home() / "Aether/NitroGen/.venv/Scripts/python.exe"
CHECKPOINT = Path.home() / "Aether/weights/ng.pt"


def _pid(h):
    from mgs_window import pid

    try:
        import psutil

        return psutil.Process(pid(h)).name()
    except Exception:
        return None


CAP_S = 360.0  # set from --cap-s in main(); the agent runner gets the same cap
TARGET = get_target(sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else "route")
# Accepted start screens. CONTINUE is the documented respawn; --from-spawn also accepts a fresh Dock spawn
# (New Game on Normal), the reset used when there is no save and no Game Over to continue from.
START_LABELS = {"continue", "dock_spawn"} if "--from-spawn" in sys.argv else {"continue"}


def find_game():
    if TARGET.name != "route":
        return TARGET.find()
    h = u.FindWindowW(None, TITLE)
    if not h or not exact(h):
        raise SystemExit("game window not found")
    return h


def frame(h):
    if TARGET.name != "route":
        return TARGET.frame(h)
    with contextlib.redirect_stdout(io.StringIO()):
        return capture(h)


def look(h):
    """Scene label, or 'unavailable' when the target refuses to read pixels (not foreground/occluded)."""
    try:
        return classify(frame(h))
    except RuntimeError as e:
        return {"label": "unavailable", "why": str(e)[:120]}


def brain_cmd(brain, h):
    if brain == "existing":
        return [str(NITROGEN_PY), "-u", str(EVAL / "mgs_autonomous_dock_brain.py"), str(h), str(CHECKPOINT),
                "--bounded-play"], EVAL  # fmt: skip
    if brain == "nav":
        return [sys.executable, "-u", str(HERE / "nav_runner.py"), str(h), "--target", TARGET.name,
                "--cap-s", str(CAP_S)], HERE  # fmt: skip
    if brain == "agent":
        return [sys.executable, "-u", str(HERE / "agent_runner.py"), str(h), "--target", TARGET.name,
                "--cap-s", str(CAP_S)], HERE  # fmt: skip
    return [sys.executable, "-u", str(HERE / "dock_runner.py"), str(h), "--brain", brain,
            "--target", TARGET.name], HERE  # fmt: skip


def recorder(brain, n, h):
    if TARGET.name == "route":
        return Recorder(TITLE, name(brain, n))
    return TARGET.recorder(name(f"{brain}-{TARGET.name}", n), h)


def wait_continue(h, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if look(h)["label"] == "continue":
            return True
        time.sleep(0.25)
    return False


def attempt(brain, n, evidence, cap_s, warmup=False):
    h = find_game()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_path = evidence / f"{stamp}_{brain}_attempt{n:02d}.jsonl"
    log = log_path.open("w", encoding="utf-8")
    t0 = time.monotonic()
    lock = threading.Lock()

    def write(kind, **kw):
        with lock:
            log.write(json.dumps(dict(t=round(time.monotonic() - t0, 3), wall=time.time(), kind=kind, **kw)) + "\n")
            log.flush()

    start = look(h)
    write("precondition", label=start["label"], target=TARGET.name, accepted=sorted(START_LABELS))
    if start["label"] not in START_LABELS and not warmup:
        write("skip", reason=f"game not on {'/'.join(sorted(START_LABELS))}")
        log.close()
        return {"attempt": n, "skipped": f"start screen was {start['label']}", "log": str(log_path)}
    rec = recorder(brain, n, h)
    write("record_start", ok=rec.start(), path=str(rec.path))
    if not bring_to_front(h, 2.0):
        write("focus_failed")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO / "src"), str(EVAL)]), PYTHONIOENCODING="utf-8")
    cmd, cwd = brain_cmd(brain, h)
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")  # fmt: skip
    write("brain_start", cmd=cmd[1:2] + cmd[3:], pid=proc.pid)

    def pump():
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                write("brain", line=line[:2000])

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    prog = Progress()
    counts = {"alerts": 0, "game_overs": 0, "spawns": 0}
    last_label = None
    last_fg = None
    cleared = None
    try:
        while time.monotonic() - t0 < cap_s:
            if proc.poll() is not None and time.monotonic() - t0 > 3:
                break
            fg = u.GetForegroundWindow()
            if fg != last_fg:
                write("foreground", hwnd=fg, game=fg == h, pid=_pid(fg))
                last_fg = fg
            m = look(h)
            t = round(time.monotonic() - t0, 3)
            if m["label"] != last_label:
                write("scene", **m)
                if m["label"] == "alert":
                    counts["alerts"] += 1
                if m["label"] == "continue" and last_label != "black":
                    counts["game_overs"] += 1
                if m["label"] == "dock_spawn" and last_label != "dock_spawn":
                    counts["spawns"] += 1
                last_label = m["label"]
            before = len(prog.events)
            got = prog.step(t, m)
            for ev in prog.events[before:]:
                write("progress", event=ev[1], at=ev[0])
            if got is not None and cleared is None:
                cleared = got
                # let the brain see it too and keep recording a little so the reviewer can confirm
                write("new_scene_candidate", at=got)
                time.sleep(4)
                break
            time.sleep(0.2)
    finally:
        if proc.poll() is None:
            stop = EVAL / "mgs_autonomous_dock_brain.stop" if brain == "existing" else HERE / "dock_runner.stop"
            stop.write_text("trial cap")
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            stop.unlink(missing_ok=True)
            write("brain_stopped", reason="cap or clear")
        reader.join(timeout=3)
        r = rec.stop()
        write("record_stop", **(r or {}))
    end_label = look(h)["label"]
    out = dict(attempt=n, brain=brain, seconds=round(time.monotonic() - t0, 1), new_scene_candidate=cleared,
               end_label=end_label, exit_code=proc.returncode, recording=r and r["path"], log=str(log_path),
               **counts)  # fmt: skip
    write("summary", **out)
    log.close()
    return out


def recover(h, timeout=150):
    """Return the game to CONTINUE without driving the route: wait (guards in an alert finish the run).
    Anything else is a manual intervention and is logged by the caller."""
    return wait_continue(h, timeout)


def main():
    brain, attempts, evidence = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
    cap_s = float(sys.argv[sys.argv.index("--cap-s") + 1]) if "--cap-s" in sys.argv else 360.0
    first = int(sys.argv[sys.argv.index("--first") + 1]) if "--first" in sys.argv else 1
    if brain not in {"existing", "revised", "simple", "agent", "nav"} or attempts < 1 or cap_s <= 0 or first < 1:
        raise SystemExit("invalid trial parameters")
    script = {"agent": "agent_runner.py", "nav": "nav_runner.py"}.get(brain, "dock_runner.py")
    if brain != "existing" and not (HERE / script).is_file():
        raise SystemExit(f"requested brain is NOT IMPLEMENTED: {script} missing")
    global CAP_S
    CAP_S = cap_s
    if brain == "existing" and (not NITROGEN_PY.is_file() or not CHECKPOINT.is_file()):
        raise SystemExit("existing brain runtime or checkpoint missing")
    evidence.mkdir(parents=True, exist_ok=True)
    results = []
    summary = evidence / f"summary_{brain}.json"
    if summary.exists():
        results = json.loads(summary.read_text(encoding="utf-8"))["attempts"]
    if "--warmup" in sys.argv:
        # not counted: only used to bring the game to CONTINUE from wherever it is, with the brain under test
        res = attempt(brain, 0, evidence, cap_s, warmup=True)
        print(json.dumps(dict(res, warmup=True)), flush=True)
        return
    for n in range(first, first + attempts):
        h = find_game()
        if look(h)["label"] not in START_LABELS:
            ok = recover(h)
            if not ok:
                results.append({"attempt": n, "skipped": "could not return to CONTINUE without intervention"})
                summary.write_text(json.dumps({"brain": brain, "attempts": results}, indent=1), encoding="utf-8")
                print(json.dumps(results[-1]), flush=True)
                break
        res = attempt(brain, n, evidence, cap_s)
        results.append(res)
        summary.write_text(json.dumps({"brain": brain, "attempts": results}, indent=1), encoding="utf-8")
        print(json.dumps(res), flush=True)


if __name__ == "__main__":
    main()
