"""How often does the AI player finish a retro game without cheats? Repeatable, no window, no real pad.

    python scripts/bench/retro_ai.py --games 12

Needs `pip install pyboy` and the free game on the Retro arcade shelf (its Get it free button). Every move goes
through the Governor with its default motor limits. The brain reads the game's memory, not the screen. One JSON line
per game, then the total. Game time is counted in frames, so a fast PC and a slow one print the same result.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parent / "src")]

import retro_ai  # noqa: E402
import retro_shelf  # noqa: E402
from retro_machine import FPS, Machine  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402


def reach_the_first_floor(machine: Machine) -> None:
    """START through the title and the instructions, as a player would."""
    for frame in range(3000):
        width, height = machine.memory[0xC4E8], machine.memory[0xC4E9]
        if 2 <= width <= 8 and 1 <= height <= 8 and 1 <= machine.memory[0xC4EC] < 200:
            return
        held = frame > 200 and frame % 45 < 5
        machine.advance(GamepadFrame(buttons=frozenset({"START"} if held else ())))
    raise RuntimeError("the game never reached its first floor")


def one(number: int, most_seconds: float, folder: Path) -> dict:
    game = retro_shelf.load()["libbet"]
    if not retro_shelf.installed(game):
        raise SystemExit("Libbet is not on this PC yet. Use Get it free in the Game Library first.")
    machine = Machine(retro_shelf.rom_path(game).read_bytes(), game)
    machine.keep_past = False
    log = IntentLog(folder / f"{number}.jsonl")
    pilot = retro_ai.RetroPilot(machine, log, lambda: True, clock=lambda: machine.frames / FPS, seed=number)
    try:
        for _ in range(number * 7):  # the game draws its floors from how long the title screen was up
            machine.advance(GamepadFrame())
        reach_the_first_floor(machine)
        pilot.start(seconds=most_seconds + 60)
        begin = machine.frames
        levels = game["goal"]["levels"]
        while (machine.frames - begin) / FPS < most_seconds:
            machine.advance(pilot.tick(), "ai")
            if not pilot.playing or sum(r.outcome == "passed" for r in machine.results) >= levels:
                break
        passed = [r for r in machine.results if r.outcome == "passed"]
        return {
            "game": number,
            "passed": len(passed),
            "of": levels,
            "clean_by_ai": sum(r.clean and r.by == "ai" for r in passed),
            "game_seconds": round((machine.frames - begin) / FPS),
            "stopped": pilot.why,
        }
    finally:
        pilot.close()
        machine.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--games", type=int, default=12)
    parser.add_argument("--first", type=int, default=0, help="number of the first game, to split a long run")
    parser.add_argument("--most-seconds", type=float, default=700, help="give up on a game after this much game time")
    args = parser.parse_args(argv)
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for number in range(args.first, args.first + args.games):
            rows.append(one(number, args.most_seconds, Path(folder)))
            print(json.dumps(rows[-1]), flush=True)
    total = {k: sum(r[k] for r in rows) for k in ("passed", "of", "clean_by_ai")}
    print(json.dumps({"games": len(rows), "finished": sum(r["passed"] == r["of"] for r in rows), **total}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
