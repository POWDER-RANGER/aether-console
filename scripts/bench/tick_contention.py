"""SYNTHETIC: does perception-like work disturb the 120 Hz Governor tick (E-06)?

Runs the E-06 tick bench (aether.bench.run_tick, DryRunAdapter) four ways:
  idle              tick loop alone
  same_process      a 30 fps perception-like thread in the same process (NumPy on a 1080p frame
                    plus Python object churn, so the GIL and the garbage collector are both in play)
  gc_tuned          same as same_process, with gc.freeze() and a raised gen-0 threshold
  separate_process  the same perception work in its own process

The perception load is synthetic (random pixels), not captured gameplay. Run on the MSI to get
the numbers that count; results from another machine show direction only.

    PYTHONPATH=src python scripts/bench/tick_contention.py --seconds 60
"""

from __future__ import annotations

import argparse
import gc
import json
import multiprocessing as mp
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


def perception(stop) -> None:
    import numpy as np

    frame = np.random.randint(0, 255, (1080, 1920, 3), dtype=np.uint8)  # synthetic pixels
    keep: list = []
    while not stop.is_set():
        start = time.perf_counter()
        small = frame[::4, ::4].astype(np.float32) / 255.0
        small.mean(axis=(0, 1))
        keep.append([{"id": i, "pos": (i, i), "tag": str(i)} for i in range(5000)])  # world-state style churn
        if len(keep) > 50:
            keep = keep[-10:]
        rest = 1 / 30 - (time.perf_counter() - start)
        if rest > 0:
            time.sleep(rest)


def tick(seconds: float, root: str) -> dict:
    from aether.bench import run_tick

    record = run_tick(seconds, root=root)
    return {"interval_ms": record["interval_ms"], "evidence_path": record["evidence_path"]}


def run(mode: str, seconds: float, root: str) -> dict:
    if mode == "idle":
        return tick(seconds, root)
    if mode == "separate_process":
        stop = mp.Event()
        worker = mp.Process(target=perception, args=(stop,))
        worker.start()
        try:
            return tick(seconds, root)
        finally:
            stop.set()
            worker.join()
    if mode == "gc_tuned":
        gc.freeze()
        gc.set_threshold(200000, 50, 100)
    stop = threading.Event()
    worker = threading.Thread(target=perception, args=(stop,), daemon=True)
    worker.start()
    try:
        return tick(seconds, root)
    finally:
        stop.set()
        worker.join()


def _child(mode: str, seconds: float, root: str, out) -> None:
    out.put(run(mode, seconds, root))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--modes", default="idle,same_process,gc_tuned,separate_process")
    ap.add_argument("--evidence-root", default="evidence/synthetic")
    a = ap.parse_args()
    results = {}
    for mode in a.modes.split(","):
        # each mode in a fresh interpreter, so gc settings and threads do not carry over
        ctx = mp.get_context("spawn")
        out = ctx.Queue()
        child = ctx.Process(target=_child, args=(mode, a.seconds, a.evidence_root, out))
        child.start()
        results[mode] = out.get()
        child.join()
        print(mode, json.dumps(results[mode]["interval_ms"]))
    print(json.dumps({"label": "SYNTHETIC", "results": results}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
