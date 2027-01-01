"""The AI player's goal and self-check. SYNTHETIC: plain pictures, a recording Governor and a scripted model."""

import sys
import time
from pathlib import Path
from types import SimpleNamespace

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

    def decide(pictures, prompt, moves):
        prompts.append((len(pictures), prompt, moves))
        return {"see": "a wall", "progress": "closer", "move": "forward"}

    player = ai_player.AIPlayer(gov, picture, decide, goal="reach the lift")
    player.start()
    run(player, lambda: not player.playing)
    assert not player.playing and player.error.startswith("stuck")
    assert player.moves_made == ai_player.STUCK_LIMIT
    assert gov.sent[-1] == "revoke"
    assert prompts[0][0] == 1 and "reach the lift" in prompts[0][1]
    assert prompts[1][0] == 2 and "changed nothing: choose a different one" in prompts[1][1]
    assert "forward" in prompts[0][2] and "forward" not in prompts[1][2] and "wait" in prompts[1][2]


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


def test_the_radar_goes_to_the_model_only_when_it_is_on_screen():
    screen = picture()
    ImageDraw.Draw(screen).line((480, 60, 600, 60), fill=(0, 200, 0), width=4)
    ImageDraw.Draw(screen).line((520, 40, 520, 130), fill=(0, 200, 0), width=4)
    assert ai_player.radar(picture()) is None
    assert ai_player.radar(screen) is not None
    seen = []
    player = ai_player.AIPlayer(
        Gov(), lambda: screen, lambda p, text, _: seen.append((len(p), text)) or {"move": "wait"}
    )
    player.route = "Route notes for cargo-dock: 1. pipe"
    player.route_on = True
    player.journal = SimpleNamespace(sense=lambda: {"stage": "s00a"}, write=lambda *a, **k: None, close=lambda: None)
    player.has_radar = True
    player.start()
    run(player, lambda: seen)
    assert seen[0][0] == 2 and "radar" in seen[0][1] and "1. pipe" in seen[0][1]


def test_route_hint_reads_waypoints_beside_the_knowledge_file(tmp_path):
    (tmp_path / "campaign.intel.json").write_text('{"stages": {}}', encoding="utf-8")
    (tmp_path / "dock.intel.json").write_text(
        '{"stage": "dock", "waypoints": [{"label": "Pipe", "action": "DPAD_UP", "landmark": "low pipe"}]}',
        encoding="utf-8",
    )
    assert ai_player.route_hint(tmp_path / "campaign.intel.json") == "Route notes for dock: 1. Pipe (forward; low pipe)"
    assert ai_player.route_hint(None) == ""


def test_route_notes_stay_out_unless_the_setting_and_the_measured_stage_agree():
    route = "Route notes for cargo-dock: 1. Pipe (left; pipe entrance)"
    assert ai_player.guided_route(route, {"stage": "s00a"}, False) == ("", "route guidance is off")
    assert ai_player.guided_route(route, None, True)[0] == ""
    assert ai_player.guided_route(route, {"stage": "s01a"}, True)[0] == ""
    assert ai_player.guided_route(route, {"stage": "s00a"}, True) == (route, "measured stage s00a")
    player = ai_player.AIPlayer(Gov(), picture, lambda *_: {"move": "wait"})
    player.route = route
    assert "pipe entrance" not in player.prompt()
    assert player.route_note == "route guidance is off"


def test_a_game_that_walks_on_the_hat_presses_the_dpad():
    sent = []

    class Recording(Gov):
        def handle(self, kind, body):
            sent.append(body)
            return True

    player = ai_player.AIPlayer(Recording(), picture, None)
    player.walk = "hat"
    player.start()
    player.send("forward")
    player.send("left")
    moves = [packet for packet in sent if isinstance(packet, dict) and packet.get("frames")]
    assert moves[0]["frames"][0]["buttons"] == ["DPAD_UP"] and moves[0]["frames"][0]["ly"] == 0
    assert moves[1]["frames"][0]["buttons"] == ["DPAD_LEFT"] and moves[1]["frames"][0]["lx"] == 0


def test_waiting_after_a_failed_move_still_gives_control_back():
    moves = iter(["forward"])
    player = ai_player.AIPlayer(Gov(), picture, lambda *_: {"move": next(moves, "wait")})
    player.start()
    run(player, lambda: not player.playing)
    assert not player.playing and player.error.startswith("stuck")


def test_the_games_own_live_data_goes_with_the_question_and_is_kept_for_cradle():
    player = ai_player.AIPlayer(Gov(), picture, lambda *_: {})
    assert "22 m" not in player.prompt() and player.live == ""
    player.facts = lambda: "The ball is 22 m away."
    assert "The ball is 22 m away." in player.prompt() and player.live == "The ball is 22 m away."
