"""The adapter under a real Cradle checkout, with stand-in models. Set AETHER_CRADLE_DIR to a checkout of
BAAI-Agents/Cradle at d7752fc to run these; without one they skip, as in CI.

Cradle's own code runs. Its third-party packages come from cradle_support/stubs unless AETHER_CRADLE_TEST_PYTHON names
Cradle's own Python. Grounding DINO, a real model and a game are not covered here.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "scripts"), str(HERE / "cradle_support")]
import ai_player  # noqa: E402
import cradle_brain  # noqa: E402
from model_server import ModelServer, played, stage  # noqa: E402
from test_cradle_brain import governor, until  # noqa: E402

CRADLE = os.environ.get("AETHER_CRADLE_DIR", "")
PYTHON = os.environ.get("AETHER_CRADLE_TEST_PYTHON", "")
pytestmark = pytest.mark.skipif(not CRADLE, reason="needs AETHER_CRADLE_DIR")
PICTURE = Image.new("RGB", (640, 480))
MOVES = list(ai_player.MOVES)


@pytest.fixture
def python(monkeypatch):
    if not PYTHON:
        monkeypatch.setenv("PYTHONPATH", str(HERE / "cradle_support" / "stubs"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    return PYTHON or sys.executable


@pytest.fixture
def facts():
    return dict(goal="reach the door", route="", notes="", player="", effect="changed the screen", radar_note="")


@pytest.fixture
def server():
    stand = ModelServer()
    yield stand
    stand.close()


@pytest.fixture
def brain(python, server, facts, monkeypatch, tmp_path):
    monkeypatch.setenv("AETHER_CRADLE", CRADLE)
    monkeypatch.setenv("AETHER_CRADLE_PYTHON", python)
    monkeypatch.setenv("AETHER_MODEL_SERVER", server.url)
    monkeypatch.setenv("AETHER_CRADLE_DINO", "off")
    monkeypatch.setattr(cradle_brain, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(cradle_brain, "OLLAMA", "http://127.0.0.1:9/v1")
    log = []
    made = cradle_brain.CradleBrain(lambda: dict(facts), log=lambda kind, **fields: log.append((kind, fields)))
    made.said = log
    yield made
    made.stop()


def stages(server):
    return [stage(server.text(number)) for number in range(len(server.asked))]


def test_none_of_cradles_input_functions_reach_the_keyboard_or_mouse(python, tmp_path):
    outcomes = {}
    for mode in ("open", "blocked"):
        run = tmp_path / mode
        run.mkdir()
        probe = [python, str(HERE / "cradle_support" / "probe_output.py"), mode, CRADLE, str(run / "spy"), str(run)]
        done = subprocess.run(probe, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        outcomes[mode] = json.loads((run / "outcome.json").read_text())
    assert len(outcomes["open"]) == 23
    assert all(result.startswith("returned") and result[-1] != "0" for result in outcomes["open"].values())
    assert set(outcomes["blocked"].values()) == {"refused 0"}


def test_two_rounds_of_cradle_on_a_local_server(brain, server):
    first = brain.decide([PICTURE], "", MOVES)
    assert (first["move"], first["progress"]) == ("forward", "unknown")
    assert first["see"] == "A corridor with a door ahead."
    second = brain.decide([PICTURE], "", MOVES)
    assert second["progress"] == "closer"
    assert stages(server) == ["gather", "infer", "plan", "gather", "reflect", "infer", "plan"]
    assert server.pictures(4) == 2 and "The move changed the screen." in server.text(4)
    assert "forward (changed the screen)" in server.text(6) and "Subtask: Reach the door." in server.text(6)
    assert {body["model"] for body in server.asked} == {"gemma-test"}


@pytest.mark.parametrize("size", [384, 768, 1024])
def test_embeddings_are_as_long_as_the_model_makes_them(brain, server, size):
    server.size = size
    brain.decide([PICTURE], "", MOVES)
    assert dict(brain.said)["cradle_ready"]["embedding_size"] == size
    assert all(isinstance(body["input"], str) for body in server.embedded)  # text, not OpenAI token numbers


def test_skills_are_ranked_by_the_goal_and_only_moves_on_offer_are_listed(brain, server, facts):
    facts["goal"] = "crawl crawl crawl forward while crouched"
    brain.decide([PICTURE], "", ["wait", "forward", "crawl"])
    listed = [line.split("(")[0] for line in server.text().splitlines() if "(): " in line]
    assert listed[0] == "crawl" and sorted(listed) == ["crawl", "forward", "wait"]


def test_it_plays_without_an_embedding_model(brain, server):
    server.models = ("gemma-test",)
    assert brain.decide([PICTURE], "", MOVES)["move"] == "forward"
    assert dict(brain.said)["cradle_ready"]["embedding"] is None and not server.embedded


@pytest.mark.parametrize("said, progress", [("Closer.", "closer"), ("no closer than before", "unknown")])
def test_progress_is_taken_at_its_word(brain, server, said, progress):
    server.answer = lambda text: played(text).replace("Progress: closer", f"Progress: {said}")
    brain.decide([PICTURE], "", MOVES)
    assert brain.decide([PICTURE], "", MOVES)["progress"] == progress


def test_the_radar_goes_along_as_a_second_picture(brain, server, facts):
    facts["radar_note"] = "This is the radar."
    brain.decide([PICTURE, PICTURE, PICTURE], "", MOVES)
    assert server.pictures(0) == 2 and "This is the radar." in server.text(0)


def test_only_one_move_comes_out_of_a_longer_plan(brain, server):
    server.answer = lambda text: played(text, move="left()\nright()\nconfirm")
    assert brain.decide([PICTURE], "", MOVES)["move"] == "left"
    server.answer = played
    assert brain.decide([PICTURE], "", MOVES)["move"] == "forward"


def test_code_or_an_unknown_name_from_the_model_is_never_run(brain, server, tmp_path):
    mark = tmp_path / "ran"
    server.answer = lambda text: played(text, move=f"open({str(mark)!r}, 'w').write")
    with pytest.raises(OSError, match="named no move on offer, twice"):
        brain.decide([PICTURE], "", MOVES)
    assert not mark.exists() and "Your last answer could not be used" in server.text()


def test_a_model_server_that_goes_away_gives_the_game_back(brain, server, tmp_path):
    gov = governor(tmp_path)
    player = ai_player.AIPlayer(gov, lambda: PICTURE, brain.decide)
    player.cancel = brain.cancel
    player.start()
    until(lambda: player.poll() or player.moves_made)
    server.close()
    server.server.RequestHandlerClass.do_POST = lambda handler: handler.connection.close()
    until(lambda: (setattr(player, "ready_at", 0.0), player.poll(), not player.playing)[2])
    assert "no answer from the model server" in player.error


def test_a_takeback_drops_the_move_and_the_model_call_behind_it(brain, server, tmp_path):
    server.delay = 3.0
    gov = governor(tmp_path)
    player = ai_player.AIPlayer(gov, lambda: PICTURE, brain.decide)
    player.cancel = brain.cancel
    player.start()
    player.poll()
    until(lambda: server.asked)
    asked = time.monotonic()
    player.stop(took_back=True)
    until(lambda: not player.thinking)
    for _ in range(20):
        player.poll()
        gov.tick()
    assert gov.stats["proposed"] == 0 and player.moves_made == 0

    server.delay = 0.0
    player.start()  # the model is still busy with the dropped look; the new one does not wait for it
    until(lambda: player.poll() or player.moves_made)
    assert time.monotonic() - asked < 2.0
    assert gov.stats["proposed"] == gov.stats["allowed"] == 1
    assert stages(server)[1:] == ["gather", "infer", "plan"]  # replanned: no reflection on a move from before
    assert "Moves made" not in server.text()


def test_the_checkout_is_not_written_to(brain):
    before = {path: path.stat().st_mtime_ns for path in Path(CRADLE).rglob("*") if ".git" not in path.parts}
    brain.decide([PICTURE], "", MOVES)
    assert {path: path.stat().st_mtime_ns for path in Path(CRADLE).rglob("*") if ".git" not in path.parts} == before
