"""LlamaSupervisor against the scripted stand-in server: parsing, filtering, honesty."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for extra in (REPO / "src", REPO, REPO / "tests"):
    sys.path.insert(0, str(extra))

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from cradle_support.model_server import ModelServer  # noqa: E402

from prrex.backends.llama_supervisor import LlamaSupervisor  # noqa: E402

MOVES = {"forward": "walk forward", "confirm": "press the confirm button"}


def frame(value=40):
    return np.full((504, 672, 3), value, dtype=np.uint8)


def answer_with(payload):
    return lambda _text: json.dumps(payload)


def test_assess_parses_subgoals_plans_and_filters_unknown_moves():
    server = ModelServer(
        answer=answer_with(
            {
                "phase": "gameplay",
                "objective": "reach the door",
                "confidence": 0.8,
                "explanation": "the corridor is clear",
                "subgoals": [
                    {
                        "text": "walk to the door",
                        "success_check": "screen_changed == True",
                        "timeout_s": 45,
                        "moves": ["forward", "fly", "forward"],
                    },
                    {"text": "open it", "moves": ["confirm"]},
                ],
            }
        )
    )
    try:
        sup = LlamaSupervisor(server.url, model="gemma-test", moves=MOVES)
        out = sup.assess({"full": frame()}, "World: a corridor.", "reach the door", [])
        assert out.confidence == 0.8
        assert out.objective == "reach the door"
        first, second = out.subgoals
        assert first.moves == ("forward", "forward")  # "fly" is not a console move
        assert first.success_check == "screen_changed == True"
        assert first.timeout_s == 45
        assert second.moves == ("confirm",)
        asked = server.text()
        assert "reach the door" in asked and "walk forward" in asked
        assert server.pictures() == 1
    finally:
        server.close()


def test_an_unparseable_reply_is_zero_confidence_not_a_plan():
    server = ModelServer(answer=lambda _text: "I think you should probably walk forward.")
    try:
        sup = LlamaSupervisor(server.url, model="gemma-test", moves=MOVES)
        out = sup.assess({"full": frame()}, "World: a corridor.", "reach the door", [])
        assert out.confidence == 0.0
        assert out.subgoals == []
    finally:
        server.close()


def test_a_fenced_reply_still_parses():
    body = json.dumps(
        {
            "phase": "menu",
            "objective": "start",
            "confidence": 0.5,
            "subgoals": [{"text": "confirm the menu", "moves": ["confirm"]}],
        }
    )
    server = ModelServer(answer=lambda _text: f"Here is the plan:\n```json\n{body}\n```")
    try:
        sup = LlamaSupervisor(server.url, model="gemma-test", moves=MOVES)
        out = sup.assess({}, "World: a menu.", "start the game", [])
        assert out.subgoals[0].text == "confirm the menu"
    finally:
        server.close()


def test_check_names_the_model_or_raises():
    server = ModelServer()
    try:
        sup = LlamaSupervisor(server.url)
        sup.check()
        assert sup.model == "gemma-test"
        with pytest.raises(OSError):
            LlamaSupervisor(server.url, model="not-served").check()
    finally:
        server.close()


def test_a_nonlocal_server_is_refused():
    with pytest.raises(ValueError):
        LlamaSupervisor("http://example.com:8080/v1")
