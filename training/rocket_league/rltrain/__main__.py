"""Commands: doctor, speed, start, resume, stop, watch, score, export, bots. Run one with --help for its options."""

from __future__ import annotations

import argparse
import dataclasses
import platform
import sys
import time
from pathlib import Path

from . import checkpoints
from .settings import Config, SettingsError, load_config, load_stage, worker_count

UNTRAINED = "untrained"


def _config(args) -> Config:
    config = load_config(Path(args.config) if args.config else None)
    if getattr(args, "workers", None):
        config = dataclasses.replace(config, train=dataclasses.replace(config.train, workers=args.workers))
    return config


def _untrained(config: Config):
    from .env import ACTION_COUNT, OBS_SIZE
    from .policy import Policy

    return Policy.untrained(config.train.network, OBS_SIZE, ACTION_COUNT, config.train.seed)


def _newest(args, config: Config) -> Path:
    path = checkpoints.newest(checkpoints.run_folder(config, args.name))
    if path is None:
        raise SettingsError(f"'{args.name}' has no checkpoint yet.")
    return path


def doctor(args) -> int:
    config = _config(args)
    import torch

    from .arena import start_simulator

    print(f"Python      {platform.python_version()} on {platform.system()} {platform.machine()}")
    print(f"PyTorch     {torch.__version__}")
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        print(f"Card        {torch.cuda.get_device_name(0)}, {free / 1e9:.1f} of {total / 1e9:.1f} GB free")
    else:
        print("Card        none that PyTorch can use")
    print(f"Simulators  {worker_count(config.train)}")
    start_simulator(config.train.arena)
    print(f"Arena       {config.train.arena}")
    return 0


def speed(args) -> int:
    """How many decisions a second the simulators play, with random driving."""
    import numpy as np

    from .env import ACTION_COUNT
    from .matches import Matches

    config, stage = _config(args), load_stage(args.stage)
    t = config.train
    count = worker_count(t)
    options = {"arena": t.arena, "ticks": t.decision_ticks, "matches_per_worker": t.matches_per_worker}
    matches = Matches(stage, workers=count, seed=t.seed, **options)
    random = np.random.default_rng(t.seed)
    try:
        for _ in range(50):
            matches.step(random.integers(0, ACTION_COUNT, matches.rows))
        steps, began = 0, time.perf_counter()
        while time.perf_counter() - began < args.seconds:
            matches.step(random.integers(0, ACTION_COUNT, matches.rows))
            steps += matches.rows
        rate = steps / (time.perf_counter() - began)
    finally:
        matches.close()
    print(f"{count} simulators, lesson '{stage.name}': {rate:,.0f} decisions a second, {rate / count:,.0f} each")
    return 0


def start(args, resume: bool = False) -> int:
    from .train import train

    train(_config(args), load_stage(args.stage), args.name, resume=resume, max_steps=args.steps)
    return 0


def resume(args) -> int:
    return start(args, resume=True)


def score(args) -> int:
    from .play import score as run_score

    config, stage = _config(args), load_stage(args.stage)
    bots = [(UNTRAINED, _untrained(config))]
    if args.name != UNTRAINED:
        path = _newest(args, config)
        bots.append((f"{int(path.stem):,} steps", checkpoints.policy(path)))
    print(f"{args.matches} matches of lesson '{stage.name}', the same starts for each bot.")
    print(f"{'bot':<30} {'touches/match':>16} {'with a touch':>13} {'first touch':>12} {'goals B-O':>10}")
    options = {"arena": config.train.arena, "ticks": config.train.decision_ticks}
    options |= {"matches": args.matches, "seed": args.seed}
    for label, bot in bots:
        for best in (False, True):
            r = run_score(bot, stage, best=best, **options)
            wait = f"{r['seconds_to_first_touch']:.1f} s" if r["seconds_to_first_touch"] is not None else "never"
            print(
                f"{label + (', best pick' if best else ', as it trains'):<30} "
                f"{r['touches_per_match']:>8.2f} ± {r['touches_error']:<5.2f} {r['matches_with_touch']:>13.0%} "
                f"{wait:>12} {r['goals_blue']:>6}-{r['goals_orange']}"
            )
    return 0


def watch(args) -> int:
    from .fieldview import Watcher, save_clip, show

    config, stage = _config(args), load_stage(args.stage)

    def look(current):
        if args.name == UNTRAINED:
            return None if current else (_untrained(config), UNTRAINED)
        path = _newest(args, config)
        label = f"{args.name}, {int(path.stem):,} steps"
        if label == current:
            return None
        try:
            return checkpoints.policy(path), label
        except FileNotFoundError:
            return None  # pruned while being read; the next look finds a newer one

    ticks = config.train.decision_ticks
    watcher = Watcher(look, stage, arena=config.train.arena, ticks=ticks, best=args.best)
    if args.save:
        save_clip(watcher, ticks, args.seconds, Path(args.save))
        print(f"Saved {args.save}")
    else:
        show(watcher, ticks)
    return 0


def stop(args) -> int:
    run = checkpoints.run_folder(_config(args), args.name)
    if not run.is_dir():
        raise SettingsError(f"There is no bot called '{args.name}'.")
    flag = run / checkpoints.STOP_FILE
    flag.touch()
    print("Asked it to save and stop.", end="", flush=True)
    for _ in range(args.wait):
        if not flag.exists():
            print(" Done.")
            return 0
        time.sleep(1)
        print(".", end="", flush=True)
    flag.unlink(missing_ok=True)
    print(f"\nNothing answered in {args.wait} seconds, so it is probably not running.")
    return 1


def export(args) -> int:
    from .export import export as write

    path = _newest(args, _config(args))
    folder = write(checkpoints.policy(path), Path(args.to))
    print(f"Wrote {folder} from {path.name}. Offline matches only.")
    return 0


def bots(args) -> int:
    root = checkpoints.run_folder(_config(args), "x").parent
    for run in sorted(p for p in root.glob("*") if p.is_dir()):
        found = checkpoints.saved(run)
        steps = f"{int(found[-1].stem):,} steps" if found else "nothing saved yet"
        print(f"{run.name:<20} {steps}, {len(found)} checkpoints, {checkpoints.size_mb(found):.0f} MB")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rltrain", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(function, text, *, named=True, stage=None):
        sub = commands.add_parser(function.__name__, help=text, description=text)
        sub.set_defaults(run=function)
        sub.add_argument("--config", help="another config.toml")
        if named:
            sub.add_argument("--name", default="ranger", help="which bot (default: ranger)")
        if stage:
            sub.add_argument("--stage", default=stage, help=f"which lesson in rewards.toml (default: {stage})")
        return sub

    add(doctor, "Check that this machine is ready.", named=False)
    sub = add(speed, "Time the simulators.", named=False, stage="play")
    sub.add_argument("--workers", type=int)
    sub.add_argument("--seconds", type=float, default=8)
    for command, text in (
        (start, "Train a new bot."),
        (resume, "Carry on with a bot, in the same lesson or the next."),
    ):
        sub = add(command, text, stage="touch")
        sub.add_argument("--steps", type=int, help="save and stop after this many more decisions")
        sub.add_argument("--workers", type=int, help="simulators to run, in place of config.toml")
    sub = add(score, "Compare a bot with an untrained one on the same starts.", stage="touch")
    sub.add_argument("--matches", type=int, default=100)
    sub.add_argument("--seed", type=int, default=1)
    sub = add(watch, "Watch the newest checkpoint play, from above. --name untrained needs none.", stage="touch")
    sub.add_argument("--best", action="store_true", help="always take the best-scoring choice, as in a real match")
    sub.add_argument("--save", help="write a .gif or .png instead of opening a window")
    sub.add_argument("--seconds", type=float, default=10, help="length of the saved clip")
    add(stop, "Ask a running bot to save and stop.").add_argument("--wait", type=int, default=60)
    add(export, "Write the bot as a folder RLBot v5 can run offline.").add_argument("--to", required=True)
    add(bots, "List bots and their checkpoints.", named=False)

    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (SettingsError, FileExistsError, FileNotFoundError, ValueError) as error:
        print(f"Cannot do that: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
