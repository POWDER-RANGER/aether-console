"""What keeps the AI player moving toward the goal: a vocabulary that fits the route, loop recovery, and retention
across runs. SYNTHETIC: plain pictures, a recording Governor and a scripted model."""

import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import bot_memory  # noqa: E402

from aether.control.intent import MAX_FRAMES  # noqa: E402


class Gov:
    def __init__(self):
        self.sent = []

    def handle(self, kind, body):
        self.sent.append(kind)


def picture(x=0):
    image = Image.new("RGB", (640, 480))
    if x:
        ImageDraw.Draw(image).rectangle((x, 200, x + 80, 300), fill="white")
    return image


def run(player, until, limit=5.0):
    end = time.monotonic() + limit
    while not until() and time.monotonic() < end:
        player.ready_at = 0.0  # skip the settle time
        player.poll()
        time.sleep(0.002)


def test_every_move_fits_one_packet_and_the_route_can_be_flown():
    for name, (_, seconds) in ai_player.MOVES.items():
        assert round(seconds * 1000 / ai_player.FRAME_MS) <= MAX_FRAMES, name
    for needed in ("crouch", "crawl", "forward_long", "left_long", "right_long"):
        assert needed in ai_player.MOVES
    assert ai_player.MOVES["crawl"][1] > 3 * ai_player.MOVES["forward"][1]
    assert "crouch" in ai_player.PROMPT and "crawl" in ai_player.PROMPT


def test_memory_keeps_what_worked_and_what_did_not_across_runs(tmp_path):
    store = tmp_path / "bot.jsonl"
    first = bot_memory.Memory(store)
    for _ in range(3):
        first.record(picture(100), "forward", "closer")
        first.record(picture(100), "left", "nothing")
    line = first.advise(picture(100))
    assert "forward" in line and "left" in line and "closer" in line
    assert first.advise(picture(400)) == ""  # a scene it has not seen
    later = bot_memory.Memory(store)  # a new run, a new process
    assert later.advise(picture(100)) == line
    assert later.rows == 6


def test_memory_stays_quiet_until_it_has_seen_enough():
    memory = bot_memory.Memory(None)
    memory.record(picture(100), "forward", "closer")
    assert memory.advise(picture(100)) == ""


def test_memory_is_bounded(tmp_path):
    memory = bot_memory.Memory(tmp_path / "bot.jsonl", keep=20)
    for n in range(60):
        memory.record(picture(100 + n), "forward", "moved")
    assert memory.rows <= 25
    assert bot_memory.Memory(tmp_path / "bot.jsonl", keep=20).rows <= 25


def test_going_back_and_forth_is_recovered_from_then_handed_back():
    gov, seen, shots = Gov(), [], iter(range(10_000))

    def observe():
        return picture(100 if next(shots) % 2 else 400)  # the screen always changes, nothing is gained

    def decide(pictures, prompt, moves):
        seen.append((prompt, list(moves)))
        pick = "right" if len(seen) % 2 else "left"
        return {"see": "a lane", "progress": "same", "move": pick if pick in moves else "forward"}

    player = ai_player.AIPlayer(gov, observe, decide, goal="reach the lift")
    player.start()
    run(player, lambda: not player.playing)
    assert not player.playing and player.error.startswith("looping")
    assert gov.sent[-1] == "revoke"
    banned = [moves for prompt, moves in seen if "back and forth" in prompt]
    assert banned and all("left" not in moves and "right" not in moves for moves in banned)


def test_real_progress_clears_the_loop_count():
    gov, shots, turns = Gov(), iter(range(10_000)), []

    def observe():
        return picture(100 if next(shots) % 2 else 400)

    def decide(pictures, prompt, moves):
        turns.append(1)
        return {"see": "a lane", "progress": "closer", "move": "left" if len(turns) % 2 else "right"}

    player = ai_player.AIPlayer(gov, observe, decide, goal="reach the lift")
    player.start()
    run(player, lambda: player.moves_made >= 20, limit=8.0)
    assert player.playing and not player.error  # the model says it is getting closer: nothing is cut short
    player.stop()


def test_the_player_learns_from_its_own_moves(tmp_path):
    gov, shots = Gov(), iter(range(10_000))
    player = ai_player.AIPlayer(
        gov,
        lambda: picture(100 + 90 * (next(shots) % 3)),
        lambda *_: {"see": "", "progress": "closer", "move": "forward"},
    )
    player.memory = bot_memory.Memory(tmp_path / "bot.jsonl")
    player.start()
    run(player, lambda: player.moves_made >= 5)
    player.stop()
    assert player.memory.rows >= 4
    assert "closer" in (tmp_path / "bot.jsonl").read_text(encoding="utf-8")


def test_what_was_learned_reaches_the_model(tmp_path):
    memory = bot_memory.Memory(tmp_path / "bot.jsonl")
    for _ in range(3):
        memory.record(picture(100), "crawl", "closer")
    prompts = []

    def decide(pictures, prompt, moves):
        prompts.append(prompt)
        return {"see": "", "progress": "same", "move": "wait"}

    player = ai_player.AIPlayer(Gov(), lambda: picture(100), decide)
    player.memory = memory
    player.start()
    run(player, lambda: prompts)
    player.stop()
    assert "crawl" in prompts[0] and "earlier runs" in prompts[0]
