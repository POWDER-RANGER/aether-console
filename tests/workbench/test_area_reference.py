"""Area reference answers for the Ask box. SYNTHETIC reference files with invented places, plus one load of the
shipped Dock reference to show the real file parses and keeps its evidence labels."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import companion_knowledge as k  # noqa: E402
from game_catalog import GameCard, local_catalog  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"

REFERENCE = {
    "schema": "aether.yard.reference.v1",
    "stage": "north_yard",
    "policy": {"default": "reference_only"},
    "source_names": {"walk": "synthetic walkthrough"},
    "command_cards": [
        {
            "id": "hide",
            "action": "duck behind a crate",
            "binding": "Key Q",
            "input": "tap",
            "gates": "next to a crate",
            "label": "VERIFIED_MSI",
            "source": "msi",
            "timing": "settles in 0.2 s",
        },
        {"id": "signal", "action": "wave to the lookout", "binding": "UNVERIFIED", "label": "HEARD", "source": "walk"},
    ],
    "room": {
        "entry": {"cue": "yard gate opens", "label": "VERIFIED_MSI", "source": "msi"},
        "exit": {
            "cue": "tram doors close, then a new platform",
            "label": "HEARD",
            "source": "walk",
            "note": "success counts only on the new platform",
        },
        "guards": [
            {
                "id": "lamp",
                "claim": "stops under the lamp and yawns",
                "label": "HEARD",
                "source": "walk",
                "locator": "00:10-00:20",
                "open": "whether the yawn hides him is unknown",
            },
            {
                "id": "tram",
                "claim": "rides in on the tram and steps off to the left",
                "label": "DOCUMENTED",
                "source": "manual",
            },
        ],
        "hazards": [{"id": "gravel", "claim": "walking on gravel is loud", "label": "INFERRED", "source": "walk"}],
        "items": {"claim": "a flashlight sits on the bench", "label": "DOCUMENTED", "source": "manual"},
    },
    "conflicts": [
        {
            "id": "tram_trigger",
            "claims": [
                {"text": "the tram comes on a timer", "label": "HEARD", "source": "walk"},
                {"text": "a lever calls the tram", "label": "UNVERIFIED", "source": "owner note"},
            ],
            "resolve_by": "one recorded wait at the platform",
        },
    ],
}


def write(tmp_path, data, name="yard-reference.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def facts(tmp_path):
    return k.load_reference(write(tmp_path, REFERENCE))


def test_every_section_becomes_a_fact_with_its_evidence(facts):
    kinds = [f.kind for f in facts]
    assert kinds == ["conflict", "guard", "guard", "hazard", "item", "entry", "exit", "control", "control"]
    lamp = next(f for f in facts if f.ident == "lamp")
    assert lamp.text.startswith("North yard, lamp guard (HEARD; synthetic walkthrough; 00:10-00:20)")
    assert "Not known: Whether the yawn hides him is unknown." in lamp.text
    assert "(VERIFIED_MSI; MSI runs)" in next(f for f in facts if f.ident == "hide").text
    assert "binding not verified" in next(f for f in facts if f.ident == "signal").text
    conflict = facts[0].text
    assert "(HEARD; synthetic walkthrough)" in conflict and "(UNVERIFIED; owner note)" in conflict
    assert conflict.endswith("Settles with: One recorded wait at the platform.")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("when does the tram come?", "tram_trigger"),  # 'tram' ties with the tram guard; the open conflict wins
        ("how do I get past the tram guard", "tram"),
        ("which soldier yawns", "lamp"),
        ("is the gravel loud", "gravel"),
        ("where is the flashlight", "items"),
        ("what do I press to duck behind a crate", "hide"),
        ("how does this area end", "exit"),
        ("where do I start", "entry"),
    ],
)
def test_retrieve_fact_picks_the_named_fact(facts, question, expected):
    assert k.retrieve_fact(question, facts).ident == expected


@pytest.mark.parametrize("question", ["hello", "tell me about the north yard", "what is it about", "now what"])
def test_loose_or_area_only_words_pick_no_fact(facts, question):
    assert k.retrieve_fact(question, facts) is None


def test_answer_marks_reference_only_and_keeps_old_replies(facts):
    card = GameCard("alpha", "Synthetic alpha", "Local", True, "", hint="SYNTHETIC opening goal.")
    reply = k.answer("which guard yawns?", card, (), facts)
    assert reply.endswith(k.NOT_SEEN) and "lamp guard" in reply
    assert k.answer("what's the goal?", card, (), facts) == "SYNTHETIC opening goal." + k.UNCONFIRMED
    assert k.answer("who is driving?", card, (), facts).startswith("You have control.")
    assert k.answer("hello", card, (), facts).endswith("controls and open questions for: north yard.")
    assert k.answer("hello", card) == "Local companion topics: opening goal, route hint, and controller status."


def test_stage_answer_points_to_area_notes(tmp_path, facts):
    topics = k.load_knowledge(
        write(tmp_path, {"stages": {"y": {"label": "North Yard", "objective": "Cross."}}}, "k.json")
    )
    reply = k.answer("tell me about the north yard", None, topics, facts)
    assert reply.startswith("Reference for North Yard: Cross.")
    assert "for the north yard notes" in reply and reply.endswith(k.UNCONFIRMED)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema": "synthetic.v1"}, "schema"),
        ({"policy": {"default": "drive"}}, "reference_only"),
        ({"policy": None}, "reference_only"),
        ({"stage": ""}, "stage"),
        ({"conflicts": [{"id": "x", "claims": []}]}, "no claims"),
        ({"conflicts": [{"id": "x", "claims": ["just text"]}]}, "malformed"),
        ({"room": {"guards": [{"id": "g", "claim": "", "label": "HEARD"}]}}, "claim"),
        ({"room": {"guards": [{"id": "g", "claim": "walks", "label": 3}]}}, "label"),
        ({"command_cards": [{"id": "c"}]}, "action"),
    ],
)
def test_bad_reference_is_refused(tmp_path, change, message):
    data = {**REFERENCE, **change}
    if data.get("policy") is None:
        data.pop("policy")
    with pytest.raises(ValueError, match=message):
        k.load_reference(write(tmp_path, data))


def test_oversize_and_long_text_are_bounded(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (k.MAX_BYTES + 1))
    with pytest.raises(ValueError, match="too large"):
        k.load_reference(big)
    long = {**REFERENCE, "room": {"guards": [{"id": "g", "claim": "word " * 400, "label": "HEARD"}]}}
    guard = next(f for f in k.load_reference(write(tmp_path, long)) if f.kind == "guard")
    assert len(guard.text) <= k.MAX_FACT_TEXT and guard.text.endswith("…")


def catalog_with(tmp_path, **extra):
    profiles, packs = tmp_path / "profiles", tmp_path / "packs"
    profiles.mkdir(parents=True)
    (packs / "synthetic").mkdir(parents=True)
    write(packs / "synthetic", REFERENCE)
    profile = {
        "id": "alpha",
        "title": "Synthetic alpha",
        "shelf": "Local",
        "launch": "local",
        "executable": "games/alpha/run.exe",
        "window_title": "Synthetic alpha window",
        **extra,
    }
    (profiles / "installed-game-profiles.json").write_text(json.dumps([profile]), encoding="utf-8")
    return local_catalog(profiles, tmp_path, tmp_path, packs)[0]


def test_catalog_resolves_references_and_skips_missing_ones(tmp_path):
    card = catalog_with(
        tmp_path,
        references=["synthetic/yard-reference.json", "synthetic/absent.json", "synthetic/yard-reference.json"],
    )
    assert card.problem is None
    assert card.references == (tmp_path / "packs" / "synthetic" / "yard-reference.json",)
    assert catalog_with(tmp_path / "b").references == ()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("synthetic/yard-reference.json", "list"),
        (["../outside.json"], "relative path"),
        (["C:\\packs\\r.json"], "relative path"),
        ([""], "non-empty"),
        ([f"r{i}.json" for i in range(9)], "at most"),
    ],
)
def test_bad_references_field_makes_the_card_unlaunchable(tmp_path, value, message):
    card = catalog_with(tmp_path, references=value)
    assert card.references == () and message in card.problem


def test_shipped_dock_reference_loads_with_labels(tmp_path):
    (card,) = [c for c in local_catalog(SCRIPTS, tmp_path, tmp_path) if c.references]
    facts = k.load_reference(card.references[0])
    assert len(facts) >= 10 and all(f.text and "(" in f.text for f in facts)
    assert {f.kind for f in facts} >= {"conflict", "guard", "hazard", "control", "exit"}
    lift = k.answer("when does the lift arrive?", card, (), facts)
    assert "sources disagree on lift trigger" in lift and "(HEARD; PC speedrun tutorial; 02:46-03:28)" in lift
    assert k.retrieve_fact("does the elevator leave without me", facts).ident == "lift_leaves"
    assert k.retrieve_fact("how do I get past the lift guard", facts).ident == "lift"
