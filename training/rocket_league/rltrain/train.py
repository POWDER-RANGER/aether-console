"""Runs the training: play a round of matches, learn from it, save now and then, stop when told."""

from __future__ import annotations

import math
import os
import signal
import time
from pathlib import Path

import numpy as np
import torch

from . import checkpoints
from .env import ACTION_COUNT, OBS_SIZE
from .learner import Learner
from .limits import Limits
from .matches import CUT, PLAYING, Matches
from .settings import Config, SettingsError, Stage, worker_count


def pick_device(wanted: str, gpu_memory_gb: float) -> str:
    if wanted == "cuda" and not torch.cuda.is_available():
        raise SettingsError("train.device is cuda, but PyTorch finds no NVIDIA card. Run doctor.")
    if wanted == "cpu" or not torch.cuda.is_available():
        return "cpu"
    total = torch.cuda.get_device_properties(0).total_memory
    torch.cuda.set_per_process_memory_fraction(min(1.0, gpu_memory_gb * 1e9 / total))
    return "cuda"


def play_round(matches: Matches, learner: Learner, steps: int) -> tuple[dict, dict]:
    """Every match plays ``steps`` decisions. Returns what the learner needs, and what happened."""
    rows = matches.rows
    obs = np.empty((steps + 1, rows, OBS_SIZE), np.float32)
    choice = np.empty((steps, rows), np.int64)
    odds, reward = np.empty((steps, rows), np.float32), np.empty((steps, rows), np.float32)
    over, cut, cut_obs = np.empty((steps, rows), bool), np.empty((steps, rows), bool), []
    touches = goals = 0
    obs[0] = matches.obs
    for t in range(steps):
        choice[t], odds[t] = learner.choose(obs[t])
        result = matches.step(choice[t])
        reward[t], over[t], cut[t] = result["reward"], result["over"] != PLAYING, result["over"] == CUT
        cut_obs.append(result["last_obs"])
        obs[t + 1] = matches.obs
        touches, goals = touches + result["touches"], goals + result["goals"]
    seen = {"obs": obs, "choice": choice, "odds": odds, "reward": reward, "over": over, "cut": cut}
    seen["cut_obs"] = np.concatenate(cut_obs)
    return seen, {"touches": touches, "goals": goals, "reward": float(reward.mean())}


def _check_same_bot(facts: dict, config: Config, path: Path) -> None:
    now = {"network": list(config.train.network), "decision_ticks": config.train.decision_ticks, "sees": OBS_SIZE}
    for key, value in now.items():
        if facts[key] != value:
            raise SettingsError(f"{path.name} was trained with {key} = {facts[key]}, and it is {value} now.")


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 3600}:{int(seconds) // 60 % 60:02}:{int(seconds) % 60:02}"


def train(config: Config, stage: Stage, name: str, *, resume: bool, max_steps: int | None = None) -> dict:
    t, c = config.train, config.checkpoints
    run = checkpoints.run_folder(config, name)
    path = checkpoints.newest(run)
    if resume and path is None:
        raise SettingsError(f"'{name}' has no checkpoint to resume. Use start.")
    if path and not resume:
        raise SettingsError(f"'{name}' already has {int(path.stem):,} steps. Use resume, or start another --name.")
    before = checkpoints.load(path) if path else {"facts": {}}
    facts = before["facts"]
    if path:
        _check_same_bot(facts, config, path)
    total = facts.get("steps", 0)

    device = pick_device(t.device, t.gpu_memory_gb)
    workers = worker_count(t)
    run.mkdir(parents=True, exist_ok=True)
    stop_file = run / checkpoints.STOP_FILE
    stop_file.unlink(missing_ok=True)
    limits = Limits(config.budget, stop_file, facts, max_steps)
    old = {}
    for kind in (signal.SIGINT, signal.SIGTERM):  # the first Ctrl+C asks for a save; a second one ends it at once
        old[kind] = signal.getsignal(kind)

        def ask(number, _frame):
            limits.asked_to_stop = True
            signal.signal(number, old[number])
            print("\nStopping after this round. Again to stop without saving.", flush=True)

        signal.signal(kind, ask)

    matches = None
    launch = {"steps": 0, "playing": 0.0, "learning": 0.0, "saved": path}
    try:
        options = {"arena": t.arena, "ticks": t.decision_ticks, "matches_per_worker": t.matches_per_worker}
        matches = Matches(stage, workers=workers, seed=t.seed + total, **options)
        learner = Learner(t, OBS_SIZE, ACTION_COUNT, matches.rows, device)
        if path:
            learner.restore(before)
            torch.manual_seed(t.seed + total)
        before = None
        steps = math.ceil(t.steps_per_update / matches.rows)
        threads = torch.get_num_threads()
        print(f"Bot '{name}', lesson '{stage.name}', from {total:,} steps. {workers} simulators, learning on {device}.")
        print("Ctrl+C, or the stop command, saves and stops.")
        titles = f"{'steps':>13} {'a second':>9} {'touches a minute':>17} {'goals':>6} {'reward':>8} {'undecided':>10}"
        print(f"{' done ' if max_steps else ''}{titles} time")

        def save() -> None:
            hours = limits.hours_before + limits.hours
            facts = {"name": name, "stage": stage.name, "steps": total, "network": list(t.network)}
            facts |= {
                "decision_ticks": t.decision_ticks,
                "arena": t.arena,
                "sees": OBS_SIZE,
                "hours": hours,
                "dollars": limits.dollars,
            }
            state = {"facts": facts, **learner.state()}
            launch["saved"] = checkpoints.save(run, total, state, c.keep, c.max_total_mb)

        reason, last_save = limits.reason(), total
        while not reason:
            began = time.perf_counter()
            torch.set_num_threads(1)  # the simulators need the processor now
            seen, happened = play_round(matches, learner, steps)
            middle = time.perf_counter()
            torch.set_num_threads(threads)
            learned = learner.learn(**seen)
            end = time.perf_counter()
            total += steps * matches.rows
            launch["steps"] += steps * matches.rows
            launch["playing"] += middle - began
            launch["learning"] += end - middle
            minutes = steps * matches.matches * t.decision_ticks / 120 / 60
            done = f"{launch['steps'] / max_steps:>5.0%} " if max_steps else ""
            money = f" ${limits.dollars:.2f}" if config.budget.price_per_hour else ""
            print(
                f"{done}{total:>13,} {steps * matches.rows / (end - began):>9,.0f} {happened['touches'] / minutes:>17.2f} "
                f"{happened['goals']:>6} {happened['reward']:>8.3f} {learned['undecided']:>10.0%} "
                f"{_clock(limits.hours * 3600)}{money}",
                flush=True,
            )
            reason = limits.reason(launch["steps"])
            if total - last_save >= c.every_steps and not reason:
                save()
                last_save = total
        if launch["steps"]:
            save()
        busy = launch["playing"] + launch["learning"]
        print(f"Stopped: {reason}. Saved {total:,} steps.")
        if busy:
            print(f"Time: {launch['playing'] / busy:.0%} playing, {launch['learning'] / busy:.0%} learning.")
        return {**launch, "reason": reason, "total": total}
    finally:
        if matches:
            matches.close()
        stop_file.unlink(missing_ok=True)
        for kind, handler in old.items():
            signal.signal(kind, handler)
        if not any(run.iterdir()):
            os.rmdir(run)
