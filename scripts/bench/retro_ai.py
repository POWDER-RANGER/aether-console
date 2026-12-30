"""How often does the AI player finish a retro game without cheats? Repeatable, no window, no real pad.

    python scripts/bench/retro_ai.py --games 12

Needs `pip install pyboy` and the free game on the Retro arcade shelf (its Get it free button). Every move goes
through the Governor with its default motor limits. The brain reads the game's memory, not the screen. One JSON line
per game, then the total. --tag-team swaps the pad every 20 to 30 seconds with a stand-in player who presses random
directions, twice a second. Game time is counted in frames, so a fast PC and a slow one print the same result.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parent / "src")]

import retro_ai  # noqa: E402
import retro_play  # noqa: E402
import retro_shelf  # noqa: E402
from retro_machine import FPS, Machine  # noqa: E402
from retro_tag import TagTeam  # noqa: E402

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


def one(number: int, most_seconds: float, folder: Path, together=False) -> dict:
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
        tag = TagTeam(machine, pilot, seed=number)
        desk = retro_play.Desk(machine, retro_play.Menu(machine, pilot, tag), pilot, folder / "unused.state")
        partner, held = random.Random(number), GamepadFrame()
        if together:
            tag.start()
        else:
            pilot.start(seconds=most_seconds + 60)
        begin = machine.frames
        levels = game["goal"]["levels"]
        while (machine.frames - begin) / FPS < most_seconds:
            if together:
                beat = machine.frames % 30
                if beat == 0:
                    turn = partner.choice(retro_ai.LibbetBrain.BUTTONS)
                    held = GamepadFrame(buttons=frozenset({turn, "SOUTH"} if partner.random() < 0.3 else {turn}))
                desk.frame(held if beat < 6 and tag.turn == "player" else GamepadFrame())
            else:
                machine.advance(pilot.tick(), "ai")
            if (
                not (tag.on if together else pilot.playing)
                or sum(r.outcome == "passed" for r in machine.results) >= levels
            ):
                break
        passed = [r for r in machine.results if r.outcome == "passed"]
        return {
            "game": number,
            "passed": len(passed),
            "of": levels,
            "clean_by_ai": sum(r.clean and r.by == "ai" for r in passed),
            "game_seconds": round((machine.frames - begin) / FPS),
            "stopped": pilot.why,
            **(
                {"clean_by_both": sum(r.clean and r.by == "both" for r in passed), "swaps": tag.swaps, **tag.points}
                if together
                else {}
            ),
        }
    finally:
        pilot.close()
        machine.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--games", type=int, default=12)
    parser.add_argument("--first", type=int, default=0, help="number of the first game, to split a long run")
    parser.add_argument("--most-seconds", type=float, default=700, help="give up on a game after this much game time")
    parser.add_argument("--tag-team", action="store_true", help="swap the pad with a stand-in player")
    args = parser.parse_args(argv)
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for number in range(args.first, args.first + args.games):
            rows.append(one(number, args.most_seconds, Path(folder), args.tag_team))
            print(json.dumps(rows[-1]), flush=True)
    total = {k: sum(r[k] for r in rows) for k in ("passed", "of", "clean_by_ai")}
    print(json.dumps({"games": len(rows), "finished": sum(r["passed"] == r["of"] for r in rows), **total}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
