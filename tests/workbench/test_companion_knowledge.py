"""SYNTHETIC knowledge files for the workbench Ask box. Invented stage names; no real titles."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import companion_knowledge as k  # noqa: E402
from game_catalog import GameCard, local_catalog  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"

STAGES = {
    "gate": {"label": "North Gate", "objective": "Wait for the lamp to turn, then cross.", "verify": "Gate open."},
    "gate-roof": {"label": "North Gate Roof", "objective": "Climb the ladder on the east wall."},
    "depot": {"label": "Supply Depot", "objective": "Collect the key card from the shelf.", "notes": "Two guards."},
    "tower-a": {"label": "Signal Tower A", "objective": "Take the stairs to the roof."},
    "tower-b": {"label": "Signal Tower B", "objective": "Cross the bridge from tower A."},
    "escape-route": {"label": "Escape Route 1", "objective": "Follow the lit corridor."},
    "guard": {"label": "Guard Encounter", "objective": "Wait for the patrol to pass."},
}


def card(hint="SYNTHETIC opening goal."):
    return GameCard("alpha", "Synthetic alpha", "Local", True, "", hint=hint)


def write(tmp_path, data, name="knowledge.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def topics(tmp_path):
    return k.load_knowledge(
        write(tmp_path, {"schema": "synthetic.v1", "policy": {"default": "reference_only"}, "stages": STAGES})
    )


def test_load_keeps_order_and_fields(topics):
    assert [t.id for t in topics] == list(STAGES)
    depot = topics[2]
    assert (depot.label, depot.objective, depot.verify, depot.notes) == (
        "Supply Depot",
        "Collect the key card from the shelf.",
        None,
        "Two guards.",
    )


@pytest.mark.parametrize(
    "question, expected",
    [
        ("how do I get through the north gate?", "gate"),
        ("what's on the north gate roof", "gate-roof"),
        ("Supply depot help", "depot"),
        ("signal tower b", "tower-b"),
        ("signal tower a", "tower-a"),
        ("DEPOT", "depot"),
        ("how do I get past a guard", "guard"),
    ],
)
def test_retrieve_picks_the_named_stage(topics, question, expected):
    assert k.retrieve(question, topics).id == expected


@pytest.mark.parametrize(
    "question",
    ["what's the route", "how do I stop", "tip", "who is driving", "is a it the", "hello", "", "next objective"],
)
def test_retrieve_needs_a_real_stage_word(topics, question):
    assert k.retrieve(question, topics) is None


def test_answer_quotes_the_reference_and_never_claims_the_current_stage(topics):
    text = k.answer("north gate", card(), topics)
    assert text == "Reference for North Gate: Wait for the lamp to turn, then cross. Check: Gate open." + k.UNCONFIRMED


def test_reserved_words_keep_their_existing_replies(topics):
    assert k.answer("what's the route", card(), topics) == "SYNTHETIC opening goal." + k.UNCONFIRMED
    assert k.answer("who is driving", card(), topics).startswith("You have control.")
    assert "objectives for a named stage" in k.answer("hello", card(), topics)


def test_without_knowledge_the_replies_are_unchanged():
    assert k.answer("tip", card()) == "SYNTHETIC opening goal.  •  Current stage unconfirmed."
    assert k.answer("tip", card(hint=None)) == "Select a game with companion tips in the library."
    assert k.answer("tip", None) == "Select a game with companion tips in the library."
    assert (
        k.answer("STOP now", None) == "You have control. STOP latches neutral. Autonomous play awaits a verified route."
    )
    assert k.answer("hello", None) == "Local companion topics: opening goal, route hint, and controller status."


@pytest.mark.parametrize(
    "data, message",
    [
        ({"stages": {}}, "non-empty 'stages'"),
        ({"stages": []}, "non-empty 'stages'"),
        ([1, 2], "must be an object"),
        ({"policy": {"default": "execute"}, "stages": STAGES}, "reference_only"),
        ({"policy": "reference_only", "stages": STAGES}, "reference_only"),
        ({"stages": {"x": {"label": "X", "objective": "Y", "actions": ["press"]}}}, "reference only"),
        ({"stages": {"x": {"label": "X", "objective": "Y", "inputs": []}}}, "reference only"),
        ({"stages": {"x": {"label": "", "objective": "Y"}}}, "'label'"),
        ({"stages": {"x": {"label": "X"}}}, "'objective'"),
        ({"stages": {"x": {"label": "X", "objective": "Y", "verify": 3}}}, "'verify'"),
        ({"stages": {"x": "text"}}, "must be an object"),
    ],
)
def test_bad_knowledge_is_refused(tmp_path, data, message):
    with pytest.raises(ValueError, match=message):
        k.load_knowledge(write(tmp_path, data))


def test_oversize_and_long_text_are_bounded(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (k.MAX_BYTES + 1))
    with pytest.raises(ValueError, match="too large"):
        k.load_knowledge(big)
    (topic,) = k.load_knowledge(write(tmp_path, {"stages": {"x": {"label": "X", "objective": "word " * 400}}}))
    assert len(topic.objective) == k.MAX_TEXT and topic.objective.endswith("…")


def local_profile(**extra):
    profile = {
        "id": "alpha",
        "title": "Synthetic alpha",
        "shelf": "Local",
        "launch": "local",
        "executable": "games/alpha/run.exe",
        "window_title": "Synthetic alpha window",
    }
    profile.update(extra)
    return profile


def catalog_with(tmp_path, **extra):
    profiles, packs = tmp_path / "profiles", tmp_path / "packs"
    profiles.mkdir()
    (packs / "synthetic").mkdir(parents=True)
    write(packs / "synthetic", {"stages": STAGES})
    (profiles / "installed-game-profiles.json").write_text(json.dumps([local_profile(**extra)]), encoding="utf-8")
    return local_catalog(profiles, tmp_path, tmp_path, packs)[0]


def test_catalog_resolves_knowledge_inside_the_packs_folder(tmp_path):
    card = catalog_with(tmp_path, knowledge="synthetic/knowledge.json")
    assert card.problem is None and card.knowledge == tmp_path / "packs" / "synthetic" / "knowledge.json"
    assert len(k.load_knowledge(card.knowledge)) == len(STAGES)


def test_missing_knowledge_file_is_not_an_error(tmp_path):
    card = catalog_with(tmp_path, knowledge="synthetic/absent.json")
    assert card.problem is None and card.knowledge is None


@pytest.mark.parametrize("path", ["../outside.json", "/abs/knowledge.json", "C:\\packs\\k.json"])
def test_knowledge_path_cannot_leave_the_packs_folder(tmp_path, path):
    card = catalog_with(tmp_path, knowledge=path)
    assert card.knowledge is None and "relative path" in card.problem


def test_shipped_example_profile_knowledge_loads(tmp_path):
    cards = [c for c in local_catalog(SCRIPTS, tmp_path, tmp_path) if c.knowledge]
    assert {card.id for card in cards} == {"mgs", "mgs-stock"}
    topics = k.load_knowledge(cards[0].knowledge)
    assert len(topics) > 10 and all(t.label and t.objective for t in topics)
    assert k.answer("hello", cards[0], topics).endswith("objectives for a named stage.")
