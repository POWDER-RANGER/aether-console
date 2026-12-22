"""Did the AI player pass the level? One line per recorded run, then the pass rate with its 95% interval.

    python scripts/run_report.py [RUNS_FOLDER]

A pass is the game reporting the next stage while the AI still had control. Anything seen after a takeover or after the
run ended is the player's, and does not count. A run with no stage reading is unknown: never a pass, never a fail.
The stage comes from read-only memory telemetry (run_log "world"), so it is as good as that reading.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from run_log import RUNS

NEXT_STAGE = {"s00a": "s01a"}  # Cargo Dock -> Heliport (the elevator); add an area once its stage names are known


def score(folder):
    """{"run", "outcome", "start", "reached", "moves", "why"} for one AI run, or None when it is not one."""
    stages, moves, why, started = [], 0, "", False
    for line in (Path(folder) / "steps.jsonl").read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            row = json.loads(line)
            kind = row.get("kind")
        except (ValueError, AttributeError):
            continue  # a torn line
        if kind in ("human_edge", "end"):
            why = row.get("reason") or "the player took over"
            break
        if kind in ("step", "skill"):
            started = True
            moves += kind == "step"
        world = row.get("world_after" if kind == "delta" else "world")
        stage = world.get("stage") if isinstance(world, dict) else None
        if stage and stage not in stages:
            stages.append(stage)
    if not started:
        return None
    start = stages[0] if stages else None
    goal = NEXT_STAGE.get(start)
    outcome = "unknown" if goal is None else "passed" if goal in stages else "not passed"
    return {"run": Path(folder).name, "outcome": outcome, "start": start, "reached": stages[-1] if stages else None,
            "moves": moves, "why": why}  # fmt: skip


def interval(passed, tried, z=1.96):
    """Wilson score interval for a pass rate."""
    if not tried:
        return 0.0, 1.0
    rate, spread = passed / tried, z * z / tried
    middle = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / tried + spread / (4 * tried)) / (1 + spread)
    return max(0.0, middle - half), min(1.0, middle + half)


def report(root=RUNS):
    """(rows oldest first, summary). Unknown runs are counted apart and left out of the rate."""
    rows = [row for steps in sorted(Path(root).glob("*/steps.jsonl")) if (row := score(steps.parent))]
    known = [row for row in rows if row["outcome"] != "unknown"]
    passed = sum(row["outcome"] == "passed" for row in known)
    low, high = interval(passed, len(known))
    return rows, {"runs": len(rows), "scored": len(known), "passed": passed, "low": low, "high": high}


if __name__ == "__main__":
    rows, total = report(sys.argv[1] if len(sys.argv) > 1 else RUNS)
    for row in rows:
        print(
            f"{row['run']}  {row['outcome']:<10}  {row['start']} -> {row['reached']}  moves {row['moves']}  {row['why']}"
        )
    print(
        f"AI runs {total['runs']}, scored {total['scored']}, passed {total['passed']}"
        + (f" (95% interval {total['low']:.0%}-{total['high']:.0%})" if total["scored"] else "")
    )
