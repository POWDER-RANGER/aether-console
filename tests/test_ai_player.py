"""The AI player's goal and self-check. SYNTHETIC: plain pictures, a recording Governor and a scripted model."""

import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402


class Gov:
    def __init__(self):
        self.sent = []

    def handle(self, kind, body):
        self.sent.append(kind)


def picture(x=0, radar=False):
    image = Image.new("RGB", (640, 480))
    draw = ImageDraw.Draw(image)
    if x:
        draw.rectangle((x, 200, x + 80, 300), fill="white")
    if radar:
        draw.rectangle((500, 10, 630, 120), fill="white")
    return image


def run(player, until, limit=5.0):
    end = time.monotonic() + limit
    while not until() and time.monotonic() < end:
        player.ready_at = 0.0  # skip the settle time
        player.poll()
        time.sleep(0.002)


def test_changed_ignores_the_radar_corner():
    assert ai_player.changed(picture(), picture(x=100))
    assert not ai_player.changed(picture(), picture(radar=True))


def test_moves_that_change_nothing_give_control_back():
    gov, prompts = Gov(), []

    def decide(pictures, prompt):
        prompts.append((len(pictures), prompt))
        return {"see": "a wall", "progress": "closer", "move": "forward"}

    player = ai_player.AIPlayer(gov, picture, decide, goal="reach the lift")
    player.start()
    run(player, lambda: not player.playing)
    assert not player.playing and player.error.startswith("stuck")
    assert player.moves_made == ai_player.STUCK_LIMIT
    assert gov.sent[-1] == "revoke"
    assert prompts[0][0] == 1 and "reach the lift" in prompts[0][1]
    assert prompts[1][0] == 2 and "changed nothing: choose a different one" in prompts[1][1]


def test_a_changing_screen_and_waiting_are_not_stuck():
    frames = iter(range(1, 10_000))
    walking = ai_player.AIPlayer(Gov(), lambda: picture(x=next(frames) % 2 * 200 + 50), lambda *_: {"move": "forward"})
    waiting = ai_player.AIPlayer(Gov(), picture, lambda *_: {"move": "wait"})
    for player in (walking, waiting):
        player.start()
        run(player, lambda p=player: p.moves_made > ai_player.STUCK_LIMIT + 2)
        assert player.playing and player.still == 0


def test_the_next_picture_waits_for_the_move_to_finish():
    looks = []
    player = ai_player.AIPlayer(Gov(), lambda: looks.append(1) or picture(), lambda *_: {"move": "forward"})
    player.start()
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        player.poll()
        time.sleep(0.002)
    assert player.moves_made == 1 and len(looks) == 1
