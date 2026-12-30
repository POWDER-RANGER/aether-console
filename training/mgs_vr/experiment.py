"""The stand-in measurement. SYNTHETIC: it shows that the loop learns, and says nothing about the game.

    python -m training.mgs_vr.experiment learn --seed 1       # before and after, on rooms never trained on
    python -m training.mgs_vr.experiment carry --seed 1       # does practice on easy rooms help on a hard kind?
    python -m training.mgs_vr.experiment baselines
    python -m training.mgs_vr.experiment table results/standin-2026-12-22.jsonl

Rooms are split by number and never mixed: training 0-399, checking 100000 and up (used to pick which snapshot to
keep), final test 200000 and up (played once, by the one snapshot that was picked). Each command prints one JSON line.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import numpy as np

from . import baselines, rewards
from .learner import Learner
from .practice import Ladder, attempt, judge, practise
from .standin import LEVELS, StandIn, room

TRAIN, CHECK, TEST = range(400), range(100000, 100040), range(200000, 200200)
FINAL_ATTEMPTS = 2000


def names(level, numbers):
    return [f"{level}:{n}" for n in numbers]


def rates(ground, choose, numbers, points, levels=LEVELS):
    return {lv: round(judge(ground, names(lv, numbers), choose, points)["clear_rate"], 4) for lv in levels}


def mean(d):
    return sum(d.values()) / len(d)


def learn(seed, attempts=FINAL_ATTEMPTS, chunk=250):
    points, ground = rewards.load("sneaking"), StandIn([])
    learner = Learner(seed)
    pick = lambda rows, obs: learner.choose(rows)
    before = rates(ground, pick, TEST, points)
    ladder = Ladder([names(lv, TRAIN) for lv in LEVELS], np.random.default_rng(seed + 1000))
    curve, best, frames = [], (-1.0, None), [0]
    for k in range(attempts // chunk):
        eps = 0.3 * (1 - k * chunk / attempts) + 0.03

        def count(a):
            frames[0] += a.frames

        practise(ground, learner, ladder, points, chunk, explore=(eps, eps), log=count)
        check = rates(ground, pick, CHECK, points)
        curve.append([learner.attempts, round(mean(check), 4)])
        if mean(check) > best[0]:
            best = (mean(check), learner.to_json())
    learner = Learner.from_json(best[1])
    after = rates(ground, pick, TEST, points)
    return {
        "what": "learn", "seed": seed, "attempts": attempts, "kept_at": learner.attempts, "before": before,
        "after": after, "check_curve": curve, "game_hours_at_normal_speed": round(frames[0] / ground.game_fps / 3600, 2),
    }  # fmt: skip


def carry(seed, target="pair", early=750, marks=(0, 100, 200, 400, 800)):
    """Two learners get the same attempts on `target`. One of them first practised on the easier kinds."""
    points, ground = rewards.load("sneaking"), StandIn([])
    out = {"what": "carry", "seed": seed, "target": target, "early_attempts": early, "marks": list(marks)}
    for arm in ("fresh", "carried"):
        learner = Learner(seed)
        rng = np.random.default_rng(seed + 2000)
        if arm == "carried":
            easy = [names(lv, TRAIN) for lv in LEVELS if lv != target]
            practise(ground, learner, Ladder(easy, rng), points, early, explore=(0.3, 0.05))
        ladder, curve, done = Ladder([names(target, TRAIN)], rng), [], 0
        for m in marks:
            if m > done:
                practise(ground, learner, ladder, points, m - done, explore=(0.15, 0.05))
                done = m
            got = judge(ground, names(target, TEST), lambda rows, obs, x=learner: x.choose(rows), points)
            curve.append(round(got["clear_rate"], 4))
        out[arm] = curve
    return out


def base():
    points, ground = rewards.load("sneaking"), StandIn([])
    players = {
        "luck": baselines.luck(np.random.default_rng(0)),
        "straight": baselines.straight,
        "careful": baselines.careful,
    }
    out = {"what": "baselines", **{k: rates(ground, v, TEST, points) for k, v in players.items()}}
    out["perfect_play_decisions"] = {lv: statistics.mean(room(n).best for n in names(lv, TEST)) for lv in LEVELS}
    return out


def table(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    b = next(r for r in rows if r["what"] == "baselines")
    runs = [r for r in rows if r["what"] == "learn"]
    carried = [r for r in rows if r["what"] == "carry"]
    print(
        f"Clear rate on {len(TEST)} rooms per kind that were never trained on. Learner: mean of {len(runs)} runs (lowest-highest).\n"
    )
    print(
        "| Room | Random | Straight at the goal | Careful rule | Learner before | Learner after |\n|---|---|---|---|---|---|"
    )
    for lv in LEVELS:
        pre, post = [r["before"][lv] for r in runs], [r["after"][lv] for r in runs]
        print(f"| {lv} | {b['luck'][lv]:.0%} | {b['straight'][lv]:.0%} | {b['careful'][lv]:.0%} | {statistics.mean(pre):.0%} "
              f"({min(pre):.0%}-{max(pre):.0%}) | {statistics.mean(post):.0%} ({min(post):.0%}-{max(post):.0%}) |")  # fmt: skip
    if runs:
        hours = [r["game_hours_at_normal_speed"] for r in runs]
        print(
            f"\n{runs[0]['attempts']} attempts, {statistics.mean(hours):.1f} hours of game time at normal speed, without restarts."
        )
    if carried:
        c = carried[0]
        print(f"\nClear rate on '{c['target']}' after N attempts there, mean of {len(carried)} runs.\n")
        print("| Attempts on it | " + " | ".join(map(str, c["marks"])) + " |\n|---|" + "---|" * len(c["marks"]))
        for arm, label in (
            ("fresh", "Started from nothing"),
            ("carried", f"Practised {c['early_attempts']} easier rooms first"),
        ):
            print(
                f"| {label} | "
                + " | ".join(f"{statistics.mean(r[arm][i] for r in carried):.0%}" for i in range(len(c["marks"])))
                + " |"
            )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stand-in measurement for the practice loop (SYNTHETIC).")
    ap.add_argument("what", choices=("learn", "carry", "baselines", "table", "show"))
    ap.add_argument("path", nargs="?")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--attempts", type=int, default=FINAL_ATTEMPTS)
    a = ap.parse_args(argv)
    if a.what == "table":
        table(a.path)
    elif a.what == "show":
        from .standin import draw

        print(draw(a.path))
        print(attempt(StandIn([]), a.path, baselines.careful, rewards.load("sneaking")))
    else:
        got = learn(a.seed, a.attempts) if a.what == "learn" else carry(a.seed) if a.what == "carry" else base()
        print(json.dumps(got))


if __name__ == "__main__":
    main()
