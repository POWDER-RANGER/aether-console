"""Passive recorder for a HUMAN run: samples game state (read-only memory) ~30 Hz to JSONL and records the screen.
Sends no input and never touches focus. Stop with Ctrl+C or by creating the stop file named below.
python watch_play.py [--target stock] [--out <dir>]"""

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]
from game_target import get as get_target  # noqa: E402
from telemetry import open_for_window  # noqa: E402

STOP = Path.home() / "Aether-evidence" / "watch_play.stop"


def main():
    arg = lambda n, d: sys.argv[sys.argv.index(n) + 1] if n in sys.argv else d  # noqa: E731
    target = get_target(arg("--target", "stock"))
    h = target.find()
    out = Path(arg("--out", str(Path.home() / "Aether-evidence" / "human-runs")))
    out.mkdir(parents=True, exist_ok=True)
    STOP.parent.mkdir(parents=True, exist_ok=True)
    STOP.unlink(missing_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H%M")
    tele, close = open_for_window(h)
    video = Path.home() / "Videos" / "Aether-runs" / f"{stamp}_human_run.mp4"
    rec = target.recorder(str(video), h)
    rec.start()
    log = (out / f"{stamp}_human_run.jsonl").open("w", encoding="utf-8")
    print("recording", video, "and", log.name, flush=True)
    t0, last, n = time.monotonic(), None, 0
    try:
        while not STOP.exists():
            gs = tele.read()
            row = None if gs is None else (gs.stage, gs.x, gs.y, gs.z, gs.life, gs.alert, gs.raw.get("o2"))
            if row != last:  # log every change (about 30 Hz while moving)
                log.write(json.dumps({"t": round(time.monotonic() - t0, 3), "s": row}) + "\n")
                last, n = row, n + 1
                if n % 50 == 0:
                    log.flush()
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        log.close()
        close()
        rec.stop()
        print("done", n, "samples", flush=True)


if __name__ == "__main__":
    main()
