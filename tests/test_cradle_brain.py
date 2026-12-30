"""The console's side of Cradle: finding models, starting it, and dropping its answers. SYNTHETIC: a scripted Cradle."""

import json
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "scripts"), str(HERE / "cradle_support")]
import ai_player  # noqa: E402
import cradle_brain  # noqa: E402
from model_server import ModelServer  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402
from aether.control.governor import Governor  # noqa: E402
from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402
from aether.control.motor import MotorModel  # noqa: E402
from aether.control.policy import GovernorConfig  # noqa: E402
from aether.control.safety import KillSwitch  # noqa: E402

PICTURE = Image.new("RGB", (64, 48))
FACTS = {"goal": "g", "route": "", "notes": "", "player": "", "effect": "", "radar_note": ""}


@pytest.fixture
def server(monkeypatch):
    for name in ("SERVER", "KEY"):
        monkeypatch.delenv(f"AETHER_MODEL_{name}", raising=False)
    for name in ("MODEL", "EMBED_MODEL", "EMBED_SERVER", "DINO"):
        monkeypatch.delenv(f"AETHER_CRADLE_{name}", raising=False)
    monkeypatch.setattr(cradle_brain, "OLLAMA", "http://127.0.0.1:9/v1")  # nothing listens on the discard port
    monkeypatch.setattr(cradle_brain, "MODEL_SERVER", "http://127.0.0.1:9/v1")
    stand = ModelServer()
    yield stand
    stand.close()


@pytest.fixture
def brain(server, monkeypatch, tmp_path):
    checkout = tmp_path / "Cradle"
    (checkout / "cradle" / "gameio").mkdir(parents=True)
    (checkout / "cradle" / "gameio" / "io_env.py").touch()
    monkeypatch.setenv("AETHER_CRADLE", str(checkout))
    monkeypatch.setenv("AETHER_CRADLE_PYTHON", sys.executable)
    monkeypatch.setenv("AETHER_MODEL_SERVER", server.url)
    monkeypatch.setattr(cradle_brain, "HOST", HERE / "cradle_support" / "fake_host.py")
    monkeypatch.setattr(cradle_brain, "RUNS", tmp_path / "runs")
    made = cradle_brain.CradleBrain(lambda: dict(FACTS))
    yield made
    made.stop()


def governor(tmp_path):
    return Governor(GovernorConfig(), MotorModel(seed=1), DryRunAdapter(), IntentLog(tmp_path / "s.jsonl"),
                    KillSwitch(), lambda: True)  # fmt: skip


def until(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


# -- the models ----------------------------------------------------------------


def test_every_move_has_words_for_the_planner():
    assert set(cradle_brain.WORDS) == set(ai_player.MOVES)


@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "http://192.0.2.4:1234/v1", "http://127.0.0.1/v1"])
def test_only_model_servers_on_this_pc(url, server, monkeypatch):
    monkeypatch.setenv("AETHER_MODEL_SERVER", url)
    with pytest.raises(ValueError, match="on this PC"):
        cradle_brain.find_models()


def test_the_chat_and_embedding_models_are_found_by_asking(server, monkeypatch):
    monkeypatch.setattr(cradle_brain, "MODEL_SERVER", server.url)
    monkeypatch.setenv("AETHER_MODEL_KEY", "k")
    chat, embed = cradle_brain.find_models()
    assert (chat["model"], embed["model"]) == ("gemma-test", "nomic-embed-text:latest")
    assert set(server.keys) == {"Bearer k"}
    monkeypatch.setenv("AETHER_CRADLE_MODEL", "not-there")
    with pytest.raises(OSError, match="lists no not-there"):
        cradle_brain.find_models()


def test_a_loaded_model_comes_first(monkeypatch):
    entries = [{"id": "big", "status": {"value": "unloaded"}}, {"id": "small", "status": {"value": "loaded"}}]

    class Opener:
        def open(self, request, timeout):
            import io

            return io.BytesIO(json.dumps({"data": entries}).encode())

    monkeypatch.setattr(cradle_brain.urllib.request, "build_opener", lambda *_: Opener())
    assert cradle_brain.listed("http://127.0.0.1:1/v1") == ["small", "big"]


def test_a_missing_server_is_said_plainly(server):
    with pytest.raises(OSError, match="no model server at http://127.0.0.1:9/v1. Start it"):
        cradle_brain.find_models()


def test_the_consoles_own_server_is_used_when_the_new_one_is_not_there(server):
    class BuiltIn:
        started = 0
        port, key = int(server.url.split(":")[2].split("/")[0]), "own-key"

        def start(self):
            self.started += 1

    own = BuiltIn()
    chat, _ = cradle_brain.find_models(own)
    assert own.started == 1 and chat["url"] == server.url and chat["key"] == "own-key"


def test_a_server_in_trouble_is_named_and_no_second_one_is_started(server, monkeypatch):
    monkeypatch.setattr(cradle_brain, "MODEL_SERVER", server.url)
    never = SimpleNamespace(start=lambda: pytest.fail("a second server was started"))
    monkeypatch.setenv("AETHER_CRADLE_MODEL", "not-there")
    with pytest.raises(OSError, match="lists no not-there"):
        cradle_brain.find_models(never)
    server.status = 401
    with pytest.raises(OSError, match="answered 401"):
        cradle_brain.find_models(never)


def test_something_else_on_the_port_gives_the_game_back(brain, monkeypatch, tmp_path):
    other = socket.create_server(("127.0.0.1", 0))

    def talk():
        while True:
            try:
                peer = other.accept()[0]
            except OSError:
                return
            peer.recv(1000)
            peer.sendall(b"\x15\x03\x01 not http\r\n\r\n")
            peer.close()

    threading.Thread(target=talk, daemon=True).start()
    monkeypatch.setenv("AETHER_MODEL_SERVER", f"http://127.0.0.1:{other.getsockname()[1]}/v1")
    player = ai_player.AIPlayer(governor(tmp_path), lambda: PICTURE, brain.decide)
    player.start()
    until(lambda: player.poll() or not player.playing)
    assert "did not answer like a model server" in player.error
    other.close()


def test_an_unexpected_error_still_gives_the_game_back(brain):
    brain.facts = lambda: [][0]
    with pytest.raises(OSError, match="Cradle failed: IndexError"):
        brain.decide([PICTURE], "", ["forward"])


def test_the_consoles_own_server_is_brought_back_between_grants(brain, server, monkeypatch):
    monkeypatch.delenv("AETHER_MODEL_SERVER")
    spare = ModelServer()
    ports = [int(stand.url.split(":")[2].split("/")[0]) for stand in (server, spare)]
    own = brain.built_in = SimpleNamespace(port=ports[0], key="k", start=lambda: None)
    brain.decide([PICTURE], "", ["forward"])
    first = brain.process
    brain.decide([PICTURE], "", ["forward"])
    assert brain.process is first
    own.port = ports[1]  # it died and came back elsewhere
    assert brain.decide([PICTURE], "", ["forward"])["move"] == "forward"
    assert brain.process is not first and brain.chat["url"] == spare.url
    spare.close()


def test_a_failed_step_starts_cradle_again_for_the_next_grant(brain, monkeypatch):
    monkeypatch.setenv("FAKE_CRADLE", "failing")
    with pytest.raises(OSError, match="no answer from the model server"):
        brain.decide([PICTURE], "", ["forward"])
    assert brain.process is None
    monkeypatch.setenv("FAKE_CRADLE", "normal")
    assert brain.decide([PICTURE], "", ["forward"])["move"] == "forward"


def test_a_server_the_player_named_is_never_swapped_for_another(server, monkeypatch):
    monkeypatch.setenv("AETHER_MODEL_SERVER", "http://127.0.0.1:9/v1")
    with pytest.raises(OSError, match="no model server"):
        cradle_brain.find_models(built_in=object())


# -- starting ------------------------------------------------------------------


def test_missing_parts_are_named(brain, monkeypatch, tmp_path):
    monkeypatch.setenv("AETHER_CRADLE_PYTHON", str(tmp_path / "gone"))
    with pytest.raises(FileNotFoundError, match="Cradle's Python not found"):
        cradle_brain.places()
    monkeypatch.setenv("AETHER_CRADLE", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="Cradle not found"):
        cradle_brain.places()


def test_cradle_without_a_proven_block_is_shut_down(brain, monkeypatch):
    monkeypatch.setenv("FAKE_CRADLE", "unblocked")
    with pytest.raises(OSError, match="did not confirm that its keyboard and mouse are blocked"):
        brain.decide([PICTURE], "", ["forward"])
    assert brain.process is None


def test_a_cradle_that_cannot_start_says_why(brain, monkeypatch):
    monkeypatch.setenv("FAKE_CRADLE", "broken")
    with pytest.raises(OSError, match="missing dill"):
        brain.decide([PICTURE], "", ["forward"])


def test_account_keys_are_not_handed_over(brain, monkeypatch):
    given = {}
    real = cradle_brain.subprocess.Popen

    def spy(*args, env, **kwargs):
        given.update(env)
        return real(*args, env=env, **kwargs)

    monkeypatch.setenv("OA_OPENAI_KEY", "x")
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(cradle_brain.subprocess, "Popen", spy)
    assert brain.decide([PICTURE], "", ["forward"])["move"] == "forward"
    assert not {"OA_OPENAI_KEY", "HF_TOKEN"} & set(given) and given["HF_HUB_OFFLINE"] == "1"


# -- takeback ------------------------------------------------------------------


def test_a_move_that_was_not_on_offer_is_refused(brain):
    with pytest.raises(ValueError, match="not on offer"):
        brain.decide([PICTURE], "", ["left"])


def test_a_move_on_its_way_at_takeback_never_reaches_the_pad(brain, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_CRADLE", "late")
    gov = governor(tmp_path)
    player = ai_player.AIPlayer(gov, lambda: PICTURE, brain.decide)
    player.cancel = brain.cancel
    player.start()
    player.poll()
    until(lambda: brain.stage == "gather")
    player.stop(took_back=True)  # the scripted Cradle answers "forward" on the cancel
    until(lambda: not player.thinking)
    for _ in range(50):
        player.poll()
        gov.tick()
        time.sleep(0.002)
    assert gov.stats["proposed"] == 0 and player.moves_made == 0
    assert gov.tick() == GamepadFrame.neutral()

    player.start()  # a fresh grant: the late answer is not taken for the new one, and Cradle is told to start over
    until(lambda: player.poll() or player.moves_made)
    assert gov.stats["allowed"] == 1 and json.loads(player.see) == [True, "g"]


def test_a_takeback_while_cradle_starts_is_kept(brain):
    ready = brain._wait

    def slow(name, seconds):
        answer = ready(name, seconds)
        if name == "ready":
            brain.cancel()
        return answer

    brain._wait = slow
    with pytest.raises(OSError, match="no longer has control"):
        brain.decide([PICTURE], "", ["forward"])
    assert brain.sent == 0


def test_turning_it_off_ends_the_process_and_stays_off(brain):
    brain.decide([PICTURE], "", ["forward"])
    process = brain.process
    brain.stop()
    assert process.poll() is not None
    with pytest.raises(OSError, match="turned off"):
        brain.decide([PICTURE], "", ["forward"])
