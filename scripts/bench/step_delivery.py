"""SYNTHETIC benchmark of the workbench's supervised one-step on the Governor path.

Two kinds of numbers, labeled separately in the output:
- simulated: fake-clock seconds from intent to first receipt and how long the button was held,
  across MotorModel seeds. Deterministic; reflects the Governor, policy and motor model only.
- wall_clock: real perf_counter cost of Governor.handle() and Governor.tick() on this machine.

Neither covers Windows focus, SendInput, ViGEm, the Tk timer loop or a game responding.

    PYTHONPATH=src:scripts python scripts/bench/step_delivery.py --seeds 200
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import step_fixture  # noqa: E402
import supervised_step as step  # noqa: E402


def summary(values):
    values = sorted(values)
    return {
        "n": len(values),
        "min": round(values[0], 4),
        "median": round(statistics.median(values), 4),
        "p95": round(values[int(0.95 * (len(values) - 1))], 4),
        "max": round(values[-1], 4),
    }


def simulated(seeds: int, legacy_packet: bool, folder: Path):
    original = step.step_messages
    if legacy_packet:  # the pre-fix packet: no trailing neutral frame

        def legacy(now, seq=None):
            msgs = original(now, seq)
            body = dict(msgs[2][1], frames=msgs[2][1]["frames"][:-1])
            return [*msgs[:2], ("intent", body)]

        step.step_messages = legacy
    try:
        runs = [step_fixture.run_supervised_step(folder / f"sim-{seed}.jsonl", seed=seed) for seed in range(seeds)]
    finally:
        step.step_messages = original
    outcomes = {o: sum(r.outcome == o for r in runs) for o in {r.outcome for r in runs}}
    return {
        "packet": "legacy (no release frame)" if legacy_packet else "current (explicit release frame)",
        "outcomes": outcomes,
        "intent_to_first_receipt_s": summary([r.response_s for r in runs]),
        "button_held_s": summary([r.held_s for r in runs]),
        "intended_hold_s": step.FRAMES * step.FRAME_MS / 1000,
        "all_ended_neutral": all(r.receiver.last_frame_neutral() for r in runs),
        "moves_after_halt": sum(r.receiver.moves_after(r.ended_at) for r in runs),
    }


def wall_clock(iterations: int, folder: Path):
    clock = step_fixture.FakeClock()
    gov, _ = step_fixture.make_governor(folder / "wall.jsonl", clock, lambda: True)
    handle, tick = [], []
    for i in range(iterations):
        messages = step.step_messages(clock(), seq=i + 1)
        start = time.perf_counter()
        for message in messages:
            gov.handle(*message)
        handle.append(time.perf_counter() - start)
        for _ in range(5):
            clock.advance(step.TICK_S)
            start = time.perf_counter()
            gov.tick()
            tick.append(time.perf_counter() - start)
        gov.handle("halt", {"reason": "bench"})
        clock.advance(1.0)
    gov.close()
    to_us = lambda xs: summary([x * 1e6 for x in xs])  # noqa: E731
    return {"start_messages_us": to_us(handle), "tick_us": to_us(tick)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, default=200)
    parser.add_argument("--iterations", type=int, default=500)
    parser.add_argument("--out", type=Path, default=ROOT / "evidence" / "step-delivery")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        result = {
            "label": "SYNTHETIC",
            "scenario": "workbench supervised one-step, Governor to SyntheticReceiver",
            "utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": commit.stdout.strip() or None,
            "host": {"system": platform.system(), "python": platform.python_version(), "machine": platform.machine()},
            "simulated": [simulated(args.seeds, True, folder), simulated(args.seeds, False, folder)],
            "wall_clock": wall_clock(args.iterations, folder),
            "not_measured": [
                "Windows focus and foreground verification",
                "SendInput, ViGEm or any OS input path",
                "Tk timer jitter in ranger_console.py",
                "a game window receiving or acting on input",
            ],
        }
    text = json.dumps(result, indent=2)
    print(text)
    if not args.no_write:
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out = args.out / run_id
        out.mkdir(parents=True, exist_ok=False)
        (out / "result.json").write_text(text + "\n", encoding="utf-8")
        print(f"wrote {out / 'result.json'}", file=sys.stderr)


if __name__ == "__main__":
    main()
